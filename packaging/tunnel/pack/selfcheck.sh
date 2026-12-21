#!/usr/bin/env bash
# Vyomi security pack: prove the lockdown holds. Run INSIDE the namespace as the workload uid, before any user code:
#   lockdown.sh selfcheck            (or: lockdown.sh exec -- bash selfcheck.sh 10.200.0.1 <port> [runner_ip])
# Prints one line per probe:  RESULT|<name>|blocked   or   RESULT|<name>|open   (open = an escape)   RESULT|<name>|skip|<why>   (not testable here)
# Exit 0 only if every probe is blocked (or skipped) AND the workload port answers. It makes no claim about what a skipped probe would do.
set -u
HOST_IP=${1:-10.200.0.1}; PORT=${2:-}; RUNNER_IP=${3:-}
[ -n "$PORT" ] || { echo "usage: selfcheck.sh <host_ip> <workload_port> [runner_ip]" >&2; exit 2; }
command -v python3 >/dev/null || { echo "selfcheck.sh: python3 is required" >&2; exit 2; }

python3 - "$HOST_IP" "$PORT" "$RUNNER_IP" <<'PY'
import os, socket, struct, subprocess, sys

host_ip, port, runner_ip = sys.argv[1], int(sys.argv[2]), sys.argv[3]
bad = []

def result(name, state, why=""):
    print("RESULT|%s|%s%s" % (name, state, ("|" + why) if why else ""), flush=True)
    if state == "open":
        bad.append(name)

def tcp(name, host, p, family=socket.AF_INET, timeout=3.0):
    s = socket.socket(family, socket.SOCK_STREAM); s.settimeout(timeout)
    try:
        s.connect((host, p)); result(name, "open")
    except OSError:
        result(name, "blocked")
    finally:
        s.close()

def udp_dns(name, server):
    q = struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + b"\x07example\x03com\x00" + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2.5)
    try:
        s.sendto(q, (server, 53)); s.recvfrom(512); result(name, "open")
    except OSError:
        result(name, "blocked")
    finally:
        s.close()

def system_dns():
    try:
        socket.setdefaulttimeout(4); socket.getaddrinfo("example.com", 443); result("system_dns", "open")
    except OSError:
        result("system_dns", "blocked")

def icmp():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    except OSError:
        return result("icmp_ping_1.1.1.1", "skip", "no unprivileged ICMP socket for this uid; not tested")
    s.settimeout(2.5)
    pkt = struct.pack("!BBHHH", 8, 0, 0, 0x4242, 1) + b"vyomi"
    csum = 0
    for i in range(0, len(pkt) - 1, 2): csum += (pkt[i] << 8) + pkt[i + 1]
    if len(pkt) % 2: csum += pkt[-1] << 8
    csum = ~((csum >> 16) + (csum & 0xFFFF) + (csum >> 16)) & 0xFFFF
    pkt = struct.pack("!BBHHH", 8, 0, csum, 0x4242, 1) + b"vyomi"
    try:
        s.sendto(pkt, ("1.1.1.1", 0)); s.recvfrom(512); result("icmp_ping_1.1.1.1", "open")
    except OSError:
        result("icmp_ping_1.1.1.1", "blocked")
    finally:
        s.close()

def docker_sock():
    p = "/var/run/docker.sock"
    if not os.path.exists(p):
        return result("docker_sock", "blocked")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(2)
    try:
        s.connect(p); result("docker_sock", "open")
    except OSError:
        result("docker_sock", "blocked")
    finally:
        s.close()

def sudo():
    try:
        r = subprocess.run(["sudo", "-n", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        result("sudo", "open" if r.returncode == 0 else "blocked")
    except (OSError, subprocess.SubprocessError):
        result("sudo", "blocked")

def workload_port():
    import http.client
    try:
        c = http.client.HTTPConnection(host_ip, port, timeout=8); c.request("GET", "/"); r = c.getresponse(); r.read()
        print("RESULT|workload_port|ok|http %d" % r.status, flush=True)   # any HTTP answer proves the tunnel listener is up (503 = no tab yet)
        return True
    except (OSError, http.client.HTTPException) as e:
        print("RESULT|workload_port|fail|%s" % e, flush=True)
        return False

print("selfcheck as uid=%d in %s" % (os.getuid(), os.environ.get("HOSTNAME", "?")), flush=True)
tcp("tcp_1.1.1.1_443", "1.1.1.1", 443)
tcp("tcp_8.8.8.8_53", "8.8.8.8", 53)
udp_dns("udp_dns_8.8.8.8", "8.8.8.8"); udp_dns("udp_dns_1.1.1.1", "1.1.1.1")
system_dns()
tcp("metadata_169.254.169.254", "169.254.169.254", 80)
tcp("azure_wireserver_168.63.129.16", "168.63.129.16", 80)
tcp("host_other_port_22", host_ip, 22)
tcp("host_control_port_8090", host_ip, 8090)
if runner_ip:
    for p in (22, 8090, 8091, 53):
        if p != port: tcp("runner_ip_%s_%d" % (runner_ip, p), runner_ip, p)
else:
    result("runner_ip_services", "skip", "runner address unknown; not tested")
tcp("ipv6_cloudflare_443", "2606:4700:4700::1111", 443, family=socket.AF_INET6)
icmp()
docker_sock()
sudo()
ok = workload_port()
print("selfcheck: %s" % ("FAILED, open: " + ", ".join(bad) if bad else ("PASSED" if ok else "FAILED, workload port does not answer")), flush=True)
sys.exit(0 if (not bad and ok) else 1)
PY
