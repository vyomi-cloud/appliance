"""Local HTTP shim over the in-process AwsWireRouter (the same router the appliance and Nano relay serve), for runs
without a Docker appliance:  python3 -m tools.security_diff.inproc_server [--port 0]  -> prints the endpoint URL.
Stdlib only on the HTTP side; needs the repo importable (run from the repo root). Binds 127.0.0.1 only."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, REPO)


def make_server(port=0, router=None):
    from core.aws_wire_router import AwsWireRouter
    router = router or AwsWireRouter()
    lock = threading.Lock()     # the router's stores are not thread-safe

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _do(self):
            u = urlsplit(self.path)
            n = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(n) if n else b""
            with lock:
                out = asyncio.run(router.ahandle(self.command, u.path, dict(parse_qsl(u.query)), dict(self.headers), body))
            data = out.get("body") or b""
            if isinstance(data, str):
                data = data.encode()
            self.send_response(out["status"])
            for k, v in (out.get("headers") or {}).items():
                if k.lower() not in ("content-length", "transfer-encoding", "connection"):
                    self.send_header(k, str(v))
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _do

    return ThreadingHTTPServer(("127.0.0.1", port), H)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--repo", help="serve the core/ of another checkout (e.g. an exported feature branch) instead of this one")
    a = ap.parse_args()
    if a.repo:
        sys.path.insert(0, os.path.abspath(a.repo))
    srv = make_server(a.port)
    print("http://127.0.0.1:%d" % srv.server_address[1], flush=True)
    srv.serve_forever()
