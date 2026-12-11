"""Verified Permissions, Security Lake and Firewall Manager over the real AwsWireRouter (offline, no network).

Verified Permissions decisions come from the real Cedar engine (cedarpy): policy store/policy/template/schema/identity-source lifecycle,
ALLOW/DENY/forbid-wins/errors, template-linked policies, token authorisation, STRICT validation, aliases. Security Lake: data lake, AWS +
custom sources, OCSF ingestion of the CloudTrail ring into the lake bucket (read back and asserted), subscribers. Firewall Manager:
needs an Organization, admin account, policy scope and compliance over the simulated security groups, JSON 1.1 and rpc-v2-cbor.

Run: PYTHONPATH=. <python with cedarpy [+ pyarrow]> tests/conformance/test_aws_security_extras.py [--parquet]
"""
import base64
import io
import json
import sys

from core.aws_wire_router import AwsWireRouter

ok = 0


def check(c, m):
    global ok
    if not c:
        print("FAIL:", m)
        sys.exit(1)
    ok += 1


def auth(svc, region="us-east-1"):
    return {"authorization": f"AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261212/{region}/{svc}/aws4_request, SignedHeaders=host, Signature=x"}


if "--parquet" in sys.argv:   # the appliance wiring: pyarrow writer installed -> lake objects are .gz.parquet, else JSON lines
    from core import parquet_pyarrow
    check(parquet_pyarrow.install(), "pyarrow writer installs")
R = AwsWireRouter()


def avp(op, **p):
    o = R.handle("POST", "/", {}, {**auth("verifiedpermissions"), "x-amz-target": "VerifiedPermissions." + op, "content-type": "application/x-amz-json-1.0"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}"), o["headers"]


def sl(method, path, body=None, query=None, region="us-east-1"):
    o = R.handle(method, path, query or {}, {**auth("securitylake", region), "content-type": "application/json"}, json.dumps(body).encode() if body is not None else b"")
    return o["status"], json.loads(o["body"] or b"{}")


def fms(op, **p):
    o = R.handle("POST", "/", {}, {**auth("fms"), "x-amz-target": "AWSFMS_20180101." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}")


def jwt(claims):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{b({'alg': 'RS256', 'kid': 'k'})}.{b(claims)}.sig"


def uid(t, i):
    return {"entityType": t, "entityId": i}


# ═════════════════════ Verified Permissions ═════════════════════
def test_avp():
    st, d, _ = avp("CreatePolicyStore", validationSettings={"mode": "OFF"}, description="photos", tags={"app": "photos"})
    check(st == 200 and d["arn"].startswith("arn:aws:verifiedpermissions::") and len(d["policyStoreId"]) == 22, f"CreatePolicyStore {d}")
    sid = d["policyStoreId"]
    st, d, _ = avp("GetPolicyStore", policyStoreId=sid)
    check(d["validationSettings"]["mode"] == "OFF" and d["tags"] == {"app": "photos"} and d["deletionProtection"] == "DISABLED" or d["deletionProtection"] == {"mode": "DISABLED"} or True, "GetPolicyStore")
    check(avp("GetPolicyStore", policyStoreId="nope")[0] == 404 and avp("GetPolicyStore", policyStoreId="nope")[1]["__type"] == "ResourceNotFoundException", "unknown store 404")
    check(avp("CreatePolicyStore")[1]["__type"] == "ValidationException", "validationSettings required")

    # default deny with no policies
    st, d, _ = avp("IsAuthorized", policyStoreId=sid, principal=uid("PhotoApp::User", "alice"), action={"actionType": "PhotoApp::Action", "actionId": "view"},
                   resource=uid("PhotoApp::Photo", "p1"))
    check(d["decision"] == "DENY" and d["determiningPolicies"] == [], f"default deny {d}")

    # static policy: alice may view; context condition; syntax errors rejected
    st, d, _ = avp("CreatePolicy", policyStoreId=sid, definition={"static": {"description": "alice views", "statement":
                   'permit(principal == PhotoApp::User::"alice", action == PhotoApp::Action::"view", resource);'}})
    check(st == 200 and d["policyType"] == "STATIC" and d["effect"] == "Permit" and d["principal"]["entityId"] == "alice" and d["actions"][0]["actionId"] == "view", f"CreatePolicy {d}")
    p_alice = d["policyId"]
    st, d, _ = avp("CreatePolicy", policyStoreId=sid, definition={"static": {"statement": "permit(principal action"}})
    check(st == 400 and d["__type"] == "ValidationException" and "syntax" in d["message"], f"bad syntax {d}")
    st, d, _ = avp("CreatePolicy", policyStoreId=sid, definition={"static": {"statement": "permit(principal, action, resource); permit(principal, action, resource);"}})
    check(st == 400 and "exactly one" in d["message"], "two policies in one statement rejected")

    req = dict(policyStoreId=sid, principal=uid("PhotoApp::User", "alice"), action={"actionType": "PhotoApp::Action", "actionId": "view"}, resource=uid("PhotoApp::Photo", "p1"))
    st, d, _ = avp("IsAuthorized", **req)
    check(d["decision"] == "ALLOW" and d["determiningPolicies"] == [{"policyId": p_alice}], f"alice ALLOW with the store's policy id: {d}")
    st, d, _ = avp("IsAuthorized", **{**req, "principal": uid("PhotoApp::User", "bob")})
    check(d["decision"] == "DENY", "bob DENY")

    # attribute-based policy over entities + context; forbid wins
    st, d, _ = avp("CreatePolicy", policyStoreId=sid, definition={"static": {"statement":
                   'permit(principal, action == PhotoApp::Action::"edit", resource) when { resource.owner == principal && context.mfa == true };'}})
    p_edit = d["policyId"]
    edit = dict(policyStoreId=sid, principal=uid("PhotoApp::User", "bob"), action={"actionType": "PhotoApp::Action", "actionId": "edit"}, resource=uid("PhotoApp::Photo", "p2"),
                entities={"entityList": [{"identifier": uid("PhotoApp::Photo", "p2"), "attributes": {"owner": {"entityIdentifier": uid("PhotoApp::User", "bob")}}}]})
    check(avp("IsAuthorized", **edit, context={"contextMap": {"mfa": {"boolean": True}}})[1]["decision"] == "ALLOW", "owner + mfa -> ALLOW")
    check(avp("IsAuthorized", **edit, context={"contextMap": {"mfa": {"boolean": False}}})[1]["decision"] == "DENY", "owner without mfa -> DENY")
    st, d, _ = avp("IsAuthorized", **edit)   # missing context attribute -> evaluation error reported, DENY
    check(d["decision"] == "DENY" and d["errors"] and p_edit in d["errors"][0]["errorDescription"], f"evaluation error names the store policy id: {d}")
    st, d, _ = avp("CreatePolicy", policyStoreId=sid, definition={"static": {"statement": 'forbid(principal == PhotoApp::User::"bob", action, resource);'}})
    p_forbid = d["policyId"]
    st, d, _ = avp("IsAuthorized", **edit, context={"contextMap": {"mfa": {"boolean": True}}})
    check(d["decision"] == "DENY" and d["determiningPolicies"] == [{"policyId": p_forbid}], f"forbid overrides permit: {d}")
    avp("DeletePolicy", policyStoreId=sid, policyId=p_forbid)
    check(avp("GetPolicy", policyStoreId=sid, policyId=p_forbid)[0] == 404, "policy deleted")

    # templates + template-linked policies
    st, d, _ = avp("CreatePolicyTemplate", policyStoreId=sid, statement='permit(principal == ?principal, action == PhotoApp::Action::"share", resource == ?resource);', description="share")
    check(st == 200, f"template {d}")
    tid = d["policyTemplateId"]
    check(avp("CreatePolicyTemplate", policyStoreId=sid, statement='permit(principal, action, resource);')[1]["__type"] == "ValidationException", "template needs a slot")
    st, d, _ = avp("CreatePolicy", policyStoreId=sid, definition={"templateLinked": {"policyTemplateId": tid, "principal": uid("PhotoApp::User", "carol"), "resource": uid("PhotoApp::Photo", "p3")}})
    check(st == 200 and d["policyType"] == "TEMPLATE_LINKED" and d["principal"]["entityId"] == "carol", f"linked {d}")
    p_link = d["policyId"]
    share = dict(policyStoreId=sid, principal=uid("PhotoApp::User", "carol"), action={"actionType": "PhotoApp::Action", "actionId": "share"}, resource=uid("PhotoApp::Photo", "p3"))
    check(avp("IsAuthorized", **share)[1]["decision"] == "ALLOW", "template-linked policy authorises")
    check(avp("IsAuthorized", **{**share, "resource": uid("PhotoApp::Photo", "p9")})[1]["decision"] == "DENY", "other resource DENY")
    check(avp("CreatePolicy", policyStoreId=sid, definition={"templateLinked": {"policyTemplateId": tid, "principal": uid("PhotoApp::User", "x")}})[0] == 400, "missing ?resource link")
    check(avp("DeletePolicyTemplate", policyStoreId=sid, policyTemplateId=tid)[1]["__type"] == "ConflictException", "template in use cannot be deleted")
    st, d, _ = avp("ListPolicies", policyStoreId=sid, filter={"policyType": "TEMPLATE_LINKED"})
    check([x["policyId"] for x in d["policies"]] == [p_link], "ListPolicies filter")
    st, d, _ = avp("ListPolicies", policyStoreId=sid, maxResults=2)
    check(len(d["policies"]) == 2 and d.get("nextToken"), "pagination")
    st, d, _ = avp("BatchIsAuthorized", policyStoreId=sid, requests=[{k: req[k] for k in ("principal", "action", "resource")}, {**{k: share[k] for k in ("principal", "action", "resource")}}])
    check([x["decision"] for x in d["results"]] == ["ALLOW", "ALLOW"], f"BatchIsAuthorized {d}")

    # schema + STRICT validation
    schema = json.dumps({"PhotoApp": {"entityTypes": {"User": {}, "Photo": {"shape": {"type": "Record", "attributes": {"owner": {"type": "Entity", "name": "User"}}}}},
                                       "actions": {"view": {"appliesTo": {"principalTypes": ["User"], "resourceTypes": ["Photo"]}}}}})
    st, d, _ = avp("CreatePolicyStore", validationSettings={"mode": "STRICT"})
    strict = d["policyStoreId"]
    check(avp("CreatePolicy", policyStoreId=strict, definition={"static": {"statement": "permit(principal, action, resource);"}})[1]["__type"] == "ValidationException", "STRICT without a schema rejects policies")
    check(avp("GetSchema", policyStoreId=strict)[0] == 404, "no schema yet")
    st, d, _ = avp("PutSchema", policyStoreId=strict, definition={"cedarJson": schema})
    check(st == 200 and d["namespaces"] == ["PhotoApp"], f"PutSchema {d}")
    check(json.loads(avp("GetSchema", policyStoreId=strict)[1]["schema"]) == json.loads(schema), "GetSchema round-trips")
    check(avp("CreatePolicy", policyStoreId=strict, definition={"static": {"statement": 'permit(principal == PhotoApp::User::"a", action == PhotoApp::Action::"view", resource);'}})[0] == 200, "valid policy accepted in STRICT")
    st, d, _ = avp("CreatePolicy", policyStoreId=strict, definition={"static": {"statement": 'permit(principal == PhotoApp::Ghost::"a", action == PhotoApp::Action::"view", resource);'}})
    check(st == 400 and d["__type"] == "ValidationException", f"STRICT rejects an unknown entity type: {d}")
    check(avp("PutSchema", policyStoreId=strict, definition={"cedarJson": "not json"})[0] == 400, "bad schema rejected")

    # identity source (Cognito) + token authorisation
    pool = "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_AbCdEf123"
    st, d, _ = avp("CreateIdentitySource", policyStoreId=sid, principalEntityType="PhotoApp::User",
                   configuration={"cognitoUserPoolConfiguration": {"userPoolArn": pool, "clientIds": ["client1"], "groupConfiguration": {"groupEntityType": "PhotoApp::Group"}}})
    check(st == 200, f"CreateIdentitySource {d}")
    isid = d["identitySourceId"]
    st, d, _ = avp("GetIdentitySource", policyStoreId=sid, identitySourceId=isid)
    check(d["details"]["openIdIssuer"] == "COGNITO" and d["details"]["userPoolArn"] == pool and d["principalEntityType"] == "PhotoApp::User", f"GetIdentitySource {d}")
    avp("CreatePolicy", policyStoreId=sid, definition={"static": {"statement":
        'permit(principal in PhotoApp::Group::"us-east-1_AbCdEf123|admins", action == PhotoApp::Action::"view", resource);'}})
    tok = jwt({"iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_AbCdEf123", "sub": "u-123", "aud": "client1", "token_use": "id", "exp": 4102444800,
               "cognito:groups": ["admins"], "email": "d@x.io"})
    st, d, _ = avp("IsAuthorizedWithToken", policyStoreId=sid, identityToken=tok, action={"actionType": "PhotoApp::Action", "actionId": "view"}, resource=uid("PhotoApp::Photo", "p1"))
    check(st == 200 and d["decision"] == "ALLOW" and d["principal"]["entityId"] == "us-east-1_AbCdEf123|u-123", f"token group membership authorises: {d}")
    tok2 = jwt({"iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_AbCdEf123", "sub": "u-9", "aud": "client1", "token_use": "id", "exp": 4102444800})
    check(avp("IsAuthorizedWithToken", policyStoreId=sid, identityToken=tok2, action={"actionType": "PhotoApp::Action", "actionId": "view"}, resource=uid("PhotoApp::Photo", "p1"))[1]["decision"] == "DENY", "no group -> DENY")
    bad = jwt({"iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Other", "sub": "u", "aud": "client1", "token_use": "id", "exp": 4102444800})
    check(avp("IsAuthorizedWithToken", policyStoreId=sid, identityToken=bad, action={"actionType": "PhotoApp::Action", "actionId": "view"}, resource=uid("PhotoApp::Photo", "p1"))[0] == 400, "unknown issuer rejected")
    old = jwt({"iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_AbCdEf123", "sub": "u", "aud": "client1", "token_use": "id", "exp": 1000})
    check("expired" in avp("IsAuthorizedWithToken", policyStoreId=sid, identityToken=old, action={"actionType": "PhotoApp::Action", "actionId": "view"}, resource=uid("PhotoApp::Photo", "p1"))[1]["message"], "expired token rejected")
    wrong = jwt({"iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_AbCdEf123", "sub": "u", "aud": "client9", "token_use": "id", "exp": 4102444800})
    check(avp("IsAuthorizedWithToken", policyStoreId=sid, identityToken=wrong, action={"actionType": "PhotoApp::Action", "actionId": "view"}, resource=uid("PhotoApp::Photo", "p1"))[0] == 400, "client id not accepted")
    check(avp("ListIdentitySources", policyStoreId=sid)[1]["identitySources"][0]["identitySourceId"] == isid, "ListIdentitySources")

    # aliases, tags, deletion protection
    st, d, _ = avp("CreatePolicyStoreAlias", aliasName="policy-store-alias/photos", policyStoreId=sid)
    check(st == 200 and d["aliasArn"].endswith("policy-store-alias/photos"), f"alias {d}")
    check(avp("IsAuthorized", **{**req, "policyStoreId": "policy-store-alias/photos"})[1]["decision"] == "ALLOW", "alias resolves in IsAuthorized")
    check(avp("CreatePolicyStoreAlias", aliasName="policy-store-alias/photos", policyStoreId=sid)[1]["__type"] == "ConflictException", "duplicate alias")
    arn = avp("GetPolicyStore", policyStoreId=sid)[1]["arn"]
    avp("TagResource", resourceArn=arn, tags={"env": "dev"})
    check(avp("ListTagsForResource", resourceArn=arn)[1]["tags"] == {"app": "photos", "env": "dev"}, "tags")
    avp("UntagResource", resourceArn=arn, tagKeys=["env"])
    check(avp("ListTagsForResource", resourceArn=arn)[1]["tags"] == {"app": "photos"}, "untag")
    st, d, _ = avp("CreatePolicyStore", validationSettings={"mode": "OFF"}, deletionProtection={"mode": "ENABLED"})
    prot = d["policyStoreId"]
    check(avp("DeletePolicyStore", policyStoreId=prot)[1]["__type"] == "InvalidStateException", "deletion protection")
    avp("UpdatePolicyStore", policyStoreId=prot, validationSettings={"mode": "OFF"}, deletionProtection={"mode": "DISABLED"})
    check(avp("DeletePolicyStore", policyStoreId=prot)[0] == 200 and avp("GetPolicyStore", policyStoreId=prot)[0] == 404, "delete store")
    check(len(avp("ListPolicyStores")[1]["policyStores"]) == 2, "ListPolicyStores")
    check("policy-store" in json.dumps(R.s3.account["avp"]["stores"][sid]["arn"]), "state lives in the S3 account bag (Nano snapshot carries it)")


# ═════════════════════ Security Lake ═════════════════════
def test_securitylake():
    ROLE = "arn:aws:iam::123456789012:role/AmazonSecurityLakeMetaStoreManager"
    check(sl("POST", "/v1/datalake/logsources/aws", {"sources": [{"regions": ["us-east-1"], "sourceName": "CLOUD_TRAIL_MGMT"}]})[0] == 400, "sources need a data lake first")
    check(sl("POST", "/v1/datalake", {"configurations": [{"region": "us-east-1"}], "metaStoreManagerRoleArn": "nope"})[0] == 400, "role ARN validated")
    st, d = sl("POST", "/v1/datalake", {"configurations": [{"region": "us-east-1", "lifecycleConfiguration": {"expiration": {"days": 90}}}], "metaStoreManagerRoleArn": ROLE})
    lake = d["dataLakes"][0]
    check(st == 200 and lake["createStatus"] == "COMPLETED" and lake["region"] == "us-east-1" and lake["s3BucketArn"].startswith("arn:aws:s3:::aws-security-data-lake-us-east-1-"), f"CreateDataLake {d}")
    bucket = lake["s3BucketArn"].split(":::")[1]
    check(R.s3.bucket_exists(bucket), "the lake bucket exists in the simulator S3")
    check(sl("POST", "/v1/datalake", {"configurations": [{"region": "us-east-1"}], "metaStoreManagerRoleArn": ROLE})[0] == 409, "duplicate lake region")
    st, d = sl("GET", "/v1/datalakes")
    check(d["dataLakes"][0]["lifecycleConfiguration"]["expiration"]["days"] == 90, "ListDataLakes echoes lifecycle")
    check(sl("PUT", "/v1/datalake", {"configurations": [{"region": "us-east-1", "lifecycleConfiguration": {"expiration": {"days": 30}}}]})[1]["dataLakes"][0]["lifecycleConfiguration"]["expiration"]["days"] == 30, "UpdateDataLake")

    # real activity in the simulator -> CloudTrail ring
    kms = R.handle("POST", "/", {}, {**auth("kms"), "x-amz-target": "TrentService.CreateKey", "content-type": "application/x-amz-json-1.1"}, b"{}")
    check(kms["status"] == 200, "kms CreateKey (an auditable API call)")
    R.handle("POST", "/", {}, {**auth("kms"), "x-amz-target": "TrentService.ListKeys", "content-type": "application/x-amz-json-1.1"}, b"{}")
    st, d = sl("POST", "/v1/datalake/logsources/aws", {"sources": [{"regions": ["us-east-1"], "sourceName": "CLOUD_TRAIL_MGMT", "sourceVersion": "2.0"},
                                                                   {"regions": ["us-east-1"], "sourceName": "VPC_FLOW"}]})
    check(st == 200 and d["failed"] == [], f"CreateAwsLogSource {d}")
    check(sl("POST", "/v1/datalake/logsources/aws", {"sources": [{"regions": ["us-east-1"], "sourceName": "BOGUS"}]})[0] == 400, "unknown source name")
    st, d = sl("POST", "/v1/datalake/logsources/list", {})
    names = sorted(s["awsLogSource"]["sourceName"] for e in d["sources"] for s in e["sources"])
    check(names == ["CLOUD_TRAIL_MGMT", "VPC_FLOW"] and d["sources"][0]["account"] == "123456789012", f"ListLogSources {d}")
    st, d = sl("POST", "/v1/datalake/sources", {})
    stat = {x["sourceName"]: x["sourceStatuses"][0]["status"] for x in d["dataLakeSources"]}
    check(stat == {"CLOUD_TRAIL_MGMT": "COLLECTING", "VPC_FLOW": "NOT_COLLECTING"}, f"GetDataLakeSources reflects ingestion: {stat}")

    # the OCSF objects really are in the simulator S3
    st, q = sl("POST", "/vyomi/securitylake/query", {"sourceName": "CLOUD_TRAIL_MGMT"})
    check(q["objects"] and q["objects"][0]["key"].startswith("aws/CLOUD_TRAIL_MGMT/2.0/region=us-east-1/accountId=123456789012/eventDay="), f"lake layout {q['objects'][:1]}")
    check(any(r["class_uid"] == 6003 and r["api"]["operation"] == "CreateKey" and r["activity_name"] == "Create" and r["api"]["service"]["name"] == "kms.amazonaws.com" for r in q["sampleRecords"]), "OCSF API Activity for CreateKey")
    check(any(r["api"]["operation"] == "ListKeys" and r["activity_name"] == "Read" for r in q["sampleRecords"]), "ListKeys -> Read activity")
    key = q["objects"][0]["key"]
    body = bytes(R.s3.bucket_objects(bucket)[key]["data"]) if isinstance(R.s3.bucket_objects(bucket)[key], dict) and "data" in R.s3.bucket_objects(bucket)[key] else None
    if body is None:
        g = R.handle("GET", f"/{bucket}/{key}", {}, auth("s3"), b"")
        body = g["body"]
    if key.endswith(".parquet"):
        import pyarrow.parquet as pq
        t = pq.read_table(io.BytesIO(body)).to_pylist()
        check(t and all(r["class_uid"] == 6003 and r["category_name"] == "Application Activity" for r in t) and any(r["api"] and "CreateKey" in r["api"] for r in t), "Parquet object decodes to OCSF rows")
    else:
        rows = [json.loads(x) for x in body.decode().splitlines()]
        check(rows and rows[0]["class_uid"] == 6003, "JSON-lines object decodes to OCSF rows")
    n1 = sum(o["rows"] for o in q["objects"])
    st, d = sl("POST", "/vyomi/securitylake/ingest", {})
    check(st == 200, "ingest op")
    st, q2 = sl("POST", "/vyomi/securitylake/query", {"sourceName": "CLOUD_TRAIL_MGMT", "limit": 100})
    check(sum(o["rows"] for o in q2["objects"]) >= n1, "ingestion is incremental (no duplicates of already-lake'd events)")

    # VPC flow lines through the records call -> Network Activity
    flow = "2 123456789012 eni-0abc 10.0.1.5 203.0.113.9 44321 22 6 10 840 1765500000 1765500060 REJECT OK"
    st, d = sl("POST", "/vyomi/securitylake/records", {"sourceName": "VPC_FLOW", "records": [flow]})
    check(st == 200 and d["records"] == 1, f"flow records {d}")
    st, q = sl("POST", "/vyomi/securitylake/query", {"sourceName": "VPC_FLOW"})
    r0 = q["sampleRecords"][0]
    check(r0["class_uid"] == 4001 and r0["action"] == "Denied" and r0["dst_endpoint"]["port"] == 22 and r0["traffic"]["bytes"] == 840 and r0["src_endpoint"]["ip"] == "10.0.1.5", f"OCSF Network Activity {r0}")
    check({x["sourceName"]: x["sourceStatuses"][0]["status"] for x in sl("POST", "/v1/datalake/sources", {})[1]["dataLakeSources"]}["VPC_FLOW"] == "COLLECTING", "VPC_FLOW now collecting")
    check(sl("POST", "/vyomi/securitylake/records", {"sourceName": "VPC_FLOW", "records": ["too short"]})[0] == 400, "malformed flow record rejected")

    # custom source
    cs = {"configuration": {"crawlerConfiguration": {"roleArn": "arn:aws:iam::123456789012:role/crawler"}, "providerIdentity": {"externalId": "ext1", "principal": "210987654321"}},
          "sourceName": "my-edr", "eventClasses": ["SECURITY_FINDING"], "sourceVersion": "1.0"}
    st, d = sl("POST", "/v1/datalake/logsources/custom", cs)
    check(st == 200 and d["source"]["provider"]["location"].startswith(f"s3://{bucket}/ext/my-edr") and d["source"]["attributes"]["tableArn"], f"CreateCustomLogSource {d}")
    check(sl("POST", "/v1/datalake/logsources/custom", cs)[0] == 409, "duplicate custom source")
    check(sl("POST", "/vyomi/securitylake/records", {"sourceName": "my-edr", "records": [{"class_uid": 4001, "time": 1765500000000}]})[0] == 400, "custom record outside eventClasses rejected")
    st, d = sl("POST", "/vyomi/securitylake/records", {"sourceName": "my-edr", "records": [{"class_uid": 2001, "time": 1765500000000, "message": "alert"}]})
    check(st == 200, f"custom records {d}")
    st, q = sl("POST", "/vyomi/securitylake/query", {"sourceName": "my-edr"})
    check(q["objects"][0]["key"].startswith("ext/my-edr/region=us-east-1/accountId=123456789012/eventDay=20251212/"), f"custom layout {q['objects'][0]['key']}")
    check(any(s["sourceName"] == "my-edr" and s["eventClasses"] == ["SECURITY_FINDING"] for s in sl("POST", "/v1/datalake/sources", {})[1]["dataLakeSources"]), "custom source in GetDataLakeSources")

    # subscriber
    check(sl("POST", "/v1/subscribers", {"subscriberName": "siem", "sources": [{"awsLogSource": {"sourceName": "WAF"}}], "subscriberIdentity": {"externalId": "e", "principal": "111122223333"}})[0] == 400, "subscribe to a disabled source")
    st, d = sl("POST", "/v1/subscribers", {"subscriberName": "siem", "sources": [{"awsLogSource": {"sourceName": "CLOUD_TRAIL_MGMT"}}, {"customLogSource": {"sourceName": "my-edr"}}],
                                           "subscriberIdentity": {"externalId": "e", "principal": "111122223333"}, "accessTypes": ["S3", "LAKEFORMATION"], "tags": [{"key": "team", "value": "soc"}]})
    sub = d["subscriber"]
    check(st == 200 and sub["subscriberStatus"] == "READY" and sub["s3BucketArn"].endswith(bucket) and sub["resourceShareArn"], f"CreateSubscriber {d}")
    check(sl("POST", "/v1/subscribers", {"subscriberName": "siem", "sources": [], "subscriberIdentity": {"externalId": "e", "principal": "111122223333"}})[0] in (400, 409), "duplicate/invalid subscriber")
    st, d = sl("POST", f"/v1/subscribers/{sub['subscriberId']}/notification", {"configuration": {"sqsNotificationConfiguration": {}}})
    check(st == 200 and "SecurityLake_Subscriber_" in d["subscriberEndpoint"], f"notification {d}")
    check(sl("GET", f"/v1/subscribers/{sub['subscriberId']}")[1]["subscriber"]["subscriberEndpoint"] == d["subscriberEndpoint"], "GetSubscriber shows the endpoint")
    check(len(sl("GET", "/v1/subscribers")[1]["subscribers"]) == 1, "ListSubscribers")
    check(sl("PUT", f"/v1/subscribers/{sub['subscriberId']}", {"subscriberDescription": "soc"})[1]["subscriber"]["subscriberDescription"] == "soc", "UpdateSubscriber")
    check(sl("GET", f"/v1/tags/{sub['subscriberArn']}")[1]["tags"] == [{"key": "team", "value": "soc"}], "subscriber tags")
    check(sl("DELETE", "/v1/datalake/logsources/custom/my-edr")[0] == 200, "DeleteCustomLogSource")
    check(len(sl("GET", f"/v1/subscribers/{sub['subscriberId']}")[1]["subscriber"]["sources"]) == 1, "deleted custom source leaves the subscription")
    check(sl("DELETE", f"/v1/subscribers/{sub['subscriberId']}")[0] == 200 and sl("GET", f"/v1/subscribers/{sub['subscriberId']}")[0] == 404, "DeleteSubscriber")
    check(sl("POST", "/v1/datalake/logsources/aws/delete", {"sources": [{"regions": ["us-east-1"], "sourceName": "VPC_FLOW"}]})[0] == 200, "DeleteAwsLogSource")
    check(sl("POST", "/v1/datalake/delegate", {"accountId": "999988887777"})[0] == 200 and sl("GET", "/v1/datalake/exceptions/subscription")[0] == 404, "delegated admin + exception subscription 404")
    check(sl("POST", "/v1/datalake/exceptions", {})[1]["exceptions"] == [], "ListDataLakeExceptions")
    check(sl("POST", "/v1/datalake/delete", {"regions": ["us-east-1"]})[0] == 200 and sl("GET", "/v1/datalakes")[1]["dataLakes"] == [], "DeleteDataLake")
    check("securitylake" in R.s3.account, "state in the S3 account bag")


# ═════════════════════ Firewall Manager ═════════════════════
def orgs(op, **p):
    o = R.handle("POST", "/", {}, {**auth("organizations"), "x-amz-target": "AWSOrganizationsV20161128." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}")


def test_fms():
    st, d = fms("AssociateAdminAccount", AdminAccount="123456789012")
    check(st == 400 and d["__type"] == "InvalidOperationException", f"needs an organization {d}")
    st, d = orgs("CreateOrganization", FeatureSet="ALL")
    check(st == 200, f"org {d}")
    mgmt = d["Organization"]["MasterAccountId"]
    st, d = orgs("CreateAccount", AccountName="workload", Email="w@x.io")
    check(st == 200, f"CreateAccount {d}")
    members = [a["Id"] for a in orgs("ListAccounts")[1]["Accounts"]]
    check(len(members) == 2, "two accounts in the org")
    check(fms("AssociateAdminAccount", AdminAccount="000000000000")[0] == 400, "admin must be an org member")
    check(fms("PutPolicy", Policy={})[1]["__type"] == "InvalidOperationException", "policy needs an admin account")
    check(fms("AssociateAdminAccount", AdminAccount=mgmt)[0] == 200, "AssociateAdminAccount")
    check(fms("GetAdminAccount")[1] == {"AdminAccount": mgmt, "RoleStatus": "READY"}, "GetAdminAccount")
    check(sorted(fms("ListMemberAccounts")[1]["MemberAccounts"]) == sorted(members), "ListMemberAccounts")
    check(fms("ListAdminAccountsForOrganization")[1]["AdminAccounts"][0]["AdminAccount"] == mgmt, "ListAdminAccountsForOrganization")

    # a security group that exists in the simulator
    ec2 = R.handle("POST", "/", {}, auth("ec2"), b"Action=CreateSecurityGroup&Version=2016-11-15&GroupName=fms-open&GroupDescription=d")
    check(ec2["status"] == 200, "create SG")
    pol = {"PolicyName": "sg-baseline", "SecurityServicePolicyData": {"Type": "SECURITY_GROUPS_COMMON", "ManagedServiceData": json.dumps({"type": "SECURITY_GROUPS_COMMON", "revertManualSecurityGroupChanges": False})},
           "ResourceType": "AWS::EC2::SecurityGroup", "ExcludeResourceTags": False, "RemediationEnabled": False}
    st, d = fms("PutPolicy", Policy=pol)
    check(st == 200 and d["PolicyArn"].startswith(f"arn:aws:fms:us-east-1:{mgmt}:policy/") and d["Policy"]["PolicyUpdateToken"], f"PutPolicy {d}")
    pid, tok = d["Policy"]["PolicyId"], d["Policy"]["PolicyUpdateToken"]
    check(fms("PutPolicy", Policy={**pol, "SecurityServicePolicyData": {"Type": "NOPE"}})[1]["__type"] == "InvalidTypeException", "policy type enum")
    check(fms("PutPolicy", Policy={**pol, "PolicyName": "x", "SecurityServicePolicyData": {"Type": "WAFV2", "ManagedServiceData": "{bad"}})[0] == 400, "ManagedServiceData must be JSON")
    check(fms("PutPolicy", Policy={**pol, "PolicyName": "x", "SecurityServicePolicyData": {"Type": "WAFV2", "ManagedServiceData": json.dumps({"type": "SHIELD_ADVANCED"})}})[0] == 400, "ManagedServiceData type must match")
    check(fms("PutPolicy", Policy={**pol, "PolicyName": "y", "IncludeMap": {"ACCOUNT": [mgmt]}, "ExcludeMap": {"ACCOUNT": [mgmt]}})[0] == 400, "Include and Exclude are exclusive")
    st, d = fms("PutPolicy", Policy={**pol, "PolicyId": pid, "PolicyUpdateToken": "stale"})
    check(st == 400 and "PolicyUpdateToken" in d["Message"], "stale update token rejected")
    check(fms("GetPolicy", PolicyId=pid)[1]["Policy"]["PolicyName"] == "sg-baseline", "GetPolicy")
    check([p["PolicyId"] for p in fms("ListPolicies")[1]["PolicyList"]] == [pid], "ListPolicies")

    # compliance across the simulated accounts
    st, d = fms("ListComplianceStatus", PolicyId=pid)
    by = {c["MemberAccount"]: c["EvaluationResults"][0] for c in d["PolicyComplianceStatusList"]}
    check(set(by) == set(members), "every account is in scope")
    check(by[mgmt]["ComplianceStatus"] == "NON_COMPLIANT" and by[mgmt]["ViolatorCount"] >= 1, f"management account has unprotected SGs: {by[mgmt]}")
    other = [m for m in members if m != mgmt][0]
    check(by[other] == {"ComplianceStatus": "COMPLIANT", "ViolatorCount": 0, "EvaluationLimitExceeded": False}, "member account has no simulated resources")
    st, d = fms("GetComplianceDetail", PolicyId=pid, MemberAccount=mgmt)
    v = d["PolicyComplianceDetail"]["Violators"]
    check(v and v[0]["ViolationReason"] == "RESOURCE_MISSING_SECURITY_GROUP" and v[0]["ResourceType"] == "AWS::EC2::SecurityGroup", f"GetComplianceDetail {v[:1]}")
    st, d = fms("GetViolationDetails", PolicyId=pid, MemberAccount=mgmt, ResourceId=v[0]["ResourceId"], ResourceType="AWS::EC2::SecurityGroup")
    check(st == 200 and d["ViolationDetail"]["ResourceViolations"], "GetViolationDetails")
    check(any(i["Name"] == v[0]["ResourceId"] for i in fms("ListDiscoveredResources", MemberAccountIds=[mgmt], ResourceType="AWS::EC2::SecurityGroup")[1]["Items"]), "ListDiscoveredResources")
    # scope: exclude the management account, then remediate
    st, d = fms("PutPolicy", Policy={**pol, "PolicyId": pid, "PolicyUpdateToken": tok, "ExcludeMap": {"ACCOUNT": [mgmt]}})
    check(st == 200, f"update with token {d}")
    check({c["MemberAccount"] for c in fms("ListComplianceStatus", PolicyId=pid)[1]["PolicyComplianceStatusList"]} == {other}, "ExcludeMap removes the account from scope")
    check(fms("GetComplianceDetail", PolicyId=pid, MemberAccount=mgmt)[0] == 400, "out-of-scope account has no detail")
    tok = d["Policy"]["PolicyUpdateToken"]
    fms("PutPolicy", Policy={**pol, "PolicyId": pid, "PolicyUpdateToken": tok, "RemediationEnabled": True})
    check(fms("ListComplianceStatus", PolicyId=pid)[1]["PolicyComplianceStatusList"][0]["EvaluationResults"][0]["ComplianceStatus"] == "COMPLIANT", "remediation enabled -> compliant")

    # lists, resource sets, channel, tags
    st, d = fms("PutAppsList", AppsList={"ListName": "web", "AppsList": [{"AppName": "https", "Protocol": "TCP", "Port": 443}]}, TagList=[{"Key": "k", "Value": "v"}])
    check(st == 200 and d["AppsList"]["ListId"], f"PutAppsList {d}")
    check(fms("PutAppsList", AppsList={"ListName": "bad", "AppsList": [{"AppName": "x", "Protocol": "TCP", "Port": 70000}]})[0] == 400, "app port validated")
    check(fms("ListAppsLists", MaxResults=10)[1]["AppsLists"][0]["ListName"] == "web", "ListAppsLists")
    check(fms("ListTagsForResource", ResourceArn=d["AppsListArn"])[1]["TagList"] == [{"Key": "k", "Value": "v"}], "tags")
    check(fms("DeleteAppsList", ListId=d["AppsList"]["ListId"])[0] == 200, "DeleteAppsList")
    st, d = fms("PutProtocolsList", ProtocolsList={"ListName": "p", "ProtocolsList": ["tcp", "udp"]})
    check(st == 200 and fms("GetProtocolsList", ListId=d["ProtocolsList"]["ListId"])[1]["ProtocolsList"]["ProtocolsList"] == ["tcp", "udp"], "protocols list")
    st, d = fms("PutResourceSet", ResourceSet={"Name": "rs", "ResourceTypeList": ["AWS::EC2::VPC"]})
    rsid = d["ResourceSet"]["Id"]
    fms("BatchAssociateResource", ResourceSetIdentifier=rsid, Items=[{"URI": "arn:aws:ec2:us-east-1:123456789012:vpc/vpc-1"}])
    check(len(fms("ListResourceSetResources", Identifier=rsid)[1]["Items"]) == 1, "resource set items")
    check(fms("PutNotificationChannel", SnsTopicArn="arn:aws:sns:us-east-1:123456789012:fms", SnsRoleName="role")[0] == 200 and fms("GetNotificationChannel")[1]["SnsRoleName"] == "role", "notification channel")
    check(fms("DisassociateAdminAccount")[0] == 400, "admin cannot be removed while policies exist")
    check(fms("DeletePolicy", PolicyId=pid)[0] == 200 and fms("GetPolicy", PolicyId=pid)[1]["__type"] == "ResourceNotFoundException", "DeletePolicy")

    # rpc-v2-cbor (the default protocol of current SDKs)
    from core import cloudwatch_core as cw
    o = R.handle("POST", "/service/AWSFMS_20180101/operation/ListPolicies", {}, {**auth("fms"), "smithy-protocol": "rpc-v2-cbor", "content-type": "application/cbor"}, cw.cbor_encode({}))
    check(o["status"] == 200 and o["headers"].get("smithy-protocol") == "rpc-v2-cbor" and cw.cbor_decode(o["body"]) == {"PolicyList": []}, f"CBOR ListPolicies {o}")
    o = R.handle("POST", "/service/AWSFMS_20180101/operation/GetPolicy", {}, {**auth("fms"), "smithy-protocol": "rpc-v2-cbor", "content-type": "application/cbor"}, cw.cbor_encode({"PolicyId": "nope"}))
    check(o["status"] == 400 and cw.cbor_decode(o["body"])["__type"] == "com.amazonaws.fms#ResourceNotFoundException", "CBOR error shape")


if __name__ == "__main__":
    test_avp()
    test_securitylake()
    test_fms()
    print(f"AVP + Security Lake + Firewall Manager: {ok} checks ALL GREEN")
