"""Lockdown nft compile: checks the generated ruleset text. No Docker, no root, no kernel."""
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

from core.netsim.lockdown import compile_lockdown

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORE = ROOT / "core/netsim/lockdown.py"
COPY = ROOT / "packaging/tunnel/pack/lockdown_nft.py"


def test_rules_text_only_the_port_accepted():
    t = compile_lockdown(10999)
    accepts = [l for l in t.splitlines() if l.strip().endswith("accept") or " accept " in l]
    port_accepts = [l for l in accepts if "tcp dport" in l]
    assert len(port_accepts) == 1
    assert "tcp dport 10999" in port_accepts[0]
    assert "ip saddr 10.200.0.2" in port_accepts[0] and "ip daddr 10.200.0.1" in port_accepts[0]
    # the only other accept is "traffic not from vh is not ours"
    others = [l for l in accepts if l not in port_accepts and "policy accept" not in l]
    assert [l.strip() for l in others] == ['iifname != "vh" accept']
    assert t.count("dport") == 1


def test_default_deny_with_counters_and_forward_drops():
    t = compile_lockdown(8080)
    assert 'counter drop comment "lockdown input drop"' in t
    assert 'iifname "vh" counter drop' in t and 'oifname "vh" counter drop' in t
    assert "ct state invalid counter drop" in t
    # the catch-all drop follows the port accept in the input chain
    assert t.index("tcp dport 8080") < t.index("lockdown input drop")
    assert t.count("priority -10") == 2


def test_ipv6_covered_by_inet_table_and_no_ip_family_split():
    t = compile_lockdown(8080)
    assert "table inet vyomi" in t
    assert "table ip " not in t and "table ip6" not in t
    # no v6 accept exists, so v6 from vh hits the catch-all drop
    assert "ip6" not in t


def test_rerunnable_header_create_delete_redefine():
    lines = [l for l in compile_lockdown(8080).splitlines() if not l.startswith("#")]
    assert lines[0] == "table inet vyomi"
    assert lines[1] == "delete table inet vyomi"
    assert lines[2].startswith("table inet vyomi {")


def test_custom_interface_and_addresses():
    t = compile_lockdown(9, "veth9", "192.0.2.1", "192.0.2.2")
    assert 'iifname != "veth9" accept' in t
    assert "ip saddr 192.0.2.2 ip daddr 192.0.2.1 tcp dport 9" in t
    assert "10.200" not in t


@pytest.mark.parametrize("port", [0, 65536, -1, "80", None, True, 1.5])
def test_bad_port_rejected(port):
    with pytest.raises(ValueError):
        compile_lockdown(port)


@pytest.mark.parametrize("kw", [
    {"host_if": 'vh"; accept #'}, {"host_if": ""}, {"host_if": "a" * 16},
    {"host_if": "vh\n"}, {"host_if": ".."}, {"host_ip": 167772161}, {"ns_ip": b"\n\n\n\n"},
    {"host_ip": "0.0.0.0"}, {"ns_ip": "224.0.0.1"}, {"host_ip": "127.0.0.1"},
    {"host_ip": "10.200.0.1\n"}, {"ns_ip": "255.255.255.255"},
    {"host_ip": "::1"}, {"ns_ip": "10.200.0.1"}, {"host_ip": "not-an-ip"},
])
def test_injection_and_bad_args_rejected(kw):
    with pytest.raises(ValueError):
        compile_lockdown(80, **kw)


def test_braces_balanced():
    t = compile_lockdown(80)
    assert t.count("{") == t.count("}") == 3


def test_script_output_matches_function():
    out = subprocess.run([sys.executable, str(CORE), "--port", "7777"], capture_output=True, text=True)
    assert out.returncode == 0
    assert out.stdout == compile_lockdown(7777)
    bad = subprocess.run([sys.executable, str(CORE), "--port", "0"], capture_output=True, text=True)
    assert bad.returncode == 2 and bad.stdout == ""


def test_runner_copy_is_byte_identical():
    assert COPY.read_bytes() == CORE.read_bytes()
    out = subprocess.run([sys.executable, str(COPY), "--port", "7777"], capture_output=True, text=True)
    assert out.stdout == compile_lockdown(7777)


@pytest.mark.skipif(shutil.which("nft") is None, reason="nft not installed")
def test_nft_syntax_check_if_available():
    # `nft -c` still needs netlink privileges on most systems; skip rather than fake a pass
    r = subprocess.run(["nft", "-c", "-f", "-"], input=compile_lockdown(8080), capture_output=True, text=True)
    if re.search(r"Operation not permitted|Permission denied", r.stderr):
        pytest.skip("nft -c needs root here")
    assert r.returncode == 0, r.stderr


def test_exact_rule_set_no_extra_statements():
    """Only these statements exist; an interpolated value cannot add a rule."""
    t = compile_lockdown(8080)
    body = [l.strip() for l in t.splitlines() if not l.startswith("#")]
    rules = [l for l in body if l.endswith("accept") or " accept " in l or "drop" in l]
    assert rules == [
        'iifname != "vh" accept',
        'ct state invalid counter drop comment "lockdown invalid"',
        'iifname "vh" ip saddr 10.200.0.2 ip daddr 10.200.0.1 tcp dport 8080 accept comment "workload port"',
        'counter drop comment "lockdown input drop"',
        'iifname "vh" counter drop comment "lockdown forward from workload"',
        'oifname "vh" counter drop comment "lockdown forward to workload"',
    ]
