"""Load + validate declarative cases (JSON always, YAML when PyYAML is installed)."""
from __future__ import annotations

import json
import os

REQUIRED = ("id", "cloud", "service", "steps")


class CaseError(Exception):
    pass


def validate(case: dict, src: str = "") -> dict:
    for k in REQUIRED:
        if k not in case:
            raise CaseError("%s: missing %r" % (src or case.get("id", "?"), k))
    if case["cloud"] == "aws":
        proto = case.get("protocol", "json")
        if proto not in ("query", "json", "rest-json"):
            raise CaseError("%s: bad protocol %r" % (case["id"], proto))
        if "signing_name" not in case:
            raise CaseError("%s: aws case needs signing_name" % case["id"])
        if proto == "query" and "api_version" not in case:
            raise CaseError("%s: query protocol needs api_version" % case["id"])
        if proto == "json" and "target_prefix" not in case:
            raise CaseError("%s: json protocol needs target_prefix" % case["id"])
    if case["cloud"] not in ("aws", "gcp", "azure"):
        raise CaseError("%s: unknown cloud %r" % (case["id"], case["cloud"]))
    if case["cloud"] == "gcp" and "real_host" not in case:
        raise CaseError("%s: gcp case needs real_host (e.g. secretmanager.googleapis.com)" % case["id"])
    if case["cloud"] in ("gcp", "azure"):
        for i, st in enumerate(case["steps"]):
            for blk in [st] + ([st["cleanup"]] if st.get("cleanup") else []):
                if not str(blk.get("path", "")).startswith("/"):
                    raise CaseError("%s step %d: REST step needs a path starting with /" % (case["id"], i))
                if blk.get("data_plane") == "keyvault" and "vault" not in blk:
                    raise CaseError("%s step %d: keyvault data-plane step needs vault" % (case["id"], i))
    if not case["steps"]:
        raise CaseError("%s: no steps" % case["id"])
    for i, st in enumerate(case["steps"]):
        if "op" not in st:
            raise CaseError("%s step %d: missing op" % (case["id"], i))
        if case.get("protocol") == "rest-json" and "path" not in st:
            raise CaseError("%s step %d: rest-json step needs path" % (case["id"], i))
    return case


def load_file(path: str) -> list:
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    if path.endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError:
            raise CaseError("%s: YAML needs PyYAML (pip install pyyaml); use .json" % path)
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    items = data if isinstance(data, list) else [data]
    return [validate(c, path) for c in items]


def load(paths) -> list:
    out = []
    for p in paths:
        if os.path.isdir(p):
            for n in sorted(os.listdir(p)):
                if n.endswith((".json", ".yaml", ".yml")):
                    out += load_file(os.path.join(p, n))
        else:
            out += load_file(p)
    ids = [c["id"] for c in out]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise CaseError("duplicate case ids: %s" % sorted(dup))
    return out
