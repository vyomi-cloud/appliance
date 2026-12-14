"""WAFv2 gaps: AWS/WAFV2 CloudWatch metrics from evaluations + web ACL enforcement on the CloudFront edge (/_cf/<dist>/...).
Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_security_gaps_aws_waf.py -q"""
import json
import time

import pytest

from core.aws_wire_router import AwsWireRouter


def _auth(svc):
    return {"authorization": f"AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261204/us-east-1/{svc}/aws4_request, SignedHeaders=host, Signature=x"}


@pytest.fixture(scope="module")
def r():
    return AwsWireRouter()


def waf(r, op, **p):
    o = r.handle("POST", "/", {}, {**_auth("wafv2"), "x-amz-target": "AWSWAF_20190729." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}")


def cwq(r, ns, name, dims):
    now = time.time()
    o = r.handle("POST", "/", {}, {**_auth("monitoring"), "x-amz-target": "GraniteServiceVersion20100801.GetMetricStatistics", "content-type": "application/x-amz-json-1.0"},
                 json.dumps({"Namespace": ns, "MetricName": name, "Dimensions": dims, "StartTime": now - 600, "EndTime": now + 600, "Period": 60, "Statistics": ["Sum"]}).encode())
    d = json.loads(o["body"] or b"{}")
    return sum(p["Sum"] for p in d.get("Datapoints", []))


def vis(n, cw=True):
    return {"SampledRequestsEnabled": True, "CloudWatchMetricsEnabled": cw, "MetricName": n}


def dims(web, rule, region="us-east-1"):
    return [{"Name": "Region", "Value": region}, {"Name": "Rule", "Value": rule}, {"Name": "WebACL", "Value": web}]


def ev(r, arn, uri="/", ip="203.0.113.9", record=True, **kw):
    s, d = waf(r, "VyomiEvaluateRequest", WebACLArn=arn, Record=record, Request={"Method": "GET", "Uri": uri, "Headers": {"user-agent": "t"}, "SourceIp": ip, **kw})
    assert s == 200, d
    return d


def test_metrics_allowed_blocked_counted_captcha(r):
    rules = [
        {"Name": "cnt", "Priority": 0, "Statement": {"ByteMatchStatement": {"SearchString": "count-me", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}},
         "Action": {"Count": {}}, "VisibilityConfig": vis("cntM")},
        {"Name": "blk", "Priority": 1, "Statement": {"ByteMatchStatement": {"SearchString": "bad", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}},
         "Action": {"Block": {}}, "VisibilityConfig": vis("blkM")},
        {"Name": "cap", "Priority": 2, "Statement": {"ByteMatchStatement": {"SearchString": "captcha", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}},
         "Action": {"Captcha": {}}, "VisibilityConfig": vis("capM")},
        {"Name": "quiet", "Priority": 3, "Statement": {"ByteMatchStatement": {"SearchString": "quiet", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}},
         "Action": {"Block": {}}, "VisibilityConfig": vis("quietM", cw=False)},
    ]
    s, d = waf(r, "CreateWebACL", Name="metric-acl", Scope="REGIONAL", DefaultAction={"Allow": {}}, Rules=rules, VisibilityConfig=vis("metricAcl"))
    assert s == 200, d
    arn = d["Summary"]["ARN"]
    for uri in ("/ok", "/ok2", "/bad", "/count-me", "/captcha", "/quiet"):
        ev(r, arn, uri)
    assert cwq(r, "AWS/WAFV2", "AllowedRequests", dims("metricAcl", "ALL")) == 3.0 - 0   # /ok /ok2 /count-me (counted, then default allow)
    assert cwq(r, "AWS/WAFV2", "AllowedRequests", dims("metricAcl", "Default_Action")) == 3.0
    assert cwq(r, "AWS/WAFV2", "BlockedRequests", dims("metricAcl", "blkM")) == 1.0
    assert cwq(r, "AWS/WAFV2", "BlockedRequests", dims("metricAcl", "ALL")) == 2.0   # bad + quiet
    assert cwq(r, "AWS/WAFV2", "CountedRequests", dims("metricAcl", "cntM")) == 1.0
    assert cwq(r, "AWS/WAFV2", "CaptchaRequests", dims("metricAcl", "capM")) == 1.0
    # CloudWatchMetricsEnabled=false on a rule: no per-rule series (the ACL-wide ALL still counts it)
    assert cwq(r, "AWS/WAFV2", "BlockedRequests", dims("metricAcl", "quietM")) == 0.0


def test_evaluate_without_record_publishes_nothing(r):
    s, d = waf(r, "CreateWebACL", Name="norec", Scope="REGIONAL", DefaultAction={"Block": {}}, Rules=[], VisibilityConfig=vis("norecM"))
    ev(r, d["Summary"]["ARN"], record=False)
    assert cwq(r, "AWS/WAFV2", "BlockedRequests", dims("norecM", "ALL")) == 0.0


def _cf_dist(r, acl_arn, bucket):
    assert r.handle("PUT", "/" + bucket, {}, _auth("s3"), b"")["status"] == 200
    assert r.handle("PUT", f"/{bucket}/index.html", {}, _auth("s3"), b"hello-edge")["status"] == 200
    cfg = f"""<DistributionConfig xmlns="http://cloudfront.amazonaws.com/doc/2020-05-31/"><CallerReference>{bucket}</CallerReference><Comment>c</Comment><Enabled>true</Enabled>
<Origins><Quantity>1</Quantity><Items><Origin><Id>o1</Id><DomainName>{bucket}.s3.amazonaws.com</DomainName><S3OriginConfig><OriginAccessIdentity></OriginAccessIdentity></S3OriginConfig></Origin></Items></Origins>
<DefaultCacheBehavior><TargetOriginId>o1</TargetOriginId><ViewerProtocolPolicy>allow-all</ViewerProtocolPolicy><ForwardedValues><QueryString>false</QueryString><Cookies><Forward>none</Forward></Cookies></ForwardedValues><MinTTL>0</MinTTL></DefaultCacheBehavior>
<DefaultRootObject>index.html</DefaultRootObject><WebACLId>{acl_arn}</WebACLId></DistributionConfig>"""
    o = r.handle("POST", "/2020-05-31/distribution", {}, {**_auth("cloudfront"), "content-type": "text/xml"}, cfg.encode())
    assert o["status"] in (200, 201), o["body"]
    import re
    return re.search(rb"<Id>([A-Z0-9]+)</Id>", o["body"]).group(1).decode()


def test_cloudfront_edge_enforces_attached_web_acl(r):
    rules = [{"Name": "no-secret", "Priority": 0, "Statement": {"ByteMatchStatement": {"SearchString": "secret", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}},
              "Action": {"Block": {}}, "VisibilityConfig": vis("noSecret")},
             {"Name": "geo-ip", "Priority": 1, "Statement": {"IPSetReferenceStatement": {"ARN": waf(r, "CreateIPSet", Name="cf-bad-ips", Scope="CLOUDFRONT", IPAddressVersion="IPV4", Addresses=["198.51.100.0/24"])[1]["Summary"]["ARN"]}},
              "Action": {"Block": {"CustomResponse": {"ResponseCode": 451}}}, "VisibilityConfig": vis("badIps")}]
    s, d = waf(r, "CreateWebACL", Name="cf-acl", Scope="CLOUDFRONT", DefaultAction={"Allow": {}}, Rules=rules, VisibilityConfig=vis("cfAcl"))
    assert s == 200, d
    did = _cf_dist(r, d["Summary"]["ARN"], "cf-waf-bucket")
    edge = lambda path, hdr=None, q=None: r.handle("GET", f"/_cf/{did}/{path}", q or {}, hdr or {}, b"")
    o = edge("index.html")
    assert o["status"] == 200 and o["body"] == b"hello-edge"
    o = edge("secret/index.html")
    assert o["status"] == 403 and b"could not be satisfied" in o["body"] and o["headers"]["x-amzn-waf-action"] == "block"
    o = edge("index.html", {"x-forwarded-for": "198.51.100.7"})
    assert o["status"] == 451
    # CloudFront-scope metrics land in Region=Global
    assert cwq(r, "AWS/WAFV2", "BlockedRequests", dims("cfAcl", "noSecret", "Global")) == 1.0
    assert cwq(r, "AWS/WAFV2", "AllowedRequests", dims("cfAcl", "ALL", "Global")) == 1.0
    # WAF runs before method handling: a blocked POST is the WAF's 403, an allowed POST is the edge's own MethodNotAllowed
    assert r.handle("POST", f"/_cf/{did}/secret", {}, {}, b"")["headers"].get("x-amzn-waf-action") == "block"
    assert b"MethodNotAllowed" in r.handle("POST", f"/_cf/{did}/index.html", {}, {}, b"")["body"]
