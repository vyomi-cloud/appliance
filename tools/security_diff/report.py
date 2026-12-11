"""Render comparison results as JSON-able dict and Markdown."""
from __future__ import annotations

import datetime
import json


def service_grades(results: list, cases: dict = None) -> list:
    """Per cloud/service suggestion. A grade is only suggested from real-cloud runs (worst case wins); otherwise 'unverified'."""
    by = {}
    for r in results:
        by.setdefault((r["cloud"], r["service"]), []).append(r)
    out = []
    for (cloud, svc), rs in sorted(by.items()):
        ran = [r["suggested_grade"] for r in rs if r["real"] == "ran" and r["suggested_grade"] in ("A", "B", "C", "D")]
        ok = sum(1 for r in rs if r["vyomi_ok"])
        absent = [r["id"] for r in rs if r["suggested_grade"] in ("D?", "D")]
        ceil = [r["ceiling"] for r in rs if r.get("ceiling")]
        if ran and len(ran) == len(rs):
            g, basis = max(ran), "real-cloud run of all %d case(s)" % len(rs)
        elif ran:
            g, basis = max(ran), "real-cloud run of %d of %d case(s); the rest did not run (%s)" % (
                len(ran), len(rs), ", ".join(sorted({r["real"] for r in rs if r["real"] != "ran"})))
        elif absent and len(absent) == len(rs):
            g, basis = "D?", "Vyomi does not serve these calls on this build (%s)" % ", ".join(absent)
        else:
            g = "unverified"
            basis = "Vyomi-only: %d/%d case(s) meet their expectations; " % (ok, len(rs))
            basis += ("capability is rule/detection based, so the ceiling is C even if a real run matches" if ceil
                      else "a real-account run is needed before A or B can be claimed")
            if absent:
                basis += "; partly absent: %s" % ", ".join(absent)
        out.append({"cloud": cloud, "service": svc, "cases": len(rs), "vyomi_ok": ok, "grade": g, "basis": basis})
    return out


def build(results: list, meta: dict) -> dict:
    grades = {}
    for r in results:
        g = r["suggested_grade"] or "none"
        grades[g] = grades.get(g, 0) + 1
    return {"generated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "meta": meta, "summary": {
        "cases": len(results), "vyomi_ok": sum(1 for r in results if r["vyomi_ok"]),
        "real_ran": sum(1 for r in results if r["real"] == "ran"), "grades": grades,
        "with_diffs": sum(1 for r in results if r["diffs"])},
            "service_grades": service_grades(results), "results": results}


DEFAULT_TEMPLATE = """# Security differential report

Generated $generated. Vyomi endpoint: `$endpoint` - real cloud: $real

$summary

## Per-service grade suggestions

$service_grades

## Cases

$cases

$details

Grades are suggestions for a human to confirm: A same result, B wire-faithful, C rules-only, D absent. 'unverified' = no real-cloud run, so neither A nor B can be claimed.
Suggested wording for the service grade table in the capability files: use the grade column only when its basis says 'real-cloud run'.
"""


def to_markdown(rep: dict, template: str = None) -> str:
    """Render with string.Template placeholders: $generated $endpoint $real $summary $service_grades $cases $details."""
    import string
    s, m = rep["summary"], rep["meta"]
    summary = "Cases %d, Vyomi expectations met %d, real runs %d, with diffs %d. Grades: %s" % (
        s["cases"], s["vyomi_ok"], s["real_ran"], s["with_diffs"], ", ".join("%s=%d" % kv for kv in sorted(s["grades"].items())))
    sg = ["| Cloud | Service | Cases | Vyomi ok | Suggested grade | Basis |", "|---|---|---|---|---|---|"]
    for g in rep.get("service_grades", []):
        sg.append("| %s | %s | %d | %d | %s | %s |" % (g["cloud"], g["service"], g["cases"], g["vyomi_ok"], g["grade"], g["basis"]))
    cs = ["| Case | Vyomi | Real | Suggested grade | Diffs |", "|---|---|---|---|---|"]
    for r in rep["results"]:
        cs.append("| %s | %s | %s | %s | %d |" % (r["id"], "ok" if r["vyomi_ok"] else "FAIL", r["real"], r["suggested_grade"], len(r["diffs"])))
    L = []
    for r in rep["results"]:
        if r["diffs"] or r["vyomi_problems"] or r["notes"]:
            L += ["", "### %s" % r["id"]]
            L += ["- Vyomi problem: %s" % p for p in r["vyomi_problems"]]
            L += ["- Note: %s" % n for n in r["notes"]]
            for d in r["diffs"]:
                L.append("- %s `%s` %s: vyomi=%s real=%s" % (d["step"], d["kind"], d.get("path", ""), json.dumps(d.get("vyomi")), json.dumps(d.get("real"))))
    return string.Template(template or DEFAULT_TEMPLATE).safe_substitute(
        generated=rep.get("generated", ""), endpoint=m.get("endpoint"), real=m.get("real"), summary=summary,
        service_grades="\n".join(sg), cases="\n".join(cs), details="\n".join(L).strip("\n")) .rstrip("\n") + "\n"
