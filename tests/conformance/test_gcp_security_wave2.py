"""Wave 2 of the GCP security layer: live VPC-SC enforcement, Cloud Armor + IAP on the LB path, audit/SCC output, Private CA.
Run: PYTHONPATH=. python3 tests/conformance/test_gcp_security_wave2.py   (add PYTHONPATH=<dir with cryptography> to also run the RSA/P-384 + openssl checks)"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from core.aws_wire_router import AwsWireRouter  # noqa: E402
from core import gcp_privateca_core as pca  # noqa: E402
from core.gcp_run_core import project_number  # noqa: E402

AwsWireRouter.STRICT_GCP_PROJECT = False
R = AwsWireRouter()
PASS = FAIL = 0
P = "sec-w2-proj"
INSIDE = "sec-w2-caller"


def check(name, ok, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + (1 if ok else 0), FAIL + (0 if ok else 1)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{' - ' + str(detail)[:400] if detail and not ok else ''}")


def call(method, path, body=None, query=None, headers=None):
    out = R.handle(method, path, query or {}, headers or {}, json.dumps(body).encode() if body is not None else b"")
    try:
        return out["status"], json.loads(out["body"] or b"{}")
    except Exception:
        return out["status"], {"_raw": out["body"][:200] if out.get("body") else b""}


def raw(method, path, headers=None, query=None):
    return R.handle(method, path, query or {}, headers or {}, b"")


def logs(log_id, flt="", proj=P):
    f = 'logName="projects/%s/logs/%s"' % (proj, log_id.replace("/", "%2F")) + (" AND " + flt if flt else "")
    return call("POST", "/v2/entries:list", {"resourceNames": ["projects/" + proj], "filter": f})[1].get("entries", [])


NUM = project_number(P)
NUM_IN = project_number(INSIDE)

# ── VPC-SC enforcement ────────────────────────────────────────────────────────────────
st, _ = call("POST", "/storage/v1/b", {"name": "w2-bucket"}, query={"project": P})
check("setup: bucket created before any perimeter", st == 200)
check("setup: secret created before any perimeter", call("POST", f"/v1/projects/{P}/secrets", {"replication": {"automatic": {}}}, query={"secretId": "w2s"})[0] == 200)
st, op = call("POST", "/v1/accessPolicies", {"parent": "organizations/777", "title": "w2"})
pol = op["response"]["name"]
lv = f"{pol}/accessLevels/office"
call("POST", f"/v1/{pol}/accessLevels", {"name": lv, "title": "office", "basic": {"conditions": [{"ipSubnetworks": ["198.51.100.0/24"]}]}})
per = f"{pol}/servicePerimeters/w2"
st, d = call("POST", f"/v1/{pol}/servicePerimeters", {"name": per, "title": "w2", "status": {
    "resources": [f"projects/{NUM}", f"projects/{NUM_IN}"], "restrictedServices": ["storage.googleapis.com", "secretmanager.googleapis.com", "cloudkms.googleapis.com", "bigquery.googleapis.com"],
    "accessLevels": [lv]}})
check("enforce: perimeter created", st == 200, d)
r = raw("GET", "/storage/v1/b/w2-bucket", query={"project": P})
body = json.loads(r["body"])
check("enforce: GCS from outside the perimeter is 403", r["status"] == 403, r["body"][:200])
check("enforce: body is the VPC_SERVICE_CONTROLS PermissionDenied", body["error"]["status"] == "PERMISSION_DENIED" and "vpcServiceControlsUniqueIdentifier:" in body["error"]["message"]
      and body["error"]["details"][0]["violations"][0]["type"] == "VPC_SERVICE_CONTROLS" and body["error"]["errors"][0]["reason"] == "forbidden", body)
uid = body["error"]["message"].rsplit(": ", 1)[1]
check("enforce: unique id also in the x-goog-vpc-sc-unique-id header", r["headers"].get("x-goog-vpc-sc-unique-id") == uid)
check("enforce: Secret Manager denied", raw("GET", f"/v1/projects/{P}/secrets/w2s")["status"] == 403)
check("enforce: KMS denied", raw("GET", f"/v1/projects/{P}/locations/global/keyRings")["status"] == 403)
check("enforce: BigQuery denied", raw("GET", f"/bigquery/v2/projects/{P}/datasets")["status"] == 403)
check("enforce: unrestricted service (Pub/Sub) not gated", raw("GET", f"/v1/projects/{P}/topics")["status"] != 403)
r = raw("GET", "/storage/v1/b/w2-bucket", headers={"x-vyomi-source-ip": "198.51.100.9"}, query={"project": P})
check("enforce: access level (office IP) lets the call in", r["status"] == 200, r["body"][:200])
r = raw("GET", "/storage/v1/b/w2-bucket", headers={"x-vyomi-source-project": INSIDE}, query={"project": P})
check("enforce: caller project inside the perimeter allowed", r["status"] == 200, r["body"][:200])
r = raw("GET", f"/v1/projects/{P}/secrets/w2s", headers={"x-vyomi-source-ip": "198.51.100.9"})
check("enforce: Secret Manager with access level allowed", r["status"] == 200, r["body"][:200])

pl = logs("cloudaudit.googleapis.com/policy")
check("audit: violations written to cloudaudit.googleapis.com/policy", len(pl) >= 4, len(pl))
e = next((x for x in pl if x["protoPayload"]["metadata"]["vpcServiceControlsUniqueId"] == uid), None)
check("audit: entry has the unique id, reason, perimeter and status 7", e is not None and e["protoPayload"]["status"]["code"] == 7
      and e["protoPayload"]["metadata"]["violationReason"] == "NO_MATCHING_ACCESS_LEVEL" and e["protoPayload"]["metadata"]["securityPolicyInfo"]["servicePerimeterName"] == per
      and e["protoPayload"]["serviceName"] == "storage.googleapis.com" and e["severity"] == "ERROR", e)
check("audit: metadata type and ingress violation shape", e["protoPayload"]["metadata"]["@type"].endswith("VpcServiceControlAuditMetadata") and e["protoPayload"]["metadata"]["ingressViolations"][0]["servicePerimeter"] == per
      and e["protoPayload"]["metadata"]["dryRun"] is False, e)
check("audit: filterable by serviceName", len(logs("cloudaudit.googleapis.com/policy", 'protoPayload.serviceName="secretmanager.googleapis.com"')) >= 1)

# dry-run perimeter: logs, never blocks
per_dry = f"{pol}/servicePerimeters/dry"
PD = project_number("sec-w2-dry")
call("POST", f"/v1/{pol}/servicePerimeters", {"name": per_dry, "useExplicitDryRunSpec": True, "spec": {"resources": [f"projects/{PD}"], "restrictedServices": ["storage.googleapis.com"]}})
call("POST", "/storage/v1/b", {"name": "w2-dry-bucket"}, query={"project": "sec-w2-dry"}, headers={"x-vyomi-source-ip": "198.51.100.9"})
r = raw("GET", "/storage/v1/b/w2-dry-bucket", query={"project": "sec-w2-dry"})
check("dry-run: call is allowed", r["status"] == 200, r["body"][:200])
dl = [x for x in logs("cloudaudit.googleapis.com/policy", proj="sec-w2-dry") if x["protoPayload"]["metadata"]["dryRun"]]
check("dry-run: logged with dryRun=true and no denial status", len(dl) >= 1 and dl[0]["protoPayload"]["status"] == {} and dl[0]["protoPayload"]["metadata"]["securityPolicyInfo"]["servicePerimeterName"] == per_dry, dl[:1])

# SCC integration
st, f = call("GET", f"/v2/projects/{P}/sources/-/findings", query={"filter": 'category="VPC_SERVICE_CONTROLS_VIOLATION"'})
rows = [x.get("finding", x) for x in f.get("listFindingsResults", [])]
check("scc: VPC-SC violation finding in Vyomi Security Controls source", any(x["category"] == "VPC_SERVICE_CONTROLS_VIOLATION" and x["severity"] == "HIGH" and "vpcServiceControlsUniqueId" in x["sourceProperties"] for x in rows), f)
st, f2 = call("GET", f"/v2/projects/sec-w2-dry/sources/-/findings", query={"filter": 'category="VPC_SERVICE_CONTROLS_DRY_RUN_VIOLATION"'})
check("scc: dry-run violation finding is LOW", any(x.get("finding", x)["severity"] == "LOW" for x in f2.get("listFindingsResults", [])), f2)

# ── Cloud Armor + IAP on a load-balancer request path ─────────────────────────────────
base = f"/compute/v1/projects/{P}/global"
call("POST", base + "/securityPolicies", {"name": "lb-armor"})
call("POST", base + "/securityPolicies/lb-armor/addRule", {"priority": 100, "action": "deny(403)", "match": {"versionedExpr": "SRC_IPS_V1", "config": {"srcIpRanges": ["203.0.113.0/24"]}}})
call("POST", base + "/securityPolicies/lb-armor/addRule", {"priority": 200, "action": "deny(403)", "match": {"expr": {"expression": "evaluatePreconfiguredExpr('sqli-v33-stable')"}}})
call("POST", base + "/securityPolicies/lb-armor/addRule", {"priority": 300, "action": "deny(502)", "preview": True, "match": {"expr": {"expression": "request.path.contains('probe')"}}})
st, d = call("POST", base + "/backendServices", {"name": "web-bs", "protocol": "HTTP", "iap": {"enabled": True, "oauth2ClientId": "cid"}})
check("lb: backend service created", st == 200, d)
st, d = call("POST", base + "/backendServices/web-bs/setSecurityPolicy", {"securityPolicy": f"projects/{P}/global/securityPolicies/lb-armor"})
st, bsd = call("GET", base + "/backendServices/web-bs")
check("lb: Cloud Armor policy attached to the backend service", bsd.get("securityPolicy", "").endswith("securityPolicies/lb-armor"), bsd)
lb = lambda path, ip="198.18.0.5", who=None, q=None: raw("GET", f"/_gclb/{P}/web-bs{path}", headers=dict({"x-forwarded-for": ip}, **({"x-vyomi-principal": who} if who else {})), query=q)
r = lb("/", ip="203.0.113.7", who="a@corp.com")
check("lb: Armor deny(403) from blocked range, HTML 403 page", r["status"] == 403 and b"403 Forbidden" in r["body"], r)
r = lb("/search", who="a@corp.com", q={"q": "1' OR '1'='1"})
check("lb: Armor WAF sqli rule denies", r["status"] == 403, r)
r = lb("/probe", who="a@corp.com")
tr = json.loads(r["headers"]["x-vyomi-lb-trace"])
check("lb: preview rule matches but does not enforce (then IAP decides)", tr["armor"]["previewMatches"] and tr["armor"]["decision"] == "ALLOW", tr)
r = lb("/", who=None)
check("lb: IAP with no identity redirects to Google sign-in", r["status"] == 302 and "accounts.google.com" in r["headers"]["location"], r)
r = lb("/", who="a@corp.com")
check("lb: IAP denies an identity without roles/iap.httpsResourceAccessor", r["status"] == 403 and b"don't have access" in r["body"], r)
resource = f"projects/{P}/iap_web/compute/services/web-bs"
call("POST", f"/v1/{resource}:setIamPolicy", {"policy": {"bindings": [{"role": "roles/iap.httpsResourceAccessor", "members": ["user:a@corp.com"]}]}}) if False else None
iam = R.gcp_iam
from core import gcp_iam_core as gi  # noqa: E402
gi._policy_ns(iam)[resource] = {"bindings": [{"role": "roles/iap.httpsResourceAccessor", "members": ["user:a@corp.com"]}]}
r = lb("/", who="a@corp.com")
echo = json.loads(r["body"]) if r["status"] == 200 else {}
check("lb: authorised identity reaches the backend with IAP headers", r["status"] == 200 and "x-goog-iap-jwt-assertion" in echo.get("headersSeenByBackend", {})
      and echo["headersSeenByBackend"]["x-goog-authenticated-user-email"] == "accounts.google.com:a@corp.com", r)
st, d = call("POST", f"/v1/vyomi/lb/projects/{P}/backendServices/web-bs:request", {"request": {"method": "GET", "path": "/", "clientIp": "203.0.113.50", "identity": "a@corp.com"}})
check("lb: JSON test endpoint reports status + armor trace", st == 200 and d["status"] == 403 and d["trace"]["armor"]["matchedRule"]["priority"] == 100, d)
check("lb: unknown backend service 404", raw("GET", f"/_gclb/{P}/nope/")["status"] == 404)

reqs = logs("requests", 'jsonPayload.enforcedSecurityPolicy.outcome="DENY"')
check("log: LB requests log carries enforcedSecurityPolicy DENY", len(reqs) >= 2 and reqs[0]["resource"]["type"] == "http_load_balancer"
      and reqs[0]["jsonPayload"]["enforcedSecurityPolicy"]["name"] == "lb-armor" and reqs[0]["httpRequest"]["status"] == 403, reqs[:1])
prev = logs("requests", "jsonPayload.previewSecurityPolicy.priority=300")
check("log: previewSecurityPolicy recorded for the preview rule", len(prev) >= 1 and prev[0]["jsonPayload"]["previewSecurityPolicy"]["configuredAction"] == "DENY(502)", prev[:1])
ia = logs("cloudaudit.googleapis.com/data_access", 'protoPayload.serviceName="iap.googleapis.com"')
check("log: IAP AuthorizeUser decisions in data_access (granted + denied)", {x["protoPayload"]["authorizationInfo"][0]["granted"] for x in ia} == {True, False}
      and ia[0]["protoPayload"]["methodName"] == "AuthorizeUser" and ia[0]["protoPayload"]["authorizationInfo"][0]["permission"] == "iap.webServiceVersions.accessViaIAP", ia[:1])
st, f = call("GET", f"/v2/projects/{P}/sources/-/findings", query={"filter": 'category="CLOUD_ARMOR_REQUEST_DENIED"'})
check("scc: Cloud Armor denial finding", any(x.get("finding", x)["category"] == "CLOUD_ARMOR_REQUEST_DENIED" for x in f.get("listFindingsResults", [])), f)
r2 = raw("GET", f"/v2/projects/{P}/sources", query={})
check("scc: Vyomi Security Controls source is listed", b"Vyomi Security Controls" in r2["body"], r2["body"][:200])

# ── Private CA ────────────────────────────────────────────────────────────────────────
L = f"/v1/projects/{P}/locations/us-central1"
check("pca: pool create is a done LRO", (lambda s_d: s_d[0] == 200 and s_d[1]["done"])(call("POST", L + "/caPools", {"tier": "ENTERPRISE", "issuancePolicy": {"maximumLifetime": "864000s"}}, query={"caPoolId": "pool"})))
check("pca: duplicate pool 409", call("POST", L + "/caPools", {}, query={"caPoolId": "pool"})[0] == 409)
check("pca: bad pool id 400", call("POST", L + "/caPools", {}, query={"caPoolId": "bad id"})[0] == 400)
ca_body = {"config": {"subjectConfig": {"subject": {"commonName": "Vyomi Root", "organization": "Vyomi", "countryCode": "US", "country": "US"}},
                      "x509Config": {"caOptions": {"isCa": True, "maxIssuerPathLength": 1}}}, "lifetime": "315360000s"}
st, d = call("POST", L + "/caPools/pool/certificateAuthorities", ca_body, query={"certificateAuthorityId": "root"})
check("pca: root CA create (self-signed) LRO", st == 200 and d["done"] and d["response"]["state"] == "STAGED" and len(d["response"]["pemCaCertificates"]) == 1, d)
cap = L + "/caPools/pool/certificateAuthorities/root"
check("pca: staged CA cannot issue", call("POST", L + "/caPools/pool/certificates", {"pemCsr": "x"}, query={"certificateId": "c0"})[0] == 400)
check("pca: enable CA", call("POST", cap + ":enable")[0] == 200 and call("GET", cap)[1]["state"] == "ENABLED")
check("pca: enable twice is FAILED_PRECONDITION", call("POST", cap + ":enable")[0] == 400)
d = call("GET", cap)[1]
check("pca: CA description (isCA, subject, serial, fingerprint)", d["caCertificateDescriptions"][0]["x509Description"]["caOptions"]["isCa"] is True
      and d["caCertificateDescriptions"][0]["subjectDescription"]["subject"]["commonName"] == "Vyomi Root" and len(d["caCertificateDescriptions"][0]["certFingerprint"]["sha256Hash"]) == 64, d)
check("pca: list CAs / pools / fetchCaCerts", len(call("GET", L + "/caPools/pool/certificateAuthorities")[1]["certificateAuthorities"]) == 1 and len(call("GET", L + "/caPools")[1]["caPools"]) == 1
      and len(call("POST", L + "/caPools/pool:fetchCaCerts", {})[1]["caCerts"]) == 1)

tmp = tempfile.mkdtemp()
have_openssl = shutil.which("openssl") is not None
def sh(cmd):
    return subprocess.run(cmd, shell=True, cwd=tmp, capture_output=True, text=True)
if have_openssl:
    sh("openssl ecparam -name prime256v1 -genkey -noout -out leaf.key && openssl req -new -key leaf.key -subj '/CN=svc.example.com/O=Acme' -addext 'subjectAltName=DNS:svc.example.com,DNS:alt.example.com,IP:10.1.2.3' -out leaf.csr")
    csr = open(os.path.join(tmp, "leaf.csr")).read()
else:
    csr = None
if csr:
    st, c = call("POST", L + "/caPools/pool/certificates", {"pemCsr": csr, "lifetime": "86400s"}, query={"certificateId": "leaf1"})
    check("pca: certificate from a real openssl CSR", st == 200 and c["pemCertificate"].startswith("-----BEGIN CERTIFICATE-----") and len(c["pemCertificateChain"]) == 1, c)
    sd = c["certificateDescription"]["subjectDescription"]
    check("pca: subject + SANs carried over from the CSR", sd["subject"]["commonName"] == "svc.example.com" and sd["subjectAltName"]["dnsNames"] == ["svc.example.com", "alt.example.com"] and sd["subjectAltName"]["ipAddresses"] == ["10.1.2.3"], sd)
    open(os.path.join(tmp, "root.pem"), "w").write(c["pemCertificateChain"][0])
    open(os.path.join(tmp, "leaf.pem"), "w").write(c["pemCertificate"])
    v = sh("openssl verify -CAfile root.pem leaf.pem")
    check("pca: openssl verifies the issued certificate against the CA", "leaf.pem: OK" in v.stdout, v.stdout + v.stderr)
    t = sh("openssl x509 -in leaf.pem -noout -text")
    check("pca: X.509 v3 with SAN, AKI, SKI, CRL DP, AIA", all(x in t.stdout for x in ("DNS:alt.example.com", "Authority Key Identifier", "Subject Key Identifier", "CRL Distribution Points", "CA Issuers")) and "CA:TRUE" not in t.stdout, t.stdout[-400:])
    rt = sh("openssl x509 -in root.pem -noout -text")
    check("pca: root has CA:TRUE pathlen:1 and certSign/crlSign", "CA:TRUE, pathlen:1" in rt.stdout and "Certificate Sign, CRL Sign" in rt.stdout, rt.stdout[-500:])
    check("pca: duplicate certificateId 409", call("POST", L + "/caPools/pool/certificates", {"pemCsr": csr}, query={"certificateId": "leaf1"})[0] == 409)
    check("pca: lifetime over pool maximumLifetime 400", call("POST", L + "/caPools/pool/certificates", {"pemCsr": csr, "lifetime": "99999999s"}, query={"certificateId": "big"})[0] == 400)
    check("pca: tampered CSR rejected", call("POST", L + "/caPools/pool/certificates", {"pemCsr": csr.replace("A", "B", 3) if False else csr[:-60] + "AAAA" + csr[-56:]}, query={"certificateId": "bad"})[0] == 400)
    # revocation + CRL
    st, rv = call("POST", L + "/caPools/pool/certificates/leaf1:revoke", {"reason": "KEY_COMPROMISE"})
    check("pca: revoke records revocationDetails", st == 200 and rv["revocationDetails"]["revocationState"] == "KEY_COMPROMISE", rv)
    st, crl = call("GET", cap + "/certificateRevocationLists/1")
    check("pca: CRL lists the revoked serial", st == 200 and crl["revokedCertificates"][0]["hexSerialNumber"] == c["certificateDescription"]["subjectDescription"]["hexSerialNumber"] and int(crl["sequenceNumber"]) >= 2, crl)
    open(os.path.join(tmp, "crl.pem"), "w").write(crl["pemCrl"])
    cv = sh("openssl verify -crl_check -CRLfile crl.pem -CAfile root.pem leaf.pem")
    check("pca: openssl rejects the revoked certificate via the CRL", "certificate revoked" in cv.stderr, cv.stdout + cv.stderr)
    cc = sh("openssl crl -in crl.pem -noout -text")
    check("pca: CRL carries reason code and CRL number", "Key Compromise" in cc.stdout and "X509v3 CRL Number" in cc.stdout, cc.stdout[-300:])
    r = raw("GET", f"/_privateca/{P}/pool/root/crl.crl", headers={"host": "localhost"})
    check("pca: published CRL URL serves DER", r["status"] == 200 and r["body"][:1] == b"\x30")
    r = raw("GET", f"/_privateca/{P}/pool/root/ca.crt")
    check("pca: published CA certificate URL", r["status"] == 200 and b"BEGIN CERTIFICATE" in r["body"])
    # config-based issuance with a public key
    sh("openssl ecparam -name prime256v1 -genkey -noout -out k2.key && openssl ec -in k2.key -pubout -out k2.pub 2>/dev/null")
    pub = base64.b64encode(open(os.path.join(tmp, "k2.pub"), "rb").read()).decode()
    st, c2 = call("POST", L + "/caPools/pool/certificates", {"lifetime": "3600s", "config": {"publicKey": {"key": pub, "format": "PEM"},
                  "subjectConfig": {"subject": {"commonName": "client-1"}, "subjectAltName": {"emailAddresses": ["c@example.com"]}},
                  "x509Config": {"keyUsage": {"baseKeyUsage": {"digitalSignature": True}, "extendedKeyUsage": {"clientAuth": True}}}}}, query={"certificateId": "client1"})
    check("pca: config-based issuance (public key + subject)", st == 200, c2)
    open(os.path.join(tmp, "c2.pem"), "w").write(c2["pemCertificate"])
    t2 = sh("openssl x509 -in c2.pem -noout -text")
    check("pca: keyUsage + extendedKeyUsage + email SAN in the certificate", "Digital Signature" in t2.stdout and "TLS Web Client Authentication" in t2.stdout and "email:c@example.com" in t2.stdout, t2.stdout[-500:])
    check("pca: openssl verifies the config-issued certificate", "c2.pem: OK" in sh("openssl verify -CAfile root.pem c2.pem").stdout)
    # subordinate: CSR, signed by the root via the API, activated
    st, d = call("POST", L + "/caPools", {"tier": "ENTERPRISE"}, query={"caPoolId": "sub"})
    sub_body = {"type": "SUBORDINATE", "config": {"subjectConfig": {"subject": {"commonName": "Vyomi Issuing", "organization": "Vyomi"}}, "x509Config": {"caOptions": {"isCa": True, "zeroMaxIssuerPathLength": True}}}, "lifetime": "86400000s"}
    st, d = call("POST", L + "/caPools/sub/certificateAuthorities", sub_body, query={"certificateAuthorityId": "issuing"})
    check("pca: subordinate CA awaits activation", st == 200 and d["response"]["state"] == "AWAITING_USER_ACTIVATION", d)
    subp = L + "/caPools/sub/certificateAuthorities/issuing"
    check("pca: subordinate cannot be enabled before activation", call("POST", subp + ":enable")[0] == 400)
    st, fc = call("POST", subp + ":fetch", {})
    check("pca: subordinate :fetch returns a PKCS#10 CSR", st == 200 and "BEGIN CERTIFICATE REQUEST" in fc["pemCsr"], fc)
    st, sc = call("POST", L + "/caPools/pool/certificates", {"pemCsr": fc["pemCsr"], "lifetime": "800000s"}, query={"certificateId": "sub-issuing"})
    open(os.path.join(tmp, "subcert.pem"), "w").write(sc.get("pemCertificate", ""))
    check("pca: root signs the subordinate CSR (CA:TRUE pathlen:0 taken from the CSR)", st == 200 and "CA:TRUE, pathlen:0" in sh("openssl x509 -in subcert.pem -noout -text").stdout, sc)
    st, d = call("POST", subp + ":activate", {"pemCaCertificate": sc.get("pemCertificate", ""), "subordinateConfig": {"pemIssuerChain": {"pemCertificates": [sc.get("pemCertificateChain", [""])[0]]}}})
    check("pca: activate verifies and stores the chain", st == 200, d)
    check("pca: activated subordinate becomes STAGED, then enable", call("GET", subp)[1]["state"] == "STAGED" and call("POST", subp + ":enable")[0] == 200)
    st, sl = call("POST", L + "/caPools/sub/certificates", {"pemCsr": csr, "lifetime": "3600s"}, query={"certificateId": "leaf-sub"})
    check("pca: subordinate issues a leaf with a 2-certificate chain", st == 200 and len(sl["pemCertificateChain"]) == 2, sl)
    if st == 200:
        open(os.path.join(tmp, "chain.pem"), "w").write("".join(sl["pemCertificateChain"][1:]))
        open(os.path.join(tmp, "inter.pem"), "w").write(sl["pemCertificateChain"][0])
        open(os.path.join(tmp, "leaf-sub.pem"), "w").write(sl["pemCertificate"])
        vv = sh("openssl verify -CAfile root.pem -untrusted inter.pem leaf-sub.pem")
        check("pca: openssl verifies the leaf through root -> intermediate -> leaf", "leaf-sub.pem: OK" in vv.stdout, vv.stdout + vv.stderr)
else:
    print("[SKIP] openssl not installed: Private CA certificate checks skipped")

# lifecycle
check("pca: cannot delete an ENABLED CA", call("DELETE", cap)[0] == 400)
check("pca: disable then delete", call("POST", cap + ":disable")[0] == 200 and call("DELETE", cap)[0] == 200 and call("GET", cap)[1]["state"] == "DELETED")
check("pca: undelete", call("POST", cap + ":undelete")[0] == 200 and call("GET", cap)[1]["state"] == "DISABLED")
check("pca: unknown CA 404", call("GET", L + "/caPools/pool/certificateAuthorities/ghost")[0] == 404)
st, d = call("POST", L + "/caPools", {"tier": "DEVOPS"}, query={"caPoolId": "devops"})
call("POST", L + "/caPools/devops/certificateAuthorities", ca_body, query={"certificateAuthorityId": "droot"})
call("POST", L + "/caPools/devops/certificateAuthorities/droot:enable")
if csr:
    st, dc = call("POST", L + "/caPools/devops/certificates", {"pemCsr": csr}, query={"certificateId": "d1"})
    check("pca: DEVOPS tier issues", st == 200, dc)
    check("pca: DEVOPS tier cannot revoke", call("POST", L + "/caPools/devops/certificates/d1:revoke", {})[0] == 400)
    check("pca: DEVOPS tier cannot list certificates", call("GET", L + "/caPools/devops/certificates")[0] == 400)
st, d = call("POST", L + "/certificateTemplates", {"predefinedValues": {"keyUsage": {"baseKeyUsage": {"digitalSignature": True}}}}, query={"certificateTemplateId": "tls"})
check("pca: certificate template CRUD", st == 200 and call("GET", L + "/certificateTemplates/tls")[0] == 200 and call("GET", L + "/certificateTemplates")[1]["certificateTemplates"] and call("DELETE", L + "/certificateTemplates/tls")[0] == 200)
check("pca: restricted algorithm by pool allowedKeyTypes", call("POST", L + "/caPools", {"issuancePolicy": {"allowedKeyTypes": [{"rsa": {"minModulusSize": "4096"}}]}}, query={"caPoolId": "rsa-only"})[0] == 200
      and call("POST", L + "/caPools/rsa-only/certificateAuthorities", ca_body, query={"certificateAuthorityId": "r"})[0] == 400)
if pca.HAVE_CRYPTO:
    ca2 = dict(ca_body, keySpec={"algorithm": "RSA_PKCS1_2048_SHA256"})
    st, d = call("POST", L + "/caPools/pool/certificateAuthorities", ca2, query={"certificateAuthorityId": "rsaroot"})
    check("pca[crypto]: RSA 2048 root CA", st == 200 and d["response"]["keySpec"]["algorithm"] == "RSA_PKCS1_2048_SHA256", d)
    open(os.path.join(tmp, "rsaroot.pem"), "w").write(d["response"]["pemCaCertificates"][0])
    check("pca[crypto]: openssl accepts the RSA root as self-signed", "OK" in sh("openssl verify -CAfile rsaroot.pem rsaroot.pem").stdout)
    st, d = call("POST", L + "/caPools/pool/certificateAuthorities", dict(ca_body, keySpec={"algorithm": "EC_P384_SHA384"}), query={"certificateAuthorityId": "p384"})
    check("pca[crypto]: P-384 root CA", st == 200, d)
else:
    st, d = call("POST", L + "/caPools/pool/certificateAuthorities", dict(ca_body, keySpec={"algorithm": "RSA_PKCS1_2048_SHA256"}), query={"certificateAuthorityId": "rsaroot"})
    check("pca: RSA without cryptography module is a clear 400", st == 400 and "cryptography" in d["error"]["message"], d)
shutil.rmtree(tmp, ignore_errors=True)

# ── the same gate on the appliance direct-dispatch path (core/wire_ingress.py) ─────────
from core import wire_ingress as wi  # noqa: E402
out = wi.dispatch_service("gcs", "GET", "/storage/v1/b/w2-bucket", {"project": P}, {}, b"", router=R)
check("wire_ingress: gcs call from outside the perimeter is 403", out["status"] == 403 and b"VPC_SERVICE_CONTROLS" in out["body"], out)
out = wi.dispatch_service("gcs", "GET", "/storage/v1/b/w2-bucket", {"project": P}, {"x-vyomi-source-ip": "198.51.100.9"}, b"", router=R)
check("wire_ingress: access level lets it through", out["status"] == 200, out)
out = wi.dispatch_service("gcp_secrets", "GET", f"/v1/projects/{P}/secrets/w2s", {}, {}, b"", router=R)
check("wire_ingress: Secret Manager denied", out["status"] == 403, out)

# ── IAM method catalog: accesscontextmanager ─────────────────────────────────────────
cat = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "core", "iam_catalog", "gcp", "_methods.json")))
acm = {m["id"]: m for m in cat["methods"] if m["svc"] == "accesscontextmanager"}
check("catalog: accesscontextmanager:v1 methods present", len(acm) >= 30 and "accesscontextmanager:v1" in cat["apis"], len(acm))
check("catalog: servicePerimeters.create / commit map to the documented permissions", acm["accesscontextmanager.accessPolicies.servicePerimeters.create"]["perm"] == ["accesscontextmanager.servicePerimeters.create"]
      and acm["accesscontextmanager.accessPolicies.servicePerimeters.commit"]["perm"] == ["accesscontextmanager.servicePerimeters.commit"])
check("catalog: accessPolicies.* resolves to policies.* (override)", acm["accesscontextmanager.accessPolicies.patch"]["perm"] == ["accesscontextmanager.policies.update"])
check("catalog: testIamPermissions needs no permission", acm["accesscontextmanager.accessPolicies.accessLevels.testIamPermissions"]["perm"] == [])
from core import iam_catalog as _ic  # noqa: E402,F401  (import smoke)

# ── Org Policy request gate: compute + Cloud SQL hooks ───────────────────────────────
OP = "sec-w2-org"
def policy(constraint, spec):
    return call("POST", f"/v2/projects/{OP}/policies", {"spec": spec}, query={"policyId": "constraints/" + constraint})[0]
inst = {"name": "vm1", "machineType": "zones/us-central1-a/machineTypes/e2-micro", "networkInterfaces": [{"accessConfigs": [{"type": "ONE_TO_ONE_NAT", "name": "External NAT"}]}]}
ipath = f"/compute/v1/projects/{OP}/zones/us-central1-a/instances"
from core import gcp_orgpolicy_core as _orgp  # noqa: E402
def gate_ok(path, body):
    try:
        return _orgp.request_gate(R.gcp_rm, "POST", path, {}, body) is None
    except _orgp.Violation:
        return False
check("orgpolicy: external IP allowed with no policy", gate_ok(ipath, inst))
policy("compute.vmExternalIpAccess", {"rules": [{"values": {"allowedValues": [f"projects/{OP}/zones/us-central1-a/instances/other"]}}]})
st, d = call("POST", ipath, dict(inst, name="vm2"))
check("orgpolicy: compute.vmExternalIpAccess denies an instance not on the list (412)", st == 412 and "constraints/compute.vmExternalIpAccess" in json.dumps(d), d)
check("orgpolicy: ...and allows the listed instance", gate_ok(ipath, dict(inst, name="other")))
check("orgpolicy: instance without an external access config is fine", gate_ok(ipath, {"name": "internal-only", "networkInterfaces": [{}]}))
policy("sql.restrictPublicIp", {"rules": [{"enforce": True}]})
sp = f"/sql/v1beta4/projects/{OP}/instances"
st, d = call("POST", sp, {"name": "pub-db", "databaseVersion": "POSTGRES_15", "region": "us-central1", "settings": {"tier": "db-f1-micro"}})
check("orgpolicy: sql.restrictPublicIp denies the default (public) instance", st == 412 and "constraints/sql.restrictPublicIp" in json.dumps(d), d)
check("orgpolicy: ...and allows ipv4Enabled=false", gate_ok(sp, {"name": "priv-db", "settings": {"ipConfiguration": {"ipv4Enabled": False}}}))
check("orgpolicy: catalog marks the new hooks", all(__import__("core.gcp_orgpolicy_core", fromlist=["x"]).CATALOG[c]["vyomi"]["enforcedBy"] for c in ("compute.vmExternalIpAccess", "sql.restrictPublicIp", "compute.disableSerialPortAccess")))

print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
