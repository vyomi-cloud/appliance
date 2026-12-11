"""Cloud Armor, VPC Service Controls and IAP behavior engines, offline (run: PYTHONPATH=. python3 tests/conformance/test_gcp_security_core.py)."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from core.aws_wire_router import AwsWireRouter  # noqa: E402
from core import gcp_security_core as sec, gcp_cel_core as cel  # noqa: E402

AwsWireRouter.STRICT_GCP_PROJECT = False
R = AwsWireRouter()
PASS = FAIL = 0
P = "sec-proj-1"


def check(name, ok, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + (1 if ok else 0), FAIL + (0 if ok else 1)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{' - ' + str(detail)[:300] if detail and not ok else ''}")


def call(method, path, body=None, query=None):
    out = R.handle(method, path, query or {}, {}, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"{}")
    except Exception:
        return out["status"], {}


# ── CEL ───────────────────────────────────────────────────────────────────────────────
env = {"a": {"b": [1, 2, 3], "s": "Hello"}, "m": {"k": "v"}}
check("cel: in / && / ||", cel.evaluate("2 in a.b && !(5 in a.b) || false", env) is True)
check("cel: string methods", cel.evaluate("a.s.lower().startsWith('he') && a.s.contains('ell') && a.s.matches('^H.*o$')", env))
check("cel: missing key absorbed by ||", cel.evaluate("m.nope == 'x' || true", env) is True)
check("cel: exists macro", cel.evaluate("a.b.exists(x, x > 2)", env) is True)
try:
    cel.compile_expr("a ==")
    check("cel: syntax error raised", False)
except cel.CelSyntaxError:
    check("cel: syntax error raised", True)

# ── Cloud Armor ───────────────────────────────────────────────────────────────────────
base = f"/compute/v1/projects/{P}/global/securityPolicies"
st, d = call("POST", base, {"name": "edge-policy", "description": "d"})
check("armor: insert is an operation", st == 200 and d.get("kind") == "compute#operation", d)
st, d = call("GET", base + "/edge-policy")
check("armor: default rule exists at priority 2147483647", st == 200 and d["rules"][-1]["priority"] == 2147483647 and d["rules"][-1]["action"] == "allow", d)
check("armor: duplicate insert 409", call("POST", base, {"name": "edge-policy"})[0] == 409)
check("armor: bad name 400", call("POST", base, {"name": "Bad_Name"})[0] == 400)

rules = [
    {"priority": 100, "action": "deny(403)", "match": {"versionedExpr": "SRC_IPS_V1", "config": {"srcIpRanges": ["203.0.113.0/24"]}}, "description": "block range"},
    {"priority": 200, "action": "deny(404)", "match": {"expr": {"expression": "request.path.matches('/admin') && !inIpRange(origin.ip, '10.0.0.0/8')"}}},
    {"priority": 300, "action": "deny(403)", "match": {"expr": {"expression": "evaluatePreconfiguredExpr('sqli-v33-stable')"}}},
    {"priority": 310, "action": "deny(403)", "match": {"expr": {"expression": "evaluatePreconfiguredWaf('xss-v33-stable', {'sensitivity': 1})"}}},
    {"priority": 400, "action": "deny(502)", "preview": True, "match": {"expr": {"expression": "request.headers['user-agent'].contains('curl')"}}},
    {"priority": 500, "action": "throttle", "match": {"versionedExpr": "SRC_IPS_V1", "config": {"srcIpRanges": ["198.51.100.0/24"]}},
     "rateLimitOptions": {"rateLimitThreshold": {"count": 3, "intervalSec": 60}, "conformAction": "allow", "exceedAction": "deny(429)", "enforceOnKey": "IP"}},
    {"priority": 600, "action": "rate_based_ban", "match": {"expr": {"expression": "request.path == '/login'"}},
     "rateLimitOptions": {"rateLimitThreshold": {"count": 2, "intervalSec": 10}, "banThreshold": {"count": 3, "intervalSec": 10}, "banDurationSec": 120,
                          "exceedAction": "deny(403)", "enforceOnKey": "IP"}},
]
for r in rules:
    st, d = call("POST", base + "/edge-policy/addRule", r)
    check("armor: addRule %s" % r["priority"], st == 200, d)
check("armor: duplicate priority 400", call("POST", base + "/edge-policy/addRule", rules[0])[0] == 400)
check("armor: bad action 400", call("POST", base + "/edge-policy/addRule", {"priority": 7, "action": "deny(418)", "match": rules[0]["match"]})[0] == 400)
check("armor: bad expression 400", call("POST", base + "/edge-policy/addRule", {"priority": 8, "action": "allow", "match": {"expr": {"expression": "request.path =="}}})[0] == 400)
check("armor: unknown WAF set 400", call("POST", base + "/edge-policy/addRule", {"priority": 9, "action": "allow", "match": {"expr": {"expression": "evaluatePreconfiguredExpr('nope-v1')"}}})[0] == 400)
check("armor: bad priority 400", call("POST", base + "/edge-policy/addRule", {"priority": -1, "action": "allow", "match": rules[0]["match"]})[0] == 400)
st, d = call("GET", base + "/edge-policy/getRule", query={"priority": "100"})
check("armor: getRule", st == 200 and d["action"] == "deny(403)", d)
st, d = call("GET", base + "/edge-policy")
check("armor: rules kept in priority order", [r["priority"] for r in d["rules"]] == sorted(r["priority"] for r in d["rules"]))
st, d = call("GET", base + "/listPreconfiguredExpressionSets")
check("armor: expression sets listed", any(s["id"] == "sqli-v33-stable" for s in d["preconfiguredExpressionSets"]["wafRules"]["expressionSets"]))


def ev(req, **kw):
    st, d = call("POST", base + "/edge-policy/evaluate", dict({"request": req}, **kw))
    assert st == 200, d
    return d


d = ev({"ip": "203.0.113.9", "path": "/"})
check("armor: IP range deny 403", d["decision"] == "DENY" and d["httpStatus"] == 403 and d["matchedRule"]["priority"] == 100, d)
d = ev({"ip": "8.8.8.8", "path": "/admin/x"})
check("armor: CEL path + inIpRange -> 404", d["httpStatus"] == 404 and d["matchedRule"]["priority"] == 200, d)
d = ev({"ip": "10.1.1.1", "path": "/admin/x"})
check("armor: internal IP skips the admin rule", d["decision"] == "ALLOW" and d["matchedRule"]["priority"] == 2147483647, d)
d = ev({"ip": "8.8.8.8", "path": "/items", "query": "id=1%27%20UNION%20SELECT%20password%20FROM%20users--"})
check("armor: sqli matched (url-encoded)", d["httpStatus"] == 403 and d["matchedRule"]["priority"] == 300 and any("sqli" in s for s in d["wafSignatures"]), d)
d = ev({"ip": "8.8.8.8", "path": "/items", "query": "id=42&name=bob"})
check("armor: benign query allowed", d["decision"] == "ALLOW", d)
d = ev({"ip": "8.8.8.8", "path": "/s", "query": "q=<script>alert(1)</script>"})
check("armor: xss matched", d["httpStatus"] == 403 and d["matchedRule"]["priority"] == 310, d)
d = ev({"ip": "8.8.8.8", "path": "/s", "query": "q=<img src=x onerror=alert(1)>"})
check("armor: xss sensitivity 1 ignores level-2 signature only when no level-1 hit", d["decision"] == "DENY")   # onerror is level 1
d = ev({"ip": "8.8.8.8", "path": "/s", "query": "q=<svg src=x>"})
check("armor: xss sensitivity 1 skips level-2 only signature", d["decision"] == "ALLOW", d)
d = ev({"ip": "8.8.8.8", "path": "/", "headers": {"User-Agent": "curl/8.0"}})
check("armor: preview rule reported, not enforced", d["decision"] == "ALLOW" and d["previewMatches"] and d["previewMatches"][0]["priority"] == 400, d)
now = 1_000_000.0
res = [ev({"ip": "198.51.100.7", "path": "/"}, now=now + i) for i in range(5)]
check("armor: throttle allows 3 then denies 429", [r["decision"] for r in res] == ["ALLOW"] * 3 + ["DENY"] * 2 and res[3]["httpStatus"] == 429, [r["decision"] for r in res])
d = ev({"ip": "198.51.100.8", "path": "/"}, now=now)
check("armor: throttle is keyed per IP", d["decision"] == "ALLOW", d)
d = ev({"ip": "198.51.100.7", "path": "/"}, now=now + 120)
check("armor: throttle window slides", d["decision"] == "ALLOW", d)
seq = [ev({"ip": "9.9.9.9", "path": "/login"}, now=now + i * 0.5) for i in range(5)]
check("armor: rate_based_ban bans after the ban threshold", [r["decision"] for r in seq][:2] == ["ALLOW", "ALLOW"] and seq[-1]["decision"] == "DENY" and seq[-1]["banned"], [r["decision"] for r in seq])
d = ev({"ip": "9.9.9.9", "path": "/login"}, now=now + 60)
check("armor: ban holds for banDurationSec", d["decision"] == "DENY" and d["banned"], d)
d = ev({"ip": "9.9.9.9", "path": "/login"}, now=now + 200)
check("armor: ban expires", d["decision"] == "ALLOW", d)
st, d = call("POST", base + "/edge-policy/patchRule", {"action": "deny(403)"}, {"priority": "100"})
check("armor: patchRule", st == 200, d)
st, d = call("POST", base + "/edge-policy/removeRule", None, {"priority": "100"})
check("armor: removeRule", st == 200)
check("armor: removed rule no longer matches", ev({"ip": "203.0.113.9", "path": "/"})["decision"] == "ALLOW")
check("armor: default rule cannot be removed", call("POST", base + "/edge-policy/removeRule", None, {"priority": "2147483647"})[0] == 400)
check("armor: removeRule unknown 404", call("POST", base + "/edge-policy/removeRule", None, {"priority": "12345"})[0] == 404)
check("armor: delete still served by the schema store", call("DELETE", base + "/edge-policy")[0] == 200 and call("GET", base + "/edge-policy")[0] == 404)
check("armor: evaluate unknown policy 404", call("POST", base + "/nope/evaluate", {"request": {}})[0] == 404)

# ── Access Context Manager / VPC Service Controls ─────────────────────────────────────
st, op = call("POST", "/v1/accessPolicies", {"parent": "organizations/123", "title": "corp"})
check("acm: create policy (LRO done)", st == 200 and op["done"], op)
pol = op["response"]["name"]
pid = pol.split("/")[1]
check("acm: second org policy 409", call("POST", "/v1/accessPolicies", {"parent": "organizations/123", "title": "x"})[0] == 409)
check("acm: get operation", call("GET", "/v1/" + op["name"])[0] == 200)
check("acm: list by parent", len(call("GET", "/v1/accessPolicies", query={"parent": "organizations/123"})[1]["accessPolicies"]) == 1)
lv_office = f"{pol}/accessLevels/office"
lv_vip = f"{pol}/accessLevels/vip"
st, d = call("POST", f"/v1/{pol}/accessLevels", {"name": lv_office, "title": "Office", "basic": {"conditions": [{"ipSubnetworks": ["198.51.100.0/24"]}]}})
check("acm: create ip level", st == 200, d)
check("acm: level needs basic or custom", call("POST", f"/v1/{pol}/accessLevels", {"name": f"{pol}/accessLevels/bad"})[0] == 400)
check("acm: level bad CIDR 400", call("POST", f"/v1/{pol}/accessLevels", {"name": f"{pol}/accessLevels/bad2", "basic": {"conditions": [{"ipSubnetworks": ["nope"]}]}})[0] == 400)
call("POST", f"/v1/{pol}/accessLevels", {"name": lv_vip, "title": "VIP", "basic": {"combiningFunction": "AND", "conditions": [
    {"members": ["user:vip@corp.com"], "requiredAccessLevels": [lv_office]}]}})
call("POST", f"/v1/{pol}/accessLevels", {"name": f"{pol}/accessLevels/eu", "custom": {"expr": {"expression": "origin.region_code in ['DE','FR']"}}})

PA, PB, PX = "projects/111111111111", "projects/222222222222", "projects/333333333333"
per_a = f"{pol}/servicePerimeters/prod"
st, d = call("POST", f"/v1/{pol}/servicePerimeters", {"name": per_a, "title": "prod", "status": {
    "resources": [PA], "restrictedServices": ["storage.googleapis.com"], "accessLevels": [lv_office],
    "ingressPolicies": [{"ingressFrom": {"identities": ["serviceAccount:ci@x.iam.gserviceaccount.com"], "sources": [{"accessLevel": "*"}]},
                         "ingressTo": {"operations": [{"serviceName": "storage.googleapis.com", "methodSelectors": [{"method": "google.storage.objects.get"}]}], "resources": ["*"]}}],
    "egressPolicies": [{"egressFrom": {"identityType": "ANY_SERVICE_ACCOUNT"}, "egressTo": {"operations": [{"serviceName": "storage.googleapis.com"}], "resources": [PX]}}]}})
check("acm: create regular perimeter", st == 200, d)
check("acm: project in two regular perimeters 400", call("POST", f"/v1/{pol}/servicePerimeters", {"name": f"{pol}/servicePerimeters/dup", "status": {"resources": [PA]}})[0] == 400)
check("acm: resources must be project numbers 400", call("POST", f"/v1/{pol}/servicePerimeters", {"name": f"{pol}/servicePerimeters/b", "status": {"resources": ["projects/my-proj"]}})[0] == 400)
check("acm: unknown access level 400", call("POST", f"/v1/{pol}/servicePerimeters", {"name": f"{pol}/servicePerimeters/c", "status": {"resources": [PB], "accessLevels": [f"{pol}/accessLevels/ghost"]}})[0] == 400)
check("acm: bridge cannot restrict services 400", call("POST", f"/v1/{pol}/servicePerimeters", {"name": f"{pol}/servicePerimeters/br", "perimeterType": "PERIMETER_TYPE_BRIDGE", "status": {"resources": [PA, PB], "restrictedServices": ["storage.googleapis.com"]}})[0] == 400)
check("acm: access level in use cannot be deleted", call("DELETE", f"/v1/{lv_office}")[0] == 400)


def acc(**c):
    st, d = call("POST", f"/v1/{pol}:evaluateAccess", {"call": dict({"service": "storage.googleapis.com", "method": "google.storage.objects.get", "targetProject": PA}, **c)})
    assert st == 200, d
    return d


d = acc(identity="user:a@corp.com", ip="203.0.113.5")
check("vpcsc: outside caller with no level -> violation", not d["allowed"] and d["violations"][0]["reason"] == "NO_MATCHING_ACCESS_LEVEL" and d["httpStatus"] == 403, d)
check("vpcsc: error carries VPC_SERVICE_CONTROLS + unique id", "vpcServiceControlsUniqueIdentifier" in d["error"]["message"] and d["error"]["details"][0]["violations"][0]["type"] == "VPC_SERVICE_CONTROLS", d)
d = acc(identity="user:a@corp.com", ip="198.51.100.20")
check("vpcsc: access level (corporate IP) allows", d["allowed"] and lv_office in d["accessLevelsSatisfied"], d)
d = acc(identity="user:a@corp.com", ip="203.0.113.5", service="bigquery.googleapis.com")
check("vpcsc: unrestricted service not enforced", d["allowed"], d)
d = acc(identity="user:a@corp.com", ip="203.0.113.5", targetProject=PB)
check("vpcsc: target outside any perimeter is open", d["allowed"], d)
d = acc(identity="serviceAccount:ci@x.iam.gserviceaccount.com", ip="203.0.113.5")
check("vpcsc: ingress rule allows the named SA + method", d["allowed"], d)
d = acc(identity="serviceAccount:ci@x.iam.gserviceaccount.com", ip="203.0.113.5", method="google.storage.objects.delete")
check("vpcsc: ingress rule method mismatch -> violation", not d["allowed"], d)
d = acc(identity="user:a@corp.com", ip="203.0.113.5", sourceProject=PA)
check("vpcsc: same-perimeter caller allowed", d["allowed"], d)
d = acc(identity="user:a@corp.com", sourceProject=PA, targetProject=PB)
check("vpcsc: egress to a project outside -> EGRESS violation", not d["allowed"] and d["violations"][0]["direction"] == "EGRESS", d)
d = acc(identity="serviceAccount:x@p.iam.gserviceaccount.com", sourceProject=PA, targetProject=PX)
check("vpcsc: egress rule (ANY_SERVICE_ACCOUNT -> PX) allows", d["allowed"], d)
d = acc(identity="user:a@corp.com", sourceProject=PA, targetProject=PX)
check("vpcsc: egress rule needs a service account", not d["allowed"], d)
d = acc(identity="user:vip@corp.com", ip="198.51.100.9", accessLevels=[])
check("vpcsc: nested requiredAccessLevels", f"{pol}/accessLevels/vip" in d["accessLevelsSatisfied"], d)
d = acc(identity="user:a@corp.com", ip="203.0.113.5", regionCode="DE")
check("vpcsc: custom CEL level on region", f"{pol}/accessLevels/eu" in d["accessLevelsSatisfied"], d)

per_b = f"{pol}/servicePerimeters/data"
call("POST", f"/v1/{pol}/servicePerimeters", {"name": per_b, "status": {"resources": [PB], "restrictedServices": ["storage.googleapis.com"]}})
d = acc(identity="user:a@corp.com", sourceProject=PA, targetProject=PB)
check("vpcsc: cross-perimeter call needs egress + ingress", not d["allowed"] and {v["direction"] for v in d["violations"]} == {"INGRESS", "EGRESS"}, d)
call("POST", f"/v1/{pol}/servicePerimeters", {"name": f"{pol}/servicePerimeters/bridge", "perimeterType": "PERIMETER_TYPE_BRIDGE", "status": {"resources": [PA, PB]}})
d = acc(identity="user:a@corp.com", sourceProject=PA, targetProject=PB)
check("vpcsc: bridge perimeter permits the pair", d["allowed"], d)

# dry-run vs enforced
per_c = f"{pol}/servicePerimeters/dry"
call("POST", f"/v1/{pol}/servicePerimeters", {"name": per_c, "useExplicitDryRunSpec": True, "spec": {"resources": [PX], "restrictedServices": ["storage.googleapis.com"]}})
d = acc(identity="user:a@corp.com", ip="203.0.113.5", targetProject=PX)
check("vpcsc: dry-run perimeter reports but does not block", d["allowed"] and not d["dryRunAllowed"] and d["dryRunViolations"][0]["dryRun"], d)
st, d2 = call("POST", f"/v1/{pol}/servicePerimeters:commit", {})
check("vpcsc: commit promotes the dry-run spec", st == 200, d2)
d = acc(identity="user:a@corp.com", ip="203.0.113.5", targetProject=PX)
check("vpcsc: after commit it is enforced", not d["allowed"], d)
call("PATCH", f"/v1/{per_a}", {"status": {"resources": [PA], "restrictedServices": ["storage.googleapis.com"]}}, {"updateMask": "status"})
d = acc(identity="user:a@corp.com", ip="198.51.100.20")
check("vpcsc: patch drops the access level -> now blocked", not d["allowed"], d)
check("acm: delete perimeter", call("DELETE", f"/v1/{per_b}")[0] == 200 and call("GET", f"/v1/{per_b}")[0] == 404)
check("acm: evaluate unknown policy 404", call("POST", "/v1/accessPolicies/999:evaluateAccess", {"call": {"service": "s", "targetProject": PA}})[0] == 404)

# ── IAP + gcp_iam wiring ──────────────────────────────────────────────────────────────
res = f"projects/{P}/iap_web/compute/services/app"
check("iap: toggle via existing gcp_iam resource", call("POST", f"/v1/projects/{P}/iap_web", {"enabled": True}, {"resourceId": "compute"})[0] == 200)
st, d = call("GET", f"/v1/{res}:iapSettings")
check("iap: default settings", st == 200 and d["accessSettings"]["reauthSettings"]["method"] == "LOGIN", d)
st, d = call("PATCH", f"/v1/{res}:iapSettings", {"accessSettings": {"allowedDomainsSettings": {"enable": True, "domains": ["corp.com"]}}}, {"updateMask": "accessSettings.allowedDomainsSettings"})
check("iap: patch settings with updateMask", st == 200 and d["accessSettings"]["allowedDomainsSettings"]["enable"], d)
check("iap: allowedDomains needs domains", call("PATCH", f"/v1/{res}:iapSettings", {"accessSettings": {"allowedDomainsSettings": {"enable": True}}})[0] == 400)
call("POST", f"/v1/projects/{P}/iap_web/compute/services/app:setIamPolicy", {"policy": {"bindings": [
    {"role": "roles/iap.httpsResourceAccessor", "members": ["user:alice@corp.com", "group:eng@corp.com"]},
    {"role": "roles/iap.httpsResourceAccessor", "members": ["user:bob@corp.com"],
     "condition": {"title": "office", "expression": f"'{lv_office}' in request.auth.access_levels"}}]}})


def iev(**b):
    st, d = call("POST", f"/v1/{res}:evaluate", b)
    assert st == 200, d
    return d


d = iev(identity="user:alice@corp.com")
check("iap: accessor binding allows", d["allowed"] and d["decision"] == "ALLOW", d)
check("iap: headers include a signed JWT", "x-goog-iap-jwt-assertion" in d["headers"] and d["headers"]["x-goog-authenticated-user-email"] == "accounts.google.com:alice@corp.com", d)
claims = sec.verify_jwt(sec._state(R.s3.account), d["headers"]["x-goog-iap-jwt-assertion"])
check("iap: JWT verifies and carries IAP claims", claims["iss"] == "https://cloud.google.com/iap" and claims["email"] == "alice@corp.com" and claims["exp"] > time.time(), claims)
st, jwks = call("GET", "/v1/vyomi/iap/jwks")
check("iap: jwks served", st == 200 and "keys" in jwks)
tampered = d["headers"]["x-goog-iap-jwt-assertion"][:-4] + "AAAA"
try:
    sec.verify_jwt(sec._state(R.s3.account), tampered)
    check("iap: tampered JWT rejected", False)
except ValueError:
    check("iap: tampered JWT rejected", True)
d = iev(identity="user:carol@corp.com")
check("iap: no binding denies 403", not d["allowed"] and d["httpStatus"] == 403, d)
d = iev(identity="user:dave@corp.com", groups=["eng@corp.com"])
check("iap: group member allowed", d["allowed"], d)
d = iev(identity="user:bob@corp.com", ip="203.0.113.1")
check("iap: conditional binding denied without the access level", not d["allowed"], d)
d = iev(identity="user:bob@corp.com", ip="198.51.100.5")
check("iap: conditional binding allowed from the office level", d["allowed"] and d["matchedBinding"]["condition"], d)
d = iev(identity="user:eve@gmail.com")
check("iap: allowedDomains denies other domains", not d["allowed"] and "domain" in d["reason"], d)
d = iev()
check("iap: no identity -> 401", d["httpStatus"] == 401, d)
d = iev(identity="user:carol@corp.com", **{"request": {"path": "/"}}) if False else None
st, d = call("POST", f"/v1/projects/{P}/iap_web/other/services/x:evaluate", {"identity": "user:carol@corp.com"})
check("iap: unprotected resource passes through", st == 200 and d["decision"] == "NOT_PROTECTED", d)
call("PATCH", f"/v1/projects/{P}/iap_web/compute", {"enabled": False})
check("iap: IAP turned off -> not protected", iev(identity="user:carol@corp.com")["decision"] == "NOT_PROTECTED")
check("iap: existing :checkAccess still served", call("POST", f"/v1/projects/{P}/iap_web/compute:checkAccess", {"member": "user:alice@corp.com"})[0] in (200, 404))

st, b = call("POST", f"/v1/projects/{P}/brands", {"supportEmail": "a@corp.com", "applicationTitle": "App"})
check("iap: brand created", st == 200 and b["name"].count("/") == 3, b)
check("iap: one brand per project 409", call("POST", f"/v1/projects/{P}/brands", {"supportEmail": "a@corp.com", "applicationTitle": "App"})[0] == 409)
st, c = call("POST", b["name"].replace("projects/", f"/v1/projects/", 1) if False else f"/v1/{b['name']}/identityAwareProxyClients", {"displayName": "web"})
check("iap: OAuth client with secret", st == 200 and c["secret"].startswith("GOCSPX-"), c)
st, c2 = call("POST", f"/v1/{c['name']}:resetSecret", {})
check("iap: resetSecret rotates", st == 200 and c2["secret"] != c["secret"], c2)
check("iap: list clients", len(call("GET", f"/v1/{b['name']}/identityAwareProxyClients")[1]["identityAwareProxyClients"]) == 1)
check("iap: delete client", call("DELETE", f"/v1/{c['name']}")[0] == 200 and call("GET", f"/v1/{c['name']}")[0] == 404)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
