"""Render comparison results as JSON-able dict and Markdown."""
from __future__ import annotations

import datetime
import json


def build(results: list, meta: dict) -> dict:
    grades = {}
    for r in results:
        g = r["suggested_grade"] or "none"
        grades[g] = grades.get(g, 0) + 1
    return {"generated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "meta": meta, "summary": {
        "cases": len(results), "vyomi_ok": sum(1 for r in results if r["vyomi_ok"]),
        "real_ran": sum(1 for r in results if r["real"] == "ran"), "grades": grades,
        "with_diffs": sum(1 for r in results if r["diffs"])}, "results": results}


def to_markdown(rep: dict) -> str:
    s, m = rep["summary"], rep["meta"]
    L = ["# Security differential report", "", "Vyomi endpoint: `%s` - real cloud: %s" % (m.get("endpoint"), m.get("real")), "",
         "Cases %d, Vyomi expectations met %d, real runs %d, with diffs %d. Grades: %s" % (
             s["cases"], s["vyomi_ok"], s["real_ran"], s["with_diffs"], ", ".join("%s=%d" % kv for kv in sorted(s["grades"].items()))), "",
         "| Case | Vyomi | Real | Suggested grade | Diffs |", "|---|---|---|---|---|"]
    for r in rep["results"]:
        L.append("| %s | %s | %s | %s | %d |" % (r["id"], "ok" if r["vyomi_ok"] else "FAIL", r["real"], r["suggested_grade"], len(r["diffs"])))
    for r in rep["results"]:
        if r["diffs"] or r["vyomi_problems"] or r["notes"]:
            L += ["", "## %s" % r["id"]]
            L += ["- Vyomi problem: %s" % p for p in r["vyomi_problems"]]
            L += ["- Note: %s" % n for n in r["notes"]]
            for d in r["diffs"]:
                L.append("- %s `%s` %s: vyomi=%s real=%s" % (d["step"], d["kind"], d.get("path", ""), json.dumps(d.get("vyomi")), json.dumps(d.get("real"))))
    L += ["", "Grades are suggestions: A same result, B wire-faithful, C rules-only, D absent. 'unverified' = no real-cloud run."]
    return "\n".join(L) + "\n"
