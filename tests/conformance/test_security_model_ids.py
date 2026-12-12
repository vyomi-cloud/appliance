"""Real boto3 clients over the in-process AwsWireRouter; every response is validated against the botocore OUTPUT shape
constraints (string min/max length, pattern, enum) so an id the simulator invents that the real SDK model would reject on
the next call (e.g. a 17-char Detective InvestigationId, a 32-char Audit Manager report id) fails here.

Run: PYTHONPATH=. <python with boto3+pytest> -m pytest tests/conformance/test_security_model_ids.py
"""
import io
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

import pytest

boto3 = pytest.importorskip("boto3")
from botocore.awsrequest import AWSResponse  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.aws_wire_router import AwsWireRouter  # noqa: E402

R = AwsWireRouter()
VIOLATIONS = []
NOTES = []
ID_LIKE = re.compile(r"(^id$|Id$|Ids$|^arn$|Arn$|Arns$|Uuid$|Key$)")


class _Raw:
    def __init__(self, b):
        self.b = io.BytesIO(b)

    def stream(self, *a, **k):
        yield self.b.getvalue()

    def read(self, *a):
        return self.b.read(*a)


def _hook(request, **kw):
    u = urlparse(request.url)
    body = request.body
    if hasattr(body, "read"):
        body = body.read()
    if isinstance(body, str):
        body = body.encode()
    hdr = {k.lower(): (v.decode() if isinstance(v, bytes) else v) for k, v in request.headers.items()}
    o = R.handle(request.method, u.path, dict(parse_qsl(u.query)), hdr, body or b"")
    r = AWSResponse(request.url, o["status"], {k: str(v) for k, v in o["headers"].items()}, None)
    r._content = o["body"] or b""
    r.raw = _Raw(r._content)
    return r


def _check(shape, val, path, svc):
    t = shape.type_name
    if t == "structure" and isinstance(val, dict):
        for k, v in val.items():
            if k in shape.members:
                _check(shape.members[k], v, f"{path}.{k}", svc)
    elif t == "list" and isinstance(val, list):
        for i, v in enumerate(val[:20]):
            _check(shape.member, v, f"{path}[{i}]", svc)
    elif t == "map" and isinstance(val, dict):
        for k, v in list(val.items())[:20]:
            _check(shape.value, v, f"{path}[{k}]", svc)
    elif t == "string" and isinstance(val, str) and ID_LIKE.search(re.sub(r"\[.*?\]$", "", path).rsplit(".", 1)[-1]):
        md = shape.metadata
        if "min" in md and len(val) < md["min"]:
            VIOLATIONS.append((svc, path, val, f"len {len(val)} < min {md['min']}"))
        elif "max" in md and len(val) > md["max"]:
            VIOLATIONS.append((svc, path, val, f"len {len(val)} > max {md['max']}"))
        elif md.get("pattern") and not re.search(md["pattern"], val):
            VIOLATIONS.append((svc, path, val, f"pattern {md['pattern']}"))
        elif shape.enum and val not in shape.enum:
            VIOLATIONS.append((svc, path, val, "enum"))


def _after(parsed, model, **kw):
    if model.output_shape is not None:
        _check(model.output_shape, {k: v for k, v in parsed.items() if k != "ResponseMetadata"}, model.name, model.service_model.service_name)


def client(svc, region="us-east-1"):
    c = boto3.client(svc, region_name=region, endpoint_url="http://x.local", aws_access_key_id="AKIAEXAMPLE", aws_secret_access_key="s")
    c.meta.events.register("before-send.*.*", _hook)
    c.meta.events.register("after-call.*.*", _after)
    return c


def test_detective_investigation_id_roundtrips():
    c = client("detective")
    g = c.create_graph()["GraphArn"]
    arn = "arn:aws:iam::123456789012:user/alice"
    inv = c.start_investigation(GraphArn=g, EntityArn=arn, ScopeStartTime="2026-01-01T00:00:00Z", ScopeEndTime="2026-12-01T00:00:00Z")["InvestigationId"]
    c.get_investigation(GraphArn=g, InvestigationId=inv)           # client-side min 21 would raise here
    c.list_indicators(GraphArn=g, InvestigationId=inv)
    c.list_investigations(GraphArn=g)


def test_auditmanager_report_id_roundtrips():
    c = client("auditmanager")
    c.register_account()
    fw = c.list_assessment_frameworks(frameworkType="Standard")["frameworkMetadataList"][0]["id"]
    a = c.create_assessment(name="a", assessmentReportsDestination={"destinationType": "S3", "destination": "s3://nobucket"}, scope={"awsAccounts": [{"id": "123456789012"}], "awsServices": []},
                            roles=[{"roleType": "PROCESS_OWNER", "roleArn": "arn:aws:iam::123456789012:user/a"}], frameworkId=fw)["assessment"]["metadata"]["id"]
    rid = c.create_assessment_report(name="r", assessmentId=a)["assessmentReport"]["id"]
    assert len(rid) == 36
    c.list_assessment_reports()


def _try(label, fn):
    """Run one op; a ParamValidationError means a previously returned id was rejected client-side."""
    from botocore.exceptions import ParamValidationError
    try:
        return fn()
    except ParamValidationError as e:
        raise AssertionError(f"{label}: {e}")
    except Exception as e:
        NOTES.append(f"{label}: {type(e).__name__}: {str(e)[:100]}")
        return None   # server-side business errors are other suites' concern


def test_ids_returned_by_security_cores_satisfy_the_model():
    # Verified Permissions
    c = client("verifiedpermissions")
    ps = c.create_policy_store(validationSettings={"mode": "OFF"})["policyStoreId"]
    _try("avp.get_policy_store", lambda: c.get_policy_store(policyStoreId=ps))
    pol = _try("avp.create_policy", lambda: c.create_policy(policyStoreId=ps, definition={"static": {"statement": "permit(principal, action, resource);"}}))
    if pol:
        _try("avp.get_policy", lambda: c.get_policy(policyStoreId=ps, policyId=pol["policyId"]))
    t = _try("avp.template", lambda: c.create_policy_template(policyStoreId=ps, statement="permit(principal == ?principal, action, resource);"))
    if t:
        _try("avp.get_template", lambda: c.get_policy_template(policyStoreId=ps, policyTemplateId=t["policyTemplateId"]))
    # Signer
    c = client("signer")
    pr = _try("signer.put_signing_profile", lambda: c.put_signing_profile(profileName="p1", platformId="AWSLambda-SHA384-ECDSA"))
    if pr:
        _try("signer.get_signing_profile", lambda: c.get_signing_profile(profileName="p1"))
        _try("signer.list_signing_jobs", lambda: c.list_signing_jobs())
    # Macie2
    c = client("macie2")
    _try("macie.enable", lambda: c.enable_macie())
    j = _try("macie.create_classification_job", lambda: c.create_classification_job(jobType="ONE_TIME", name="j", clientToken="tok-1", s3JobDefinition={"bucketDefinitions": [{"accountId": "123456789012", "buckets": ["b"]}]}))
    if j:
        _try("macie.describe_classification_job", lambda: c.describe_classification_job(jobId=j["jobId"]))
    _try("macie.list_findings", lambda: c.list_findings())
    ci = _try("macie.create_custom_data_identifier", lambda: c.create_custom_data_identifier(name="x", regex="abc[0-9]"))
    if ci:
        _try("macie.get_cdi", lambda: c.get_custom_data_identifier(id=ci["customDataIdentifierId"]))
    # Security Lake
    c = client("securitylake")
    _try("sl.create_data_lake", lambda: c.create_data_lake(configurations=[{"region": "us-east-1"}], metaStoreManagerRoleArn="arn:aws:iam::123456789012:role/r"))
    _try("sl.list_data_lakes", lambda: c.list_data_lakes())
    sub = _try("sl.create_subscriber", lambda: c.create_subscriber(subscriberName="s", sources=[{"awsLogSource": {"sourceName": "CLOUD_TRAIL_MGMT"}}], subscriberIdentity={"principal": "123456789012", "externalId": "xx"}))
    if sub:
        _try("sl.get_subscriber", lambda: c.get_subscriber(subscriberId=sub["subscriber"]["subscriberId"]))
    # Firewall Manager
    c = client("fms")
    _try("fms.list_policies", lambda: c.list_policies())
    # ACM PCA
    c = client("acm-pca")
    ca = _try("pca.create_ca", lambda: c.create_certificate_authority(CertificateAuthorityConfiguration={"KeyAlgorithm": "RSA_2048", "SigningAlgorithm": "SHA256WITHRSA", "Subject": {"CommonName": "root"}}, CertificateAuthorityType="ROOT"))
    if ca:
        _try("pca.describe_ca", lambda: c.describe_certificate_authority(CertificateAuthorityArn=ca["CertificateAuthorityArn"]))
        _try("pca.get_csr", lambda: c.get_certificate_authority_csr(CertificateAuthorityArn=ca["CertificateAuthorityArn"]))
    # WAFv2
    c = client("wafv2")
    w = _try("waf.create_web_acl", lambda: c.create_web_acl(Name="w", Scope="REGIONAL", DefaultAction={"Allow": {}}, VisibilityConfig={"SampledRequestsEnabled": True, "CloudWatchMetricsEnabled": True, "MetricName": "m"}))
    if w:
        s_ = w["Summary"]
        _try("waf.get_web_acl", lambda: c.get_web_acl(Name="w", Scope="REGIONAL", Id=s_["Id"]))
    # Config
    c = client("config")
    _try("config.describe_config_rules", lambda: c.describe_config_rules())
    # Security IR
    c = client("security-ir")
    cs = _try("ir.create_case", lambda: c.create_case(resolverType="self", title="t", description="d" * 30, engagementType="Investigation", reportedIncidentStartDate="2026-01-01T00:00:00Z",
                                                      impactedAwsRegions=[{"region": "us-east-1"}], watchers=[{"email": "a@b.co"}], impactedServices=["ec2"], impactedAccounts=["123456789012"], threatActorIpAddresses=[]))
    if cs:
        _try("ir.get_case", lambda: c.get_case(caseId=cs["caseId"]))


def test_acm_pca_audit_report_lifecycle():
    import base64
    c = client("acm-pca")
    s3 = client("s3")
    s3.create_bucket(Bucket="pca-audit")
    ca = c.create_certificate_authority(CertificateAuthorityConfiguration={"KeyAlgorithm": "RSA_2048", "SigningAlgorithm": "SHA256WITHRSA", "Subject": {"CommonName": "root"}},
                                        CertificateAuthorityType="ROOT")["CertificateAuthorityArn"]
    csr = c.get_certificate_authority_csr(CertificateAuthorityArn=ca)["Csr"]
    cert = c.issue_certificate(CertificateAuthorityArn=ca, Csr=csr.encode(), SigningAlgorithm="SHA256WITHRSA", TemplateArn="arn:aws:acm-pca:::template/RootCACertificate/V1",
                               Validity={"Value": 5, "Type": "YEARS"})["CertificateArn"]
    pem = c.get_certificate(CertificateAuthorityArn=ca, CertificateArn=cert)["Certificate"]
    c.import_certificate_authority_certificate(CertificateAuthorityArn=ca, Certificate=pem.encode())
    with pytest.raises(Exception) as e:
        c.create_certificate_authority_audit_report(CertificateAuthorityArn=ca, S3BucketName="no-such-bucket-x", AuditReportResponseFormat="JSON")
    assert "InvalidArgs" in str(e.value)
    for fmt in ("JSON", "CSV"):
        r = c.create_certificate_authority_audit_report(CertificateAuthorityArn=ca, S3BucketName="pca-audit", AuditReportResponseFormat=fmt)
        assert len(r["AuditReportId"]) == 36 and r["S3Key"].endswith("." + fmt.lower())
        d1 = c.describe_certificate_authority_audit_report(CertificateAuthorityArn=ca, AuditReportId=r["AuditReportId"])
        d2 = c.describe_certificate_authority_audit_report(CertificateAuthorityArn=ca, AuditReportId=r["AuditReportId"])
        assert (d1["AuditReportStatus"], d2["AuditReportStatus"]) == ("CREATING", "SUCCESS")
        body = s3.get_object(Bucket="pca-audit", Key=r["S3Key"])["Body"].read().decode()
        assert cert.rsplit("/", 1)[1] in body, body[:200]
    assert c.get_certificate_authority_certificate(CertificateAuthorityArn=ca)["Certificate"]


def test_elbv2_listener_rejects_a_certificate_arn_that_is_not_an_acm_certificate():
    e = client("ec2")
    vpc = e.create_vpc(CidrBlock="10.7.0.0/16")["Vpc"]["VpcId"]
    sn = [e.create_subnet(VpcId=vpc, CidrBlock=f"10.7.{i}.0/24", AvailabilityZone=f"us-east-1{z}")["Subnet"]["SubnetId"] for i, z in ((1, "a"), (2, "b"))]
    el = client("elbv2")
    lb = el.create_load_balancer(Name="lb-cert", Subnets=sn, Type="application")["LoadBalancers"][0]["LoadBalancerArn"]
    tg = el.create_target_group(Name="tg-cert", Protocol="HTTP", Port=80, VpcId=vpc)["TargetGroups"][0]["TargetGroupArn"]
    for bad in ("arn:aws:acm:us-east-1:123456789012:certificate/nope", "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"):
        with pytest.raises(Exception) as x:
            el.create_listener(LoadBalancerArn=lb, Protocol="HTTPS", Port=443, Certificates=[{"CertificateArn": bad}], DefaultActions=[{"Type": "forward", "TargetGroupArn": tg}])
        assert "CertificateNotFound" in str(x.value), x.value


def test_no_model_violations_so_far():
    assert not VIOLATIONS, VIOLATIONS
