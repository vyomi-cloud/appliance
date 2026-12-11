"""AWS WAFv2 (core/waf_core): every botocore operation, rule/statement semantics, VyomiEvaluateRequest, association, logging, enforcement.

Real boto3 over the wire router (the offline appliance path). The same module is vendored to Nano (wasm/core/waf_core.py), so one engine
serves both substrates; the in-process tests at the bottom call it exactly the way Nano's router does (no moto, no sockets).
Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_waf_core.py -q   (needs boto3, fastapi, uvicorn)
"""
import json
import os
import socket
import threading
import time
import urllib.request

import pytest

boto3 = pytest.importorskip("boto3")
pytest.importorskip("uvicorn")
from botocore.exceptions import ClientError  # noqa: E402
import botocore.session  # noqa: E402

VIS = lambda n: {"SampledRequestsEnabled": True, "CloudWatchMetricsEnabled": True, "MetricName": n}  # noqa: E731
REG = "us-east-1"
ALB = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/web/50dc6c495c0c9188"
STAGE = "arn:aws:apigateway:us-east-1::/restapis/abc123/stages/prod"


@pytest.fixture(scope="module")
def url():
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
    yield "http://127.0.0.1:%d" % port
    srv.should_exit = True


@pytest.fixture(scope="module")
def waf(url):
    return boto3.client("wafv2", endpoint_url=url, region_name=REG, aws_access_key_id="AKIAVYOMI", aws_secret_access_key="x")


def vy(url, op, body):
    rq = urllib.request.Request(url + "/", data=json.dumps(body).encode(), method="POST", headers={
        "x-amz-target": "AWSWAF_20190729." + op, "content-type": "application/x-amz-json-1.1",
        "authorization": "AWS4-HMAC-SHA256 Credential=AKIAVYOMI/20260101/us-east-1/wafv2/aws4_request, SignedHeaders=host, Signature=0"})
    try:
        return json.loads(urllib.request.urlopen(rq).read())
    except urllib.error.HTTPError as e:
        return {"error": json.loads(e.read())}


def code(fn, **kw):
    with pytest.raises(ClientError) as e:
        fn(**kw)
    return e.value.response["Error"]["Code"]


def rule(name, prio, stmt, action=None, **kw):
    r = {"Name": name, "Priority": prio, "Statement": stmt, "VisibilityConfig": VIS(name)}
    r.update(kw)
    if "OverrideAction" not in r:
        r["Action"] = action or {"Block": {}}
    return r


def mk_acl(waf, name, rules, default="Allow", **kw):
    s = waf.create_web_acl(Name=name, Scope="REGIONAL", DefaultAction={default: {}}, Rules=rules, VisibilityConfig=VIS(name), **kw)["Summary"]
    return s


def ev(url, acl_arn, method="GET", uri="/", query="", headers=None, body="", ip="203.0.113.50", country="", record=False):
    r = vy(url, "VyomiEvaluateRequest", {"WebACLArn": acl_arn, "Record": record, "Request": {
        "Method": method, "Uri": uri, "QueryString": query, "Headers": headers if headers is not None else {"user-agent": "curl/8"}, "Body": body, "SourceIp": ip, "Country": country}})
    return r


def test_every_botocore_operation_is_implemented(url):
    ops = botocore.session.get_session().get_service_model("wafv2").operation_names
    missing = []
    for op in ops:
        r = vy(url, op, {})
        if r.get("error", {}).get("__type") == "NotImplementedException":
            missing.append(op)
    assert not missing, missing


def test_errors_are_modeled(url):
    m = botocore.session.get_session().get_service_model("wafv2")
    bad = []
    for op in m.operation_names:
        r = vy(url, op, {"Scope": "NOPE"})
        t = r.get("error", {}).get("__type")
        if t and t not in {e.name for e in m.operation_model(op).error_shapes} | {"SerializationException", "ValidationException"}:
            bad.append((op, t))
    assert not bad, bad


def test_ip_set_regex_set_rule_group_lifecycle(waf):
    ipv = waf.create_ip_set(Name="blocked", Scope="REGIONAL", IPAddressVersion="IPV4", Addresses=["198.51.100.0/24"])["Summary"]
    assert code(waf.create_ip_set, Name="blocked", Scope="REGIONAL", IPAddressVersion="IPV4", Addresses=[]) == "WAFDuplicateItemException"
    assert code(waf.create_ip_set, Name="bad", Scope="REGIONAL", IPAddressVersion="IPV4", Addresses=["10.0.0.1"]) == "WAFInvalidParameterException"
    g = waf.get_ip_set(Name="blocked", Scope="REGIONAL", Id=ipv["Id"])
    assert g["IPSet"]["Addresses"] == ["198.51.100.0/24"]
    assert code(waf.update_ip_set, Name="blocked", Scope="REGIONAL", Id=ipv["Id"], Addresses=[], LockToken="stale") == "WAFOptimisticLockException"
    waf.update_ip_set(Name="blocked", Scope="REGIONAL", Id=ipv["Id"], Addresses=["198.51.100.0/24", "192.0.2.7/32"], LockToken=g["LockToken"])
    rx = waf.create_regex_pattern_set(Name="bots", Scope="REGIONAL", RegularExpressionList=[{"RegexString": "(?i)evilbot"}])["Summary"]
    assert code(waf.create_regex_pattern_set, Name="bad", Scope="REGIONAL", RegularExpressionList=[{"RegexString": "("}]) == "WAFInvalidParameterException"
    assert waf.list_regex_pattern_sets(Scope="REGIONAL")["RegexPatternSets"][0]["Name"] == "bots"
    grp = waf.create_rule_group(Name="mine", Scope="REGIONAL", Capacity=50, VisibilityConfig=VIS("mine"), Rules=[
        rule("ip", 0, {"IPSetReferenceStatement": {"ARN": ipv["ARN"]}}, RuleLabels=[{"Name": "ban"}])])["Summary"]
    assert code(waf.create_rule_group, Name="toosmall", Scope="REGIONAL", Capacity=1, VisibilityConfig=VIS("t"), Rules=[
        rule("x", 0, {"ByteMatchStatement": {"SearchString": b"a", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}})]) == "WAFLimitsExceededException"
    got = waf.get_rule_group(Name="mine", Scope="REGIONAL", Id=grp["Id"])
    assert got["RuleGroup"]["AvailableLabels"][0]["Name"].endswith(":rulegroup:mine:ban")
    assert waf.get_rule_group(ARN=grp["ARN"])["RuleGroup"]["Name"] == "mine"
    assert code(waf.delete_ip_set, Name="blocked", Scope="REGIONAL", Id=ipv["Id"], LockToken=g["LockToken"]) in ("WAFOptimisticLockException", "WAFAssociatedItemException")
    pol = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::111122223333:root"}, "Action": ["wafv2:CreateWebACL"], "Resource": grp["ARN"]}]})
    waf.put_permission_policy(ResourceArn=grp["ARN"], Policy=pol)
    assert json.loads(waf.get_permission_policy(ResourceArn=grp["ARN"])["Policy"])["Statement"][0]["Effect"] == "Allow"
    waf.delete_permission_policy(ResourceArn=grp["ARN"])
    assert "Policy" not in waf.get_permission_policy(ResourceArn=grp["ARN"]) or not waf.get_permission_policy(ResourceArn=grp["ARN"]).get("Policy")
    assert code(waf.put_permission_policy, ResourceArn=grp["ARN"], Policy="not json") == "WAFInvalidPermissionPolicyException"
    waf.tag_resource(ResourceARN=grp["ARN"], Tags=[{"Key": "team", "Value": "sec"}])
    assert waf.list_tags_for_resource(ResourceARN=grp["ARN"])["TagInfoForResource"]["TagList"] == [{"Key": "team", "Value": "sec"}]
    waf.untag_resource(ResourceARN=grp["ARN"], TagKeys=["team"])
    del_g = waf.get_rule_group(Name="mine", Scope="REGIONAL", Id=grp["Id"])
    waf.delete_rule_group(Name="mine", Scope="REGIONAL", Id=grp["Id"], LockToken=del_g["LockToken"])
    waf.delete_regex_pattern_set(Name="bots", Scope="REGIONAL", Id=rx["Id"], LockToken=waf.get_regex_pattern_set(Name="bots", Scope="REGIONAL", Id=rx["Id"])["LockToken"])


def test_check_capacity_and_limits(waf):
    cap = waf.check_capacity(Scope="REGIONAL", Rules=[
        rule("a", 0, {"ByteMatchStatement": {"SearchString": b"x", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "LOWERCASE"}], "PositionalConstraint": "CONTAINS"}}),
        rule("b", 1, {"RateBasedStatement": {"Limit": 100, "AggregateKeyType": "IP"}}),
        rule("c", 2, {"ManagedRuleGroupStatement": {"VendorName": "AWS", "Name": "AWSManagedRulesCommonRuleSet"}}, OverrideAction={"None": {}})])["Capacity"]
    assert cap == 20 + 2 + 700
    assert code(waf.check_capacity, Scope="REGIONAL", Rules=[rule("c", 2, {"ManagedRuleGroupStatement": {"VendorName": "AWS", "Name": "Nope"}}, OverrideAction={"None": {}})]) == "WAFNonexistentItemException"
    assert code(waf.check_capacity, Scope="REGIONAL", Rules=[rule("r", 0, {"RateBasedStatement": {"Limit": 50, "EvaluationWindowSec": 61, "AggregateKeyType": "IP"}})]) == "WAFInvalidParameterException"


def test_managed_catalogue(waf):
    names = {g["Name"] for g in waf.list_available_managed_rule_groups(Scope="REGIONAL")["ManagedRuleGroups"]}
    assert {"AWSManagedRulesCommonRuleSet", "AWSManagedRulesSQLiRuleSet", "AWSManagedRulesKnownBadInputsRuleSet", "AWSManagedRulesAmazonIpReputationList"} <= names
    d = waf.describe_managed_rule_group(VendorName="AWS", Name="AWSManagedRulesSQLiRuleSet", Scope="REGIONAL")
    assert d["Capacity"] == 200 and d["LabelNamespace"] == "awswaf:managed:aws:sql-database:"
    assert waf.list_available_managed_rule_group_versions(VendorName="AWS", Name="AWSManagedRulesSQLiRuleSet", Scope="REGIONAL")["Versions"]
    assert waf.describe_all_managed_products(Scope="REGIONAL")["ManagedProducts"]
    assert waf.list_managed_rule_sets(Scope="REGIONAL")["ManagedRuleSets"] == []
    assert code(waf.get_managed_rule_set, Name="x", Scope="REGIONAL", Id="i") == "WAFNonexistentItemException"


def test_evaluate_managed_labels_ipset_geo_and_or_not_count(url, waf):
    ips = waf.create_ip_set(Name="deny", Scope="REGIONAL", IPAddressVersion="IPV4", Addresses=["203.0.113.0/28"])["Summary"]
    acl = mk_acl(waf, "evalacl", [
        rule("allow-health", 0, {"ByteMatchStatement": {"SearchString": b"/healthz", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "EXACTLY"}}, {"Allow": {}}),
        rule("deny-ips", 1, {"IPSetReferenceStatement": {"ARN": ips["ARN"]}}, {"Block": {"CustomResponse": {"ResponseCode": 451, "CustomResponseBodyKey": "denied"}}}),
        rule("geo-count", 2, {"GeoMatchStatement": {"CountryCodes": ["RU", "KP"]}}, {"Count": {}}, RuleLabels=[{"Name": "geo:risky"}]),
        rule("risky-admin", 3, {"AndStatement": {"Statements": [
            {"LabelMatchStatement": {"Scope": "LABEL", "Key": "awswaf:123456789012:webacl:evalacl:geo:risky"}},
            {"ByteMatchStatement": {"SearchString": b"/admin", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "LOWERCASE"}], "PositionalConstraint": "STARTS_WITH"}}]}}),
        rule("not-us-post", 4, {"AndStatement": {"Statements": [{"NotStatement": {"Statement": {"GeoMatchStatement": {"CountryCodes": ["US"]}}}},
                                                                 {"ByteMatchStatement": {"SearchString": b"POST", "FieldToMatch": {"Method": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "EXACTLY"}}]}}, {"Challenge": {}}),
        rule("sqli", 5, {"ManagedRuleGroupStatement": {"VendorName": "AWS", "Name": "AWSManagedRulesSQLiRuleSet"}}, OverrideAction={"None": {}}),
        rule("common", 6, {"ManagedRuleGroupStatement": {"VendorName": "AWS", "Name": "AWSManagedRulesCommonRuleSet", "RuleActionOverrides": [{"Name": "NoUserAgent_HEADER", "ActionToUse": {"Count": {}}}]}}, OverrideAction={"None": {}}),
        rule("rep", 7, {"ManagedRuleGroupStatement": {"VendorName": "AWS", "Name": "AWSManagedRulesAmazonIpReputationList"}}, OverrideAction={"None": {}}),
    ], CustomResponseBodies={"denied": {"ContentType": "TEXT_PLAIN", "Content": "denied by policy"}})
    a = acl["ARN"]
    r = ev(url, a, uri="/healthz", ip="203.0.113.5")
    assert r["Action"] == "ALLOW" and r["TerminatingRule"]["Name"] == "allow-health"
    r = ev(url, a, uri="/", ip="203.0.113.5")
    assert r["Action"] == "BLOCK" and r["ResponseCode"] == 451 and r["ResponseBody"] == "denied by policy" and r["TerminatingRule"]["Name"] == "deny-ips"
    r = ev(url, a, uri="/admin/x", ip="198.18.0.1", country="RU", query="a=1")
    assert r["Action"] == "BLOCK" and r["TerminatingRule"]["Name"] == "risky-admin"
    assert "awswaf:123456789012:webacl:evalacl:geo:risky" in r["Labels"] and r["NonTerminatingMatchingRules"][0]["RuleId"] == "geo-count"
    r = ev(url, a, method="POST", uri="/x", ip="198.18.0.1", country="DE")
    assert r["Action"] == "CHALLENGE" and r["ResponseCode"] == 202
    r = ev(url, a, method="POST", uri="/x", ip="198.18.0.1", country="DE", headers={"user-agent": "c", "cookie": "aws-waf-token=vyomi-solved"})
    assert r["Action"] == "ALLOW" and r["DefaultActionUsed"] is True
    r = ev(url, a, uri="/p", query="id=1' OR '1'='1", ip="198.18.0.1", country="US")
    assert r["Action"] == "BLOCK" and r["TerminatingRule"]["RuleGroup"] == "AWSManagedRulesSQLiRuleSet"
    assert "awswaf:managed:aws:sql-database:SQLi_QUERYARGUMENTS" in r["Labels"] and r["VyomiApproximation"] is True
    r = ev(url, a, uri="/p", headers={}, ip="198.18.0.1", country="US")   # no user-agent: the override counts instead of blocking
    assert r["Action"] == "ALLOW" and any(n["RuleId"] == "NoUserAgent_HEADER" for n in r["NonTerminatingMatchingRules"])
    assert "awswaf:managed:aws:core-rule-set:NoUserAgent_HEADER" in r["Labels"]
    r = ev(url, a, uri="/p", ip="198.51.100.9", country="US")
    assert r["Action"] == "BLOCK" and "awswaf:managed:aws:amazon-ip-list:AWSManagedIPReputationList" in r["Labels"]
    r = ev(url, a, uri="/p", query="q=<script>alert(1)</script>", ip="198.18.0.1", country="US")
    assert r["TerminatingRule"]["Name"] == "CrossSiteScripting_QUERYARGUMENTS"
    r = ev(url, a, uri="/p", query="x=${jndi:ldap://e/a}", ip="198.18.0.1", country="US")
    assert r["Action"] == "ALLOW"   # the KnownBadInputs group is not in this ACL


def test_group_reference_and_override_count(url, waf):
    g = waf.create_rule_group(Name="grp2", Scope="REGIONAL", Capacity=30, VisibilityConfig=VIS("grp2"), Rules=[
        rule("bad-ua", 0, {"ByteMatchStatement": {"SearchString": b"evilbot", "FieldToMatch": {"SingleHeader": {"Name": "User-Agent"}}, "TextTransformations": [{"Priority": 0, "Type": "LOWERCASE"}], "PositionalConstraint": "CONTAINS"}}, {"Block": {}})])["Summary"]
    a1 = mk_acl(waf, "enf", [rule("g", 0, {"RuleGroupReferenceStatement": {"ARN": g["ARN"]}}, OverrideAction={"None": {}})])
    a2 = mk_acl(waf, "cnt", [rule("g", 0, {"RuleGroupReferenceStatement": {"ARN": g["ARN"]}}, OverrideAction={"Count": {}})])
    a3 = mk_acl(waf, "ovr", [rule("g", 0, {"RuleGroupReferenceStatement": {"ARN": g["ARN"], "RuleActionOverrides": [{"Name": "bad-ua", "ActionToUse": {"Allow": {}}}]}}, OverrideAction={"None": {}})])
    h = {"user-agent": "EvilBot/1.0"}
    r = ev(url, a1["ARN"], headers=h)
    assert r["Action"] == "BLOCK" and r["TerminatingRule"] == {"Name": "bad-ua", "RuleGroup": "grp2", "Type": "RULE_GROUP", "Action": "BLOCK"}
    r = ev(url, a2["ARN"], headers=h)
    assert r["Action"] == "ALLOW" and r["RuleEvaluations"][0]["OverriddenAction"] == "BLOCK"
    r = ev(url, a3["ARN"], headers=h)
    assert r["Action"] == "ALLOW" and r["TerminatingRule"]["Name"] == "bad-ua"
    assert code(waf.delete_rule_group, Name="grp2", Scope="REGIONAL", Id=g["Id"], LockToken=waf.get_rule_group(ARN=g["ARN"])["LockToken"]) == "WAFAssociatedItemException"


def test_rate_based_custom_keys_and_managed_keys(url, waf):
    a = mk_acl(waf, "rate", [rule("r", 0, {"RateBasedStatement": {"Limit": 10, "EvaluationWindowSec": 60, "AggregateKeyType": "CUSTOM_KEYS", "CustomKeys": [{"Header": {"Name": "x-api-key", "TextTransformations": [{"Priority": 0, "Type": "NONE"}]}}],
                                                                     "ScopeDownStatement": {"ByteMatchStatement": {"SearchString": b"/api", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "STARTS_WITH"}}}})])
    n = 0
    for i in range(14):
        r = ev(url, a["ARN"], uri="/api/x", headers={"x-api-key": "k1"}, record=True)
        n += r["Action"] == "BLOCK"
    assert n == 4
    assert ev(url, a["ARN"], uri="/api/x", headers={"x-api-key": "other"}, record=True)["Action"] == "ALLOW"
    assert ev(url, a["ARN"], uri="/static", headers={"x-api-key": "k1"}, record=True)["Action"] == "ALLOW"   # scope-down does not match
    a2 = mk_acl(waf, "ratei", [rule("r", 0, {"RateBasedStatement": {"Limit": 10, "AggregateKeyType": "IP"}})])
    for _ in range(12):
        ev(url, a2["ARN"], ip="198.18.5.5", record=True)
    k = waf.get_rate_based_statement_managed_keys(Scope="REGIONAL", WebACLName="ratei", WebACLId=a2["Id"], RuleName="r")
    assert k["ManagedKeysIPV4"]["Addresses"] == ["198.18.5.5/32"]
    assert code(waf.get_rate_based_statement_managed_keys, Scope="REGIONAL", WebACLName="rate", WebACLId=a["Id"], RuleName="r") == "WAFUnsupportedAggregateKeyTypeException"


def test_association_logging_sampled_requests_and_redaction(url, waf):
    a = mk_acl(waf, "assoc", [rule("blk", 0, {"ByteMatchStatement": {"SearchString": b"blockme", "FieldToMatch": {"QueryString": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "CONTAINS"}})])
    waf.associate_web_acl(WebACLArn=a["ARN"], ResourceArn=ALB)
    waf.associate_web_acl(WebACLArn=a["ARN"], ResourceArn=STAGE)
    assert code(waf.associate_web_acl, WebACLArn=a["ARN"], ResourceArn="arn:aws:s3:::nope-bucket-name") == "WAFInvalidParameterException"
    assert waf.get_web_acl_for_resource(ResourceArn=ALB)["WebACL"]["Name"] == "assoc"
    assert sorted(waf.list_resources_for_web_acl(WebACLArn=a["ARN"])["ResourceArns"]) == sorted([ALB, STAGE])
    assert waf.list_resources_for_web_acl(WebACLArn=a["ARN"], ResourceType="APPLICATION_LOAD_BALANCER")["ResourceArns"] == [ALB]
    assert code(waf.delete_web_acl, Name="assoc", Scope="REGIONAL", Id=a["Id"], LockToken=waf.get_web_acl(Name="assoc", Scope="REGIONAL", Id=a["Id"])["LockToken"]) == "WAFAssociatedItemException"
    # logging: destination naming rules, redaction, filter
    assert code(waf.put_logging_configuration, LoggingConfiguration={"ResourceArn": a["ARN"], "LogDestinationConfigs": ["arn:aws:s3:::plain-bucket"]}) == "WAFLogDestinationPermissionIssueException"
    cfg = waf.put_logging_configuration(LoggingConfiguration={"ResourceArn": a["ARN"], "LogDestinationConfigs": ["arn:aws:logs:us-east-1:123456789012:log-group:aws-waf-logs-sec"],
                                                              "RedactedFields": [{"QueryString": {}}, {"SingleHeader": {"Name": "authorization"}}],
                                                              "LoggingFilter": {"DefaultBehavior": "DROP", "Filters": [{"Behavior": "KEEP", "Requirement": "MEETS_ANY", "Conditions": [{"ActionCondition": {"Action": "BLOCK"}}]}]}})
    assert cfg["LoggingConfiguration"]["LogType"] == "WAF_LOGS"
    assert waf.get_logging_configuration(ResourceArn=a["ARN"])["LoggingConfiguration"]["RedactedFields"][0] == {"QueryString": {}}
    assert len(waf.list_logging_configurations(Scope="REGIONAL")["LoggingConfigurations"]) == 1
    ev(url, a["ARN"], uri="/ok", record=True)
    ev(url, a["ARN"], uri="/x", query="a=blockme", headers={"authorization": "secret", "user-agent": "c"}, record=True)
    recs = vy(url, "VyomiListLogRecords", {"WebAclArn": a["ARN"]})["Records"]
    assert len(recs) == 1 and recs[0]["action"] == "BLOCK" and recs[0]["httpRequest"]["args"] == "REDACTED"
    assert {h["name"]: h["value"] for h in recs[0]["httpRequest"]["headers"]}["authorization"] == "REDACTED"
    now = time.time()
    sr = waf.get_sampled_requests(WebAclArn=a["ARN"], RuleMetricName="blk", Scope="REGIONAL", TimeWindow={"StartTime": now - 600, "EndTime": now + 60}, MaxItems=10)
    assert sr["PopulationSize"] >= 1 and sr["SampledRequests"][0]["Action"] == "BLOCK"
    assert waf.get_top_path_statistics_by_traffic(WebAclArn=a["ARN"], Scope="REGIONAL", TimeWindow={"StartTime": now - 600, "EndTime": now + 60}, Limit=5, NumberOfTopTrafficBotsPerPath=1)["TotalRequestCount"] >= 1
    waf.delete_logging_configuration(ResourceArn=a["ARN"])
    assert code(waf.get_logging_configuration, ResourceArn=a["ARN"]) == "WAFNonexistentItemException"
    waf.disassociate_web_acl(ResourceArn=ALB)
    assert "WebACL" not in waf.get_web_acl_for_resource(ResourceArn=ALB)
    # evaluate through the resource ARN association
    assert vy(url, "VyomiEvaluateRequest", {"ResourceArn": STAGE, "Request": {"Uri": "/", "QueryString": "z=blockme"}})["Action"] == "BLOCK"


def test_api_keys_mobile_sdk_misc_operations(waf):
    k = waf.create_api_key(Scope="REGIONAL", TokenDomains=["example.com"])["APIKey"]
    assert waf.list_api_keys(Scope="REGIONAL")["APIKeySummaries"][0]["APIKey"] == k
    assert waf.get_decrypted_api_key(Scope="REGIONAL", APIKey=k)["TokenDomains"] == ["example.com"]
    waf.delete_api_key(Scope="REGIONAL", APIKey=k)
    assert code(waf.get_decrypted_api_key, Scope="REGIONAL", APIKey=k) == "WAFNonexistentItemException"
    assert waf.list_mobile_sdk_releases(Platform="IOS")["ReleaseSummaries"]
    assert waf.generate_mobile_sdk_release_url(Platform="ANDROID", ReleaseVersion="1.2.0")["Url"].startswith("https://")
    assert waf.list_events(Scope="REGIONAL")["Events"] == [] and waf.list_event_actors(Scope="REGIONAL", TimeWindow={"StartTime": 1, "EndTime": 2})["EventActors"] == []


def test_cloudfront_scope_acl_association_through_distribution(url, waf):
    acl = waf.create_web_acl(Name="cfacl", Scope="CLOUDFRONT", DefaultAction={"Block": {}}, Rules=[], VisibilityConfig=VIS("cfacl"))["Summary"]
    assert code(waf.associate_web_acl, WebACLArn=acl["ARN"], ResourceArn=STAGE) == "WAFInvalidParameterException"
    from core import waf_core
    waf_core._st()   # state is the bound store's account bag: put a distribution that references the ACL
    waf_core._BOUND.account.setdefault("cloudfront", {}).setdefault("dist", {}).setdefault("dists", {})["E1CF"] = {"id": "E1CF", "cfg": "<DistributionConfig><WebACLId>%s</WebACLId></DistributionConfig>" % acl["ARN"]}
    dist = "arn:aws:cloudfront::123456789012:distribution/E1CF"
    assert waf_core.acl_for_resource(dist)["Name"] == "cfacl"
    assert vy(url, "VyomiEvaluateRequest", {"ResourceArn": dist, "Request": {"Uri": "/"}})["Action"] == "BLOCK"
    assert any(x["ResourceArn"] == dist for x in vy(url, "VyomiAssociations", {"Scope": "CLOUDFRONT"})["Associations"])
    assert code(waf.delete_web_acl, Name="cfacl", Scope="CLOUDFRONT", Id=acl["Id"], LockToken=waf.get_web_acl(Name="cfacl", Scope="CLOUDFRONT", Id=acl["Id"])["LockToken"]) == "WAFAssociatedItemException"


def test_alb_forward_path_is_enforced():
    """The local ALB data plane asks core/waf_core before forwarding (routes/aws_elbv2.py)."""
    from core import waf_core
    from core.object_store import InMemoryObjectStore
    waf_core.bind(InMemoryObjectStore())
    st = waf_core._st()
    a = waf_core.wafv2_call("CreateWebACL", {"Name": "alb", "Scope": "REGIONAL", "DefaultAction": {"Allow": {}}, "VisibilityConfig": VIS("alb"), "Rules": [
        rule("nope", 0, {"ByteMatchStatement": {"SearchString": "L3ByaXZhdGU=", "FieldToMatch": {"UriPath": {}}, "TextTransformations": [{"Priority": 0, "Type": "NONE"}], "PositionalConstraint": "STARTS_WITH"}})]}, REG)["Summary"]
    waf_core.wafv2_call("AssociateWebACL", {"WebACLArn": a["ARN"], "ResourceArn": ALB}, REG)
    blocked = waf_core.check_resource(ALB, "GET", "/private/x", "", {"user-agent": "c"}, b"", "198.18.0.1")
    assert blocked["status"] == 403 and blocked["headers"]["x-amzn-waf-action"] == "block"
    assert waf_core.check_resource(ALB, "GET", "/public", "", {}, b"") is None
    assert waf_core.check_resource("arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/other/aa", "GET", "/private", "", {}, b"") is None
    assert st["assoc"][ALB] == a["ARN"]


def test_in_process_dispatch_matches_wire(url, waf):
    """Nano calls waf_core.handle in process (no moto, no HTTP): it must answer exactly as the wire does."""
    from core import waf_core
    r = waf_core.handle(None, {"x-amz-target": "AWSWAF_20190729.ListAvailableManagedRuleGroups", "authorization": "x"}, json.dumps({"Scope": "REGIONAL"}).encode())
    assert r["status"] == 200
    names_inproc = {g["Name"] for g in json.loads(r["body"])["ManagedRuleGroups"]}
    assert names_inproc == {g["Name"] for g in waf.list_available_managed_rule_groups(Scope="REGIONAL")["ManagedRuleGroups"]}
    e = waf_core.handle(None, {"x-amz-target": "AWSWAF_20190729.GetWebACL"}, json.dumps({"Scope": "REGIONAL", "Name": "zz", "Id": "x"}).encode())
    assert e["status"] == 400 and e["headers"]["x-amzn-errortype"] == "WAFNonexistentItemException"
