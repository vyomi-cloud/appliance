"""ACM operations added from the botocore acm model: RevokeCertificate, TagResource/UntagResource/ListTagsForResource, ListCertificateDomainValidations,
SearchCertificates; plus the existing Get/PutAccountConfiguration and ExportCertificate for private certificates; the unimplemented families are explicit.
Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_security_gaps_aws_acm.py -q   (needs cryptography)"""
import base64
import json
import time

import pytest

pytest.importorskip("cryptography")
botocore = pytest.importorskip("botocore.session")

from core.aws_wire_router import AwsWireRouter  # noqa: E402

AUTH = "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/acm/aws4_request, SignedHeaders=host, Signature=0"
PCA = "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/acm-pca/aws4_request, SignedHeaders=host, Signature=0"


@pytest.fixture(scope="module")
def r():
    return AwsWireRouter()


def acm(r, op, **p):
    o = r.handle("POST", "/", {}, {"authorization": AUTH, "x-amz-target": "CertificateManager." + op, "content-type": "application/x-amz-json-1.1"}, json.dumps(p).encode())
    return o["status"], json.loads(o["body"] or b"{}")


def issued(r, domain, **kw):
    s, d = acm(r, "RequestCertificate", DomainName=domain, ValidationMethod="DNS", **kw)
    assert s == 200, d
    arn = d["CertificateArn"]
    assert acm(r, "VyomiApproveCertificate", CertificateArn=arn)[0] == 200
    assert acm(r, "DescribeCertificate", CertificateArn=arn)[1]["Certificate"]["Status"] == "ISSUED"
    return arn


def test_revoke_certificate_rules_and_state(r):
    arn = issued(r, "revoke.example.com", Options={"Export": "ENABLED"})
    # not exported yet
    s, d = acm(r, "RevokeCertificate", CertificateArn=arn, RevocationReason="KEY_COMPROMISE")
    assert s == 400 and d["__type"] == "ValidationException" and "previously exported" in d["message"]
    assert acm(r, "RevokeCertificate", CertificateArn=arn, RevocationReason="NOPE")[1]["__type"] == "ValidationException"
    s, d = acm(r, "ExportCertificate", CertificateArn=arn, Passphrase=base64.b64encode(b"hunter22").decode())
    assert s == 200 and d["PrivateKey"].startswith("-----BEGIN ENCRYPTED PRIVATE KEY-----")
    # in use blocks revocation
    acm(r, "VyomiAssociateCertificate", CertificateArn=arn, ResourceArn="arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/x/1")
    assert acm(r, "RevokeCertificate", CertificateArn=arn, RevocationReason="KEY_COMPROMISE")[1]["__type"] == "ResourceInUseException"
    acm(r, "VyomiDisassociateCertificate", CertificateArn=arn, ResourceArn="arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/x/1")
    s, d = acm(r, "RevokeCertificate", CertificateArn=arn, RevocationReason="KEY_COMPROMISE")
    assert s == 200 and d == {"CertificateArn": arn}
    cert = acm(r, "DescribeCertificate", CertificateArn=arn)[1]["Certificate"]
    assert cert["Status"] == "REVOKED" and cert["RevocationReason"] == "KEY_COMPROMISE" and cert["RevokedAt"] > 0 and cert["RenewalEligibility"] == "INELIGIBLE"
    assert acm(r, "RevokeCertificate", CertificateArn=arn, RevocationReason="KEY_COMPROMISE")[1]["__type"] == "ConflictException"
    # ListCertificates filter + a revoked certificate cannot be attached
    assert [c["CertificateArn"] for c in acm(r, "ListCertificates", CertificateStatuses=["REVOKED"])[1]["CertificateSummaryList"]] == [arn]
    from core import acm_core
    with pytest.raises(acm_core.CertError):
        acm_core.validate_certificate(arn, store=r.s3, region="us-east-1")
    assert acm(r, "RevokeCertificate", CertificateArn="arn:aws:acm:us-east-1:123456789012:certificate/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12, RevocationReason="UNSPECIFIED")[1]["__type"] == "ResourceNotFoundException"
    assert acm(r, "RevokeCertificate", CertificateArn="bad", RevocationReason="UNSPECIFIED")[1]["__type"] == "InvalidArnException"


def test_revoke_only_for_public_certificates(r):
    from tests.conformance.test_acm_shield_core import bootstrap_root, pca
    imported = acm(r, "ImportCertificate", Certificate="x", PrivateKey="y")
    assert imported[1]["__type"] == "ValidationException"            # malformed material stays a clean validation error
    ca = bootstrap_root(r, cn="Revoke Root CA")
    s, d = acm(r, "RequestCertificate", DomainName="priv.example.com", CertificateAuthorityArn=ca)
    assert s == 200, d
    s, d2 = acm(r, "RevokeCertificate", CertificateArn=d["CertificateArn"], RevocationReason="UNSPECIFIED")
    assert d2["__type"] == "ValidationException" and "AWS Private CA" in d2["message"]


def test_private_certificate_export_and_account_configuration(r):
    from tests.conformance.test_acm_shield_core import bootstrap_root
    ca = bootstrap_root(r, cn="Export Root CA")
    arn = acm(r, "RequestCertificate", DomainName="exp.example.com", CertificateAuthorityArn=ca)[1]["CertificateArn"]
    s, d = acm(r, "ExportCertificate", CertificateArn=arn, Passphrase=base64.b64encode(b"passw0rd").decode())
    assert s == 200 and "BEGIN CERTIFICATE" in d["Certificate"] and "ENCRYPTED PRIVATE KEY" in d["PrivateKey"]
    assert acm(r, "ExportCertificate", CertificateArn=arn, Passphrase=base64.b64encode(b"x").decode())[1]["__type"] == "ValidationException"
    assert acm(r, "PutAccountConfiguration", IdempotencyToken="tok1", ExpiryEvents={"DaysBeforeExpiry": 30})[0] == 200
    assert acm(r, "GetAccountConfiguration")[1] == {"ExpiryEvents": {"DaysBeforeExpiry": 30}}
    assert acm(r, "PutAccountConfiguration", IdempotencyToken="tok2", ExpiryEvents={"DaysBeforeExpiry": 99})[1]["__type"] == "ValidationException"


def test_tag_resource_family_is_for_non_certificate_resources(r):
    cert = issued(r, "tags.example.com")
    assert acm(r, "TagResource", ResourceArn=cert, Tags=[{"Key": "a", "Value": "b"}])[1]["__type"] == "ValidationException"
    assert acm(r, "ListTagsForResource", ResourceArn=cert)[1]["__type"] == "ValidationException"
    acme = "arn:aws:acm:us-east-1:123456789012:acme-endpoint/ep-1"
    for op, kw in (("TagResource", {"Tags": [{"Key": "a"}]}), ("UntagResource", {"TagKeys": ["a"]}), ("ListTagsForResource", {})):
        assert acm(r, op, ResourceArn=acme, **kw)[1]["__type"] == "ResourceNotFoundException"
    assert acm(r, "TagResource", ResourceArn="nonsense", Tags=[])[1]["__type"] == "ValidationException"
    # the certificate tag operations keep working
    assert acm(r, "AddTagsToCertificate", CertificateArn=cert, Tags=[{"Key": "env", "Value": "dev"}])[0] == 200
    assert acm(r, "ListTagsForCertificate", CertificateArn=cert)[1]["Tags"] == [{"Key": "env", "Value": "dev"}]


def test_list_certificate_domain_validations(r):
    s, d = acm(r, "RequestCertificate", DomainName="dv.example.com", SubjectAlternativeNames=["www.dv.example.com"], ValidationMethod="DNS")
    arn = d["CertificateArn"]
    s, d = acm(r, "ListCertificateDomainValidations", CertificateArn=arn)
    names = {x["DomainName"]: x for x in d["DomainValidationSummaryList"]}
    assert set(names) == {"dv.example.com", "www.dv.example.com"}
    a = names["dv.example.com"]["ActiveValidationConfiguration"]
    assert a["ValidationMethod"] == "DNS" and a["ValidationStatus"] == "PENDING_VALIDATION" and a["ValidationChallenge"]["DnsValidationChallenge"]["ResourceRecord"]["Type"] == "CNAME"
    em = acm(r, "RequestCertificate", DomainName="mail.example.com", ValidationMethod="EMAIL")[1]["CertificateArn"]
    e = acm(r, "ListCertificateDomainValidations", CertificateArn=em)[1]["DomainValidationSummaryList"][0]["ActiveValidationConfiguration"]
    assert e["ValidationChallenge"]["EmailValidationChallenge"]["ValidationEmails"][0].endswith("@mail.example.com")
    assert acm(r, "ListCertificateDomainValidations", CertificateArn=arn, MaxItems=1)[1]["NextToken"] == "1"


def test_search_certificates(r):
    a = issued(r, "search-a.example.com", Options={"Export": "ENABLED"})
    acm(r, "ExportCertificate", CertificateArn=a, Passphrase=base64.b64encode(b"hunter22").decode())
    b = acm(r, "RequestCertificate", DomainName="search-b.example.com", ValidationMethod="DNS")[1]["CertificateArn"]
    def search(stmt, **kw):
        s, d = acm(r, "SearchCertificates", FilterStatement=stmt, **kw)
        assert s == 200, d
        return [x["CertificateArn"] for x in d["Results"]]
    assert search({"Filter": {"CertificateArn": a}}) == [a]
    assert search({"And": [{"Filter": {"AcmCertificateMetadataFilter": {"Status": "PENDING_VALIDATION"}}}, {"Filter": {"X509AttributeFilter": {"Subject": {"CommonName": {"Value": "search-", "ComparisonOperator": "CONTAINS"}}}}}]}) == [b]
    assert a in search({"Not": {"Filter": {"AcmCertificateMetadataFilter": {"Status": "PENDING_VALIDATION"}}}})
    exp = search({"Filter": {"AcmCertificateMetadataFilter": {"Exported": True, "Type": "AMAZON_ISSUED"}}})
    assert a in exp and b not in exp
    assert set(search({"Or": [{"Filter": {"CertificateArn": a}}, {"Filter": {"CertificateArn": b}}]}, SortBy="CERTIFICATE_ARN", SortOrder="DESCENDING")) == {a, b}
    s, d = acm(r, "SearchCertificates", FilterStatement={"Filter": {"CertificateArn": a}})
    res = d["Results"][0]
    assert res["X509Attributes"]["Subject"]["CommonName"] == "search-a.example.com" and res["CertificateMetadata"]["AcmCertificateMetadata"]["Status"] == "ISSUED"
    assert acm(r, "SearchCertificates", FilterStatement={})[1]["__type"] == "ValidationException"
    assert acm(r, "SearchCertificates", FilterStatement={"Filter": {"X509AttributeFilter": {"Bogus": 1}}})[1]["__type"] == "ValidationException"
    assert acm(r, "SearchCertificates", FilterStatement={"Filter": {"CertificateArn": a}}, MaxResults=501)[1]["__type"] == "ValidationException"


def test_acme_member_and_inventory_ops_are_explicitly_unsupported_never_faked(r):
    # these ARE in the current botocore acm model; Vyomi answers UnknownOperationException with the reason instead of a fake success
    model = botocore.get_session().get_service_model("acm")
    families = [o for o in model.operation_names if any(f in o for f in ("Acme", "Member", "Inventory"))]
    assert len(families) >= 20
    for op in families:
        s, d = acm(r, op, CertificateArn="x", ResourceArn="x")
        assert s == 400 and d["__type"] == "UnknownOperationException" and "does not implement" in d["message"], (op, d)


def test_every_other_modelled_operation_is_implemented(r):
    model = botocore.get_session().get_service_model("acm")
    gone = []
    for op in model.operation_names:
        if any(f in op for f in ("Acme", "Member", "Inventory")):
            continue
        s, d = acm(r, op)
        if d.get("__type") == "UnknownOperationException":
            gone.append(op)
    assert gone == []
