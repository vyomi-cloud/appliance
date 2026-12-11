"""AWS Security Incident Response (core/securityir_core): all 24 botocore operations through REAL boto3 over the wire router, plus the
in-process dispatch Nano uses. Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_securityir_core.py -q"""
import json
import socket
import threading
import time

import pytest

boto3 = pytest.importorskip("boto3")
pytest.importorskip("uvicorn")
from botocore.exceptions import ClientError  # noqa: E402
import botocore.session  # noqa: E402

TEAM = [{"name": "Ana Responder", "jobTitle": "IR lead", "email": "ana@example.com"}, {"name": "Bo Responder", "jobTitle": "SecOps", "email": "bo@example.com"}]


@pytest.fixture(scope="module")
def sir():
    import uvicorn
    from fastapi import FastAPI, Request
    from core import wire_ingress
    app, router = FastAPI(), wire_ingress.appliance_router()

    @app.api_route("/{p:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"])
    async def any_(p: str, request: Request):
        return await wire_ingress.serve(router, request)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    yield boto3.client("security-ir", endpoint_url="http://127.0.0.1:%d" % port, region_name="us-east-1", aws_access_key_id="AKIAVYOMI", aws_secret_access_key="x")
    srv.should_exit = True


def code(fn, **kw):
    with pytest.raises(ClientError) as e:
        fn(**kw)
    return e.value.response["Error"]["Code"]


def mk(sir, title, engagement="Investigation", resolver="Self"):
    return sir.create_case(title=title, description="d", engagementType=engagement, reportedIncidentStartDate=time.time(), resolverType=resolver, impactedAccounts=["123456789012"],
                           watchers=[{"email": "w@example.com", "name": "W"}])["caseId"]


def test_all_operations_are_routed():
    from core import securityir_core as c
    ops = botocore.session.get_session().get_service_model("security-ir").operation_names
    assert len(ops) >= 24
    routed = {(m, rx.pattern) for m, rx, _ in c._COMPILED}
    m = botocore.session.get_session().get_service_model("security-ir")
    for op in ops:
        h = m.operation_model(op).http
        if h["requestUri"].startswith("/v1/tags/"):
            continue
        uri = h["requestUri"]
        probe = __import__("re").sub(r"\{[^}]+\}", "x", uri)
        assert any(mm == h["method"] and __import__("re").match(rx, probe) for mm, rx in routed), op


def test_cases_need_an_active_membership_then_full_lifecycle(sir):
    assert code(sir.list_cases) == "SecurityIncidentResponseNotActiveException"
    assert code(sir.create_membership, membershipName="vyomi-sec", incidentResponseTeam=[{"name": "Ana", "jobTitle": "x", "email": "notanemail"}, {"name": "Bo X", "jobTitle": "y", "email": "b@e.com"}]) == "ValidationException"
    mid = sir.create_membership(membershipName="vyomi-sec", incidentResponseTeam=TEAM, optInFeatures=[{"featureName": "Triage", "isEnabled": True}], tags={"env": "lab"})["membershipId"]
    assert mid.startswith("m-")
    assert code(sir.create_membership, membershipName="again", incidentResponseTeam=TEAM) == "ConflictException"
    m = sir.get_membership(membershipId=mid)
    assert m["membershipStatus"] == "Active" and m["customerType"] == "Standalone" and m["incidentResponseTeam"][0]["name"] == "Ana Responder"
    assert sir.list_memberships()["items"][0]["membershipId"] == mid
    sir.update_membership(membershipId=mid, membershipName="vyomi-sec-2")
    assert sir.get_membership(membershipId=mid)["membershipName"] == "vyomi-sec-2"
    assert sir.batch_get_member_account_details(membershipId=mid, accountIds=["123456789012", "111122223333"])["errors"][0]["accountId"] == "111122223333"
    assert sir.get_finding_metrics(membershipId=mid, startDate=1, endDate=2)["findingsTriaged"] == 0

    cid = sir.create_case(title="Suspicious console login", description="Root login from an unknown IP", engagementType="Security Incident", reportedIncidentStartDate=time.time() - 3600,
                          resolverType="Self", impactedAccounts=["123456789012"], watchers=[{"email": "ciso@example.com", "name": "CISO"}],
                          threatActorIpAddresses=[{"ipAddress": "198.51.100.7", "userAgent": "curl"}], impactedAwsRegions=[{"region": "eu-west-1"}], impactedServices=["iam"], tags={"sev": "high"})["caseId"]
    assert len(cid) >= 10 and cid.isdigit()
    case = sir.get_case(caseId=cid)
    assert case["caseStatus"] == "Submitted" and case["resolverType"] == "Self" and {"key": "vyomi:simulated", "value": "true"} in case["caseMetadata"]
    assert case["caseArn"].endswith(":case/" + cid)
    assert sir.list_cases()["items"][0]["caseId"] == cid and sir.list_cases()["total"] == 1
    assert code(sir.get_case, caseId="0000000001") == "ResourceNotFoundException"
    sir.update_case(caseId=cid, title="Suspicious console login (root)", impactedServicesToAdd=["s3"], impactedServicesToDelete=["iam"], watchersToAdd=[{"email": "sec@example.com"}],
                    threatActorIpAddressesToAdd=[{"ipAddress": "203.0.113.9"}], caseMetadata=[{"key": "ticket", "value": "SEC-1"}], actualIncidentStartDate=time.time() - 7200)
    case = sir.get_case(caseId=cid)
    assert case["title"].endswith("(root)") and case["impactedServices"] == ["s3"] and len(case["watchers"]) == 2 and len(case["threatActorIpAddresses"]) == 2
    assert {"key": "ticket", "value": "SEC-1"} in case["caseMetadata"]
    assert code(sir.update_case, caseId=cid, threatActorIpAddressesToAdd=[{"ipAddress": "not-an-ip"}]) == "ValidationException"

    # status transitions (self-managed)
    assert sir.update_case_status(caseId=cid, caseStatus="Detection and Analysis")["caseStatus"] == "Detection and Analysis"
    assert code(sir.update_case_status, caseId=cid, caseStatus="Detection and Analysis") == "ConflictException"
    sir.update_case_status(caseId=cid, caseStatus="Containment, Eradication and Recovery")
    sir.update_case_status(caseId=cid, caseStatus="Post-incident Activities")
    assert sir.get_case(caseId=cid)["caseStatus"] == "Post-incident Activities"

    # comments
    c1 = sir.create_case_comment(caseId=cid, body="Rotated the root credentials.")["commentId"]
    sir.update_case_comment(caseId=cid, commentId=c1, body="Rotated the root credentials and enabled MFA.")
    cm = sir.list_comments(caseId=cid)["items"]
    assert cm[0]["body"].endswith("enabled MFA.") and cm[0]["creator"].endswith("user/vyomi-admin")
    assert code(sir.update_case_comment, caseId=cid, commentId="999999", body="x") == "ResourceNotFoundException"

    # attachments (metadata only)
    url = sir.get_case_attachment_upload_url(caseId=cid, fileName="cloudtrail-export.json", contentLength=2048)["attachmentPresignedUrl"]
    assert url.startswith("https://") and "metadata-only" in url
    att = sir.get_case(caseId=cid)["caseAttachments"]
    assert att[0]["fileName"] == "cloudtrail-export.json" and att[0]["attachmentStatus"] == "Verified"
    assert sir.get_case_attachment_download_url(caseId=cid, attachmentId=att[0]["attachmentId"])["attachmentPresignedUrl"].startswith("https://")
    assert code(sir.get_case_attachment_download_url, caseId=cid, attachmentId="11111111-2222-3333-4444-555555555555") == "ResourceNotFoundException"
    assert code(sir.get_case_attachment_upload_url, caseId=cid, fileName="bad/name", contentLength=5) == "ValidationException"

    # edits, investigations, feedback, tags
    acts = [e["action"] for e in sir.list_case_edits(caseId=cid)["items"]]
    assert acts[0] == "Case Created" and acts.count("Case Status Updated") == 3 and "Case Comment Added" in acts and "Case Attachment Url Uploaded" in acts
    assert sir.list_investigations(caseId=cid)["investigationActions"] == []
    assert code(sir.send_feedback, caseId=cid, resultId="inv-abcdefghij", usefulness="USEFUL") == "ResourceNotFoundException"
    arn = case["caseArn"]
    assert sir.list_tags_for_resource(resourceArn=arn)["tags"] == {"sev": "high"}
    sir.tag_resource(resourceArn=arn, tags={"team": "soc"})
    sir.untag_resource(resourceArn=arn, tagKeys=["sev"])
    assert sir.list_tags_for_resource(resourceArn=arn)["tags"] == {"team": "soc"}

    # resolver switch + close; closed cases are immutable
    assert sir.update_resolver_type(caseId=cid, resolverType="AWS")["resolverType"] == "AWS"
    assert code(sir.update_case_status, caseId=cid, caseStatus="Submitted") == "ValidationException"   # AWS-resolved: status is not customer-editable
    cl = sir.close_case(caseId=cid)
    assert cl["caseStatus"] == "Closed" and cl["closedDate"]
    assert sir.get_case(caseId=cid)["closureCode"] == "Investigation Completed"
    for fn, kw in ((sir.update_case, {"title": "x"}), (sir.create_case_comment, {"body": "x"}), (sir.close_case, {}), (sir.update_resolver_type, {"resolverType": "Self"})):
        assert code(fn, caseId=cid, **kw) == "ConflictException"

    # pagination
    ids = [mk(sir, "t%d" % i) for i in range(3)]
    page = sir.list_cases(maxResults=2)
    assert len(page["items"]) == 2 and page["nextToken"] and page["total"] == 4
    assert len(sir.list_cases(maxResults=2, nextToken=page["nextToken"])["items"]) == 2

    # Vyomi-labelled acknowledgement of an AWS-resolved case
    aws_case = mk(sir, "aws resolved", "Security Incident", "AWS")
    import urllib.request
    rq = urllib.request.Request(sir.meta.endpoint_url + "/v1/vyomi/cases/%s/acknowledge" % aws_case, data=b"{}", method="POST", headers={
        "authorization": "AWS4-HMAC-SHA256 Credential=AKIAVYOMI/20260101/us-east-1/security-ir/aws4_request, SignedHeaders=host, Signature=0", "content-type": "application/json"})
    ack = json.loads(urllib.request.urlopen(rq).read())
    assert ack["caseStatus"] == "Acknowledged" and ack["pendingAction"] == "Customer" and ack["vyomi"]["simulated"] is True
    got = sir.get_case(caseId=aws_case)
    assert got["caseStatus"] == "Acknowledged" and got["pendingAction"] == "Customer"
    assert sir.list_comments(caseId=aws_case)["items"][0]["creator"].startswith("Vyomi simulator")

    # membership cancel needs all cases closed; reactivation
    assert code(sir.cancel_membership, membershipId=mid) == "ConflictException"
    for i in [*ids, aws_case]:
        sir.close_case(caseId=i)
    assert sir.cancel_membership(membershipId=mid)["membershipId"] == mid
    assert sir.get_membership(membershipId=mid)["membershipStatus"] == "Cancelled"
    assert code(sir.list_cases) == "SecurityIncidentResponseNotActiveException"
    sir.update_membership(membershipId=mid, undoMembershipCancellation=True)
    assert sir.get_membership(membershipId=mid)["membershipStatus"] == "Active"


def test_in_process_dispatch_and_vyomi_acknowledge():
    """Nano calls securityir_core.dispatch directly on the in-browser store (no HTTP)."""
    from core import securityir_core as c
    from core.object_store import InMemoryObjectStore
    store = InMemoryObjectStore()

    def call(method, path, body=None):
        r = c.dispatch(store, method, path, {}, {"authorization": "x"}, json.dumps(body or {}).encode())
        return r["status"], json.loads(r["body"] or b"{}")
    assert call("POST", "/v1/list-cases")[1]["message"].startswith("Security Incident Response is not active")
    s, m = call("POST", "/v1/membership", {"membershipName": "nano-sec", "incidentResponseTeam": TEAM})
    assert s == 201
    s, cs = call("POST", "/v1/create-case", {"title": "t", "description": "d", "engagementType": "Security Incident", "reportedIncidentStartDate": 1.0, "resolverType": "AWS"})
    assert s == 201
    s, ack = call("POST", "/v1/vyomi/cases/%s/acknowledge" % cs["caseId"])
    assert s == 200 and ack["caseStatus"] == "Acknowledged" and ack["vyomi"]["simulated"] is True
    s, cm = call("POST", "/v1/cases/%s/list-comments" % cs["caseId"])
    assert cm["items"][0]["creator"].startswith("Vyomi simulator")
    assert call("POST", "/v1/cases/%s/update-case-comment/x" % cs["caseId"])[0] == 404   # PUT-only route
