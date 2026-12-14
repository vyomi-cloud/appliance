"""Shield: attack data exists ONLY from explicit VyomiSimulateAttack inputs, is labelled simulated in every response, and is consistent across
ListAttacks / DescribeAttack / DescribeAttackStatistics / AWS/DDoSProtection CloudWatch metrics.
Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_security_gaps_aws_shield.py -q"""
import json
import time

import pytest

from core.aws_wire_router import AwsWireRouter

CF = "arn:aws:cloudfront::123456789012:distribution/EDFDVBD6EXAMPLE"


def _auth(svc):
    return {"authorization": f"AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261204/us-east-1/{svc}/aws4_request, SignedHeaders=host, Signature=x"}


@pytest.fixture(scope="module")
def r():
    return AwsWireRouter()


def sh(r, op, **p):
    o = r.handle("POST", "/", {}, {**_auth("shield"), "x-amz-target": "AWSShield_20160616." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}")


def cw(r, name, dims_arn, stat="Sum"):
    now = time.time()
    o = r.handle("POST", "/", {}, {**_auth("monitoring"), "x-amz-target": "GraniteServiceVersion20100801.GetMetricStatistics", "content-type": "application/x-amz-json-1.0"},
                 json.dumps({"Namespace": "AWS/DDoSProtection", "MetricName": name, "Dimensions": [{"Name": "ResourceArn", "Value": dims_arn}],
                             "StartTime": now - 8000, "EndTime": now + 3600, "Period": 60, "Statistics": [stat, "Maximum", "SampleCount"]}).encode())
    return json.loads(o["body"] or b"{}").get("Datapoints", [])


def test_no_attack_data_without_explicit_simulation(r):
    assert sh(r, "CreateSubscription")[0] == 200
    assert sh(r, "CreateProtection", Name="cf", ResourceArn=CF)[0] == 200
    s, d = sh(r, "ListAttacks")
    assert s == 200 and d["AttackSummaries"] == []
    s, d = sh(r, "DescribeAttackStatistics")
    assert d["DataItems"][0]["AttackCount"] == 0 and d["DataItems"][0]["AttackVolume"]["BitsPerSecond"]["Max"] == 0
    assert cw(r, "DDoSDetected", CF) == []
    # an unknown attack id is the real AccessDeniedException (the model has no not-found code)
    assert sh(r, "DescribeAttack", AttackId="00000000-0000-0000-0000-000000000000")[1]["__type"] == "AccessDeniedException"


def test_simulated_attack_is_labelled_and_consistent_everywhere(r):
    now = time.time()
    s, d = sh(r, "VyomiSimulateAttack", ResourceArn=CF, Vector="HTTP_REQUEST_FLOOD", StartTime=now - 3600, DurationSeconds=1200, PeakRequestsPerSecond=50000)
    assert s == 200 and d["Simulated"] is True
    aid = d["AttackId"]
    s, ls = sh(r, "ListAttacks", ResourceArns=[CF])
    assert [a["AttackId"] for a in ls["AttackSummaries"]] == [aid] and ls["AttackSummaries"][0]["VyomiSimulated"] is True and ls["VyomiSimulated"] is True
    s, ds = sh(r, "DescribeAttack", AttackId=aid)
    att = ds["Attack"]
    assert att["VyomiSimulated"] is True and att["Mitigations"] == [{"MitigationName": "VyomiSimulatedMitigation"}] and "no attack feed" in att["VyomiNote"]
    assert att["EndTime"] - att["StartTime"] == 1200
    rps = next(c for c in att["AttackCounters"] if c["Name"] == "ATTACK_REQUESTS_PER_SECOND")
    assert rps["Max"] == 50000
    # statistics agree with the list and the attack record
    st = sh(r, "DescribeAttackStatistics")[1]
    assert st["VyomiSimulated"] is True and st["DataItems"][0]["AttackCount"] == 1 and st["DataItems"][0]["AttackVolume"]["RequestsPerSecond"]["Max"] == 50000
    # CloudWatch AWS/DDoSProtection: DDoSDetected for each sampled point, request-rate max/sum equal the DescribeAttack counter
    detected = cw(r, "DDoSDetected", CF)
    assert sum(p["Sum"] for p in detected) == rps["N"] == 24
    pts = cw(r, "DDoSAttackRequestsPerSecond", CF)
    assert max(p["Maximum"] for p in pts) == rps["Max"]
    assert abs(sum(p["Sum"] for p in pts) - rps["Sum"]) < 1.0
    assert cw(r, "DDoSAttackBitsPerSecond", CF) == []        # an application-layer attack has no bit-rate counter
    # filtering by time window consistent with the stored attack
    assert sh(r, "ListAttacks", StartTime={"FromInclusive": now - 600})[1]["AttackSummaries"] == []
    assert len(sh(r, "ListAttacks", StartTime={"FromInclusive": now - 7200})[1]["AttackSummaries"]) == 1


def test_ongoing_attack_publishes_only_elapsed_points_and_rejects_bad_input(r):
    arn = "arn:aws:ec2:us-east-1:123456789012:eip-allocation/eipalloc-0abc"
    assert sh(r, "CreateProtection", Name="eip", ResourceArn=arn)[0] == 200
    s, d = sh(r, "VyomiSimulateAttack", ResourceArn=arn, Vector="SYN_FLOOD", Ongoing=True, DurationSeconds=7200, StartTime=time.time() - 3600)
    assert s == 200
    pts = cw(r, "DDoSAttackBitsPerSecond", arn)
    n = sum(p["SampleCount"] for p in pts)
    assert 11 <= n <= 14          # ~half of the 24 samples have elapsed
    s, ls = sh(r, "ListAttacks", ResourceArns=[arn])
    assert "EndTime" not in ls["AttackSummaries"][0]            # ongoing
    assert sh(r, "VyomiSimulateAttack", ResourceArn="arn:aws:s3:::nope")[1]["__type"] == "ResourceNotFoundException"
    assert sh(r, "VyomiSimulateAttack", ResourceArn=arn, Vector="HTTP_REQUEST_FLOOD")[1]["__type"] == "InvalidParameterException"
