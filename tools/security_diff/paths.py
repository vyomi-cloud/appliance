"""Minimal path getter: $.a.b[0].c, [*] wildcard. Returns list of matches."""
from __future__ import annotations

import re

_TOK = re.compile(r"\.?([^.\[\]]+)|\[(\d+|\*)\]")


def get(obj, path: str):
    cur = [obj]
    for name, idx in _TOK.findall(path[1:] if path.startswith("$") else path):
        nxt = []
        for c in cur:
            if name:
                if isinstance(c, dict) and name in c:
                    nxt.append(c[name])
            elif idx == "*":
                if isinstance(c, list):
                    nxt.extend(c)
            elif isinstance(c, list) and int(idx) < len(c):
                nxt.append(c[int(idx)])
        cur = nxt
    return cur


def first(obj, path: str, default=None):
    r = get(obj, path)
    return r[0] if r else default
