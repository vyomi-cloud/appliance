"""netsim lockdown compile: nftables text for the runner network plane (security pack).

Pure, stdlib only. The workload runs in netns `wl`, joined to the runner host by one veth pair
(host side `vh` 10.200.0.1/30, namespace side `vw` 10.200.0.2/30). The only thing the workload may
reach is the tunnel's workload port on the host side address. Everything else arriving from `vh`
(other ports, UDP, ICMP, IPv6, forwarded traffic to the internet or the runner's own IP) is dropped
with a counter.

The text is one `nft -f` transaction: create-if-missing, delete, full redefine, so it is re-runnable
and never leaves a half-applied ruleset. Both chains hook at priority -10 (before Docker's
iptables-nft filter chains), `drop` is final.

Run as a script: `python3 lockdown.py --port N [--host-if vh --host-ip 10.200.0.1 --ns-ip 10.200.0.2]`.
packaging/tunnel/pack/lockdown_nft.py is a byte-identical copy (a test asserts it).
"""
from __future__ import annotations

import argparse
import ipaddress
import re
import sys

TABLE = "vyomi"
DEFAULT_HOST_IF = "vh"
DEFAULT_HOST_IP = "10.200.0.1"
DEFAULT_NS_IP = "10.200.0.2"
_IFNAME = re.compile(r"^[A-Za-z0-9_.-]{1,15}$")


def _check(port, host_if, host_ip, ns_ip):
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"port must be an integer 1-65535, got {port!r}")
    # fullmatch: `$` would accept a trailing newline, which would be spliced into the nft text
    if (not isinstance(host_if, str) or not _IFNAME.fullmatch(host_if)
            or host_if in (".", "..")):
        raise ValueError(f"invalid interface name {host_if!r}")
    for ip in (host_ip, ns_ip):
        # str only: ipaddress also accepts ints/bytes, which would be interpolated unparsed
        if not isinstance(ip, str):
            raise ValueError(f"address must be a string, got {ip!r}")
        a = ipaddress.ip_address(ip)
        if a.version != 4 or str(a) != ip:
            raise ValueError(f"{ip} is not a canonical IPv4 address")
        if a.is_unspecified or a.is_multicast or a.is_loopback or a.is_reserved:
            raise ValueError(f"{ip} is not a usable unicast address")
    if host_ip == ns_ip:
        raise ValueError("host and namespace addresses must differ")


def compile_lockdown(port: int, host_if: str = DEFAULT_HOST_IF,
                     host_ip: str = DEFAULT_HOST_IP, ns_ip: str = DEFAULT_NS_IP) -> str:
    """Return the nft ruleset text confining traffic from `host_if` to tcp `port` on `host_ip`."""
    _check(port, host_if, host_ip, ns_ip)
    return f"""# vyomi pack lockdown: only tcp {host_ip}:{port} is reachable from {host_if}
table inet {TABLE}
delete table inet {TABLE}
table inet {TABLE} {{
  chain input {{
    type filter hook input priority -10; policy accept;
    iifname != "{host_if}" accept
    ct state invalid counter drop comment "lockdown invalid"
    iifname "{host_if}" ip saddr {ns_ip} ip daddr {host_ip} tcp dport {port} accept comment "workload port"
    counter drop comment "lockdown input drop"
  }}
  chain forward {{
    type filter hook forward priority -10; policy accept;
    iifname "{host_if}" counter drop comment "lockdown forward from workload"
    oifname "{host_if}" counter drop comment "lockdown forward to workload"
  }}
}}
"""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="print the pack lockdown nftables ruleset")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--host-if", default=DEFAULT_HOST_IF)
    p.add_argument("--host-ip", default=DEFAULT_HOST_IP)
    p.add_argument("--ns-ip", default=DEFAULT_NS_IP)
    a = p.parse_args(argv)
    try:
        sys.stdout.write(compile_lockdown(a.port, a.host_if, a.host_ip, a.ns_ip))
    except ValueError as e:
        sys.stderr.write(f"error: {e}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
