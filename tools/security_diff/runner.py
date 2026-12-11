"""Execute one case on one side (vyomi | real). Steps run in order; captures feed later steps; cleanups always run (reverse)."""
from __future__ import annotations

import copy
import re

from . import paths, safety
from .normalize import normalize, shape

_VAR = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def subst(obj, vars_: dict):
    if isinstance(obj, dict):
        return {k: subst(v, vars_) for k, v in obj.items()}
    if isinstance(obj, list):
        return [subst(v, vars_) for v in obj]
    if isinstance(obj, str):
        return _VAR.sub(lambda m: str(vars_.get(m.group(1), m.group(0))), obj)
    return obj


def _observe(step, resp, bindings):
    body = resp.body if resp.body is not None else {}
    paths_ = step.get("observe")
    if paths_:
        return {p: normalize(paths.get(body, p), bindings) for p in paths_}
    return {"$": normalize(body, bindings)}


def _check_expect(step, resp, observed) -> list:
    exp, fails = step.get("expect") or {}, []
    if "status" in exp and resp.status != exp["status"]:
        fails.append("status %s != expected %s" % (resp.status, exp["status"]))
    if exp.get("error", "") != (resp.code or "") and ("error" in exp or resp.code):
        if "error" in exp or exp.get("status", 200) < 400:
            fails.append("error %r != expected %r" % (resp.code, exp.get("error", "")))
    for p, want in (exp.get("fields") or {}).items():
        got = observed.get(p)
        got = got[0] if isinstance(got, list) and len(got) == 1 else got
        if got != want:
            fails.append("%s: got %r expected %r" % (p, got, want))
    return fails


def run_case(case: dict, client, side: str, env=None) -> dict:
    """Returns {side, steps:[...], cleanup:[...], aborted, refused}. For side=='real' the safety allowlist is enforced first."""
    res = {"side": side, "steps": [], "cleanup": [], "aborted": None, "refused": None}
    cloud = case["cloud"]
    if side == "real":
        try:
            (safety.validate_case_for_real if cloud == "aws" else safety.validate_rest_case_for_real)(case, env)
        except safety.SafetyError as e:
            res["refused"] = str(e)
            return res
    mode = (case.get("real") or {}).get("mode", "readonly")
    vars_, bindings, stack = dict(getattr(client, "ctx", None) or {}), {}, []
    for k, v in list(vars_.items()):     # per-side context (project / subscription / run id) -> stable placeholders
        bindings[str(v)] = k
    gate = (lambda st_, cl: safety.check_op(case["service"], st_["op"], mode, cl, env)) if cloud == "aws" else \
           (lambda st_, cl: safety.check_rest(case, st_, mode, cl, env))
    try:
        for i, st in enumerate(case["steps"]):
            st2 = subst(copy.deepcopy(st), vars_)
            if side == "real" and st.get("vyomi_only"):
                res["steps"].append({"name": st.get("name", st["op"]), "op": st["op"], "status": -2, "error": "", "observed": {}, "shape": {},
                                     "expect_failures": [], "skipped": "vyomi-only step (no real-cloud equivalent)"})
                continue
            if side == "real":
                gate(st2, False)
            resp = client.call(case, st2)
            ok = 0 < resp.status < 400
            for var, p in (st.get("capture") or {}).items():
                v = paths.first(resp.body, p)
                if v is None:
                    if ok:
                        res["aborted"] = "step %d capture %s found nothing at %s" % (i, var, p)
                else:
                    vars_[var] = v
                    bindings[str(v)] = var
            observed = _observe(st, resp, bindings)
            rec = {"name": st.get("name", st["op"]), "op": st["op"], "status": resp.status, "error": resp.code,
                   "observed": observed, "shape": shape(resp.body if resp.body is not None else {}),
                   "expect_failures": _check_expect(st, resp, observed),
                   "expects_error": ((st.get("expect") or {}).get("status") or 0) >= 400}
            res["steps"].append(rec)
            if ok and st.get("cleanup"):
                stack.append(st["cleanup"])
            exp_status = (st.get("expect") or {}).get("status")
            if (not ok and not (exp_status and exp_status >= 400) and not st.get("allow_error")) or res["aborted"]:
                res["aborted"] = res["aborted"] or "step %d (%s) failed: %s %s" % (i, st["op"], resp.status, resp.code or resp.message)
                break
    finally:
        for cl in reversed(stack):
            c2 = subst(copy.deepcopy(cl), vars_)
            try:
                if side == "real":
                    gate(c2, True)
                r = client.call(case, c2)
                res["cleanup"].append({"op": c2["op"], "status": r.status, "error": r.code})
            except Exception as e:  # cleanup must never mask the result; surface it
                res["cleanup"].append({"op": c2.get("op"), "status": -1, "error": "cleanup-failed: %s" % e})
    return res
