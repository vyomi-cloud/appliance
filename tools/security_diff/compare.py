"""Diff two side results and suggest a faithfulness grade.

Grades (suggestions only, a human confirms):
  A  same result as the real cloud (status, error code, observed fields, response shape all equal after normalization)
  B  wire-faithful: status + error code equal and no response field missing/mistyped, but values differ
  C  rules-only: Vyomi behaviour differs in shape/status, or the capability is a Vyomi rule engine (case.detection)
  D  absent: Vyomi answers unknown operation / 404 / 501 for a call the real cloud serves
Without a real run no grade is claimed: the result is "unverified" with a ceiling.
"""
from __future__ import annotations


def _shape_diff(a, b, path="$"):
    """Fields in `a` (real) missing from / mistyped in `b` (vyomi), plus extras in b."""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a:
            if k not in b:
                out.append(("missing-in-vyomi", "%s.%s" % (path, k)))
            else:
                out += _shape_diff(a[k], b[k], "%s.%s" % (path, k))
        for k in b:
            if k not in a:
                out.append(("extra-in-vyomi", "%s.%s" % (path, k)))
    elif isinstance(a, list) and isinstance(b, list):
        if a and b:
            out += _shape_diff(a[0], b[0], path + "[]")
        elif a and not b:
            out.append(("list-empty-in-vyomi", path))
    elif a != b:
        out.append(("type-differs", "%s real=%s vyomi=%s" % (path, a, b)))
    return out


def compare_case(case: dict, vy: dict, real: dict = None) -> dict:
    out = {"id": case["id"], "service": case["service"], "cloud": case["cloud"], "description": case.get("description", ""),
           "vyomi_ok": not vy["aborted"] and not any(s["expect_failures"] for s in vy["steps"]),
           "vyomi_problems": ([vy["aborted"]] if vy["aborted"] else []) + ["%s: %s" % (s["name"], f) for s in vy["steps"] for f in s["expect_failures"]],
           "real": "not-run", "diffs": [], "notes": [], "suggested_grade": None, "ceiling": None}
    detection = bool(case.get("detection"))
    if detection:
        out["ceiling"] = "C"
        out["notes"].append("detection capability: Vyomi rules, never better than C regardless of match")
    absent = any((s["status"] in (404, 501) and not s.get("expects_error")) or s["error"] in ("UnknownOperationException", "UnknownOperation", "InvalidAction", "UnrecognizedClientException")
                 for s in vy["steps"])
    if real is None:
        out["suggested_grade"] = "D?" if absent else "unverified"
        out["notes"].append("no real-cloud run: grade cannot be A or B until compared")
        return out
    if real["refused"]:
        out["real"] = "refused"
        out["notes"].append("real side refused by safety allowlist: %s" % real["refused"])
        out["suggested_grade"] = "D?" if absent else "unverified"
        return out
    out["real"] = "aborted" if real["aborted"] else "ran"
    if real["aborted"]:
        out["notes"].append("real side aborted: %s" % real["aborted"])
    bad_cleanup = [c for c in real["cleanup"] if not (0 < c["status"] < 400)]
    if bad_cleanup:
        out["notes"].append("REAL CLEANUP FAILED, delete by hand: %s" % bad_cleanup)
    sev = 0   # 0 = A, 1 = B, 2 = C
    for i, (v, r) in enumerate(zip(vy["steps"], real["steps"])):
        n = v["name"]
        if r.get("skipped"):
            out["notes"].append("step %s ran on Vyomi only (%s)" % (n, r["skipped"]))
            continue
        if v["status"] != r["status"]:
            out["diffs"].append({"step": n, "kind": "status", "vyomi": v["status"], "real": r["status"]})
            sev = max(sev, 2)
        if v["error"] != r["error"]:
            out["diffs"].append({"step": n, "kind": "error-code", "vyomi": v["error"], "real": r["error"]})
            sev = max(sev, 2)
        for p in sorted(set(v["observed"]) | set(r["observed"])):
            if v["observed"].get(p) != r["observed"].get(p):
                out["diffs"].append({"step": n, "kind": "value", "path": p, "vyomi": v["observed"].get(p), "real": r["observed"].get(p)})
                sev = max(sev, 1)
        for kind, p in _shape_diff(r["shape"], v["shape"]):
            out["diffs"].append({"step": n, "kind": kind, "path": p})
            sev = max(sev, 2 if kind in ("missing-in-vyomi", "type-differs", "list-empty-in-vyomi") else sev)
    if len(vy["steps"]) != len(real["steps"]):
        out["diffs"].append({"step": "*", "kind": "steps-executed", "vyomi": len(vy["steps"]), "real": len(real["steps"])})
        sev = 2
    if absent and sev:
        grade = "D"
    else:
        grade = "ABC"[sev]
    if out["ceiling"] and grade < out["ceiling"]:
        grade = out["ceiling"]
    out["suggested_grade"] = grade
    return out
