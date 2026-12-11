"""AWS Certificate Manager + AWS Shield control planes via AwsWireRouter (JSON 1.1): ACM request/validation state machine, issued X.509,
import/export/delete/tags/renewal/expiry, usage associations, account configuration; Shield Advanced subscription, protections,
groups, DRT, emergency contacts, empty attack data.

Run: PYTHONPATH=. python3 tests/conformance/test_acm_shield_core.py   (needs `cryptography`; run with a venv that has it)
"""
import base64
import datetime
import json

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

from core.aws_wire_router import AwsWireRouter

ACM = "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/acm/aws4_request, SignedHeaders=host, Signature=0"
SH = "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/shield/aws4_request, SignedHeaders=host, Signature=0"
PCA = "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/acm-pca/aws4_request, SignedHeaders=host, Signature=0"
B64 = lambda b: base64.b64encode(b).decode()


def _check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name} {detail}")
    print(f"  ok  {name}")


def call(r, auth, prefix, op, body=None, region=None):
    a = auth.replace("us-east-1", region) if region else auth
    o = r.handle("POST", "/", {}, {"authorization": a, "x-amz-target": f"{prefix}.{op}", "content-type": "application/x-amz-json-1.1"},
                 json.dumps(body or {}).encode())
    d = json.loads(o["body"]) if o["body"] else {}
    return o["status"], d, o["headers"]


def acm(r, op, body=None, region=None):
    return call(r, ACM, "CertificateManager", op, body, region)[:2]


def sh(r, op, body=None):
    return call(r, SH, "AWSShield_20160616", op, body)


def pca(r, op, body=None, region=None):
    return call(r, PCA, "ACMPrivateCA", op, body, region)


def bootstrap_root(r, cn="Vyomi Test Root CA", revocation=None, **extra):
    """Create a ROOT private CA and activate it exactly like AWS: CSR -> self-issue with RootCACertificate/V1 -> import."""
    body = {"CertificateAuthorityType": "ROOT",
            "CertificateAuthorityConfiguration": {"KeyAlgorithm": "RSA_2048", "SigningAlgorithm": "SHA256WITHRSA",
                                                  "Subject": {"Country": "US", "Organization": "Vyomi", "CommonName": cn}}, **extra}
    if revocation:
        body["RevocationConfiguration"] = revocation
    s, o, h = pca(r, "CreateCertificateAuthority", body)
    assert s == 200, o
    arn = o["CertificateAuthorityArn"]
    csr = pca(r, "GetCertificateAuthorityCsr", {"CertificateAuthorityArn": arn})[1]["Csr"]
    iss = pca(r, "IssueCertificate", {"CertificateAuthorityArn": arn, "Csr": B64(csr.encode()), "SigningAlgorithm": "SHA256WITHRSA",
                                      "TemplateArn": "arn:aws:acm-pca:::template/RootCACertificate/V1", "Validity": {"Type": "YEARS", "Value": 10}})
    assert iss[0] == 200, iss
    cert = pca(r, "GetCertificate", {"CertificateAuthorityArn": arn, "CertificateArn": iss[1]["CertificateArn"]})[1]["Certificate"]
    s2 = pca(r, "ImportCertificateAuthorityCertificate", {"CertificateAuthorityArn": arn, "Certificate": B64(cert.encode())})
    assert s2[0] == 200, s2
    return arn


def selfsigned(cn, sans=(), key=None, days=30):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=days)))
    if sans:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in sans]), critical=False)
    cert = b.sign(key, hashes.SHA256() if isinstance(key, rsa.RSAPrivateKey) else hashes.SHA256())
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def test_acm():
    r = AwsWireRouter()
    s, o = acm(r, "ListCertificates")
    _check("empty list", s == 200 and o["CertificateSummaryList"] == [])
    s, o = acm(r, "RequestCertificate", {"DomainName": "bad_domain"})
    _check("invalid domain refused", s == 400)
    s, o = acm(r, "RequestCertificate", {"DomainName": "example.com", "SubjectAlternativeNames": ["*.example.com", "www.example.com"], "IdempotencyToken": "tok1",
                                         "Tags": [{"Key": "env", "Value": "dev"}]})
    arn = o["CertificateArn"]
    _check("request", s == 200 and arn.startswith("arn:aws:acm:us-east-1:123456789012:certificate/"))
    _check("idempotent", acm(r, "RequestCertificate", {"DomainName": "example.com", "IdempotencyToken": "tok1"})[1]["CertificateArn"] == arn)
    acm(r, "VyomiSetAutoValidateSeconds", {"Seconds": 100000})
    s, o = acm(r, "RequestCertificate", {"DomainName": "pend.example.com"})
    parn = o["CertificateArn"]
    d = acm(r, "DescribeCertificate", {"CertificateArn": parn})[1]["Certificate"]
    _check("pending validation", d["Status"] == "PENDING_VALIDATION" and d["Type"] == "AMAZON_ISSUED" and d["RenewalEligibility"] == "INELIGIBLE")
    rec = d["DomainValidationOptions"][0]["ResourceRecord"]
    _check("cname record", rec["Type"] == "CNAME" and rec["Name"].startswith("_") and rec["Name"].endswith(".pend.example.com.") and rec["Value"].endswith(".acm-validations.aws."))
    st, e = acm(r, "GetCertificate", {"CertificateArn": parn})
    _check("get while pending -> in progress", st == 400, e)
    d = acm(r, "VyomiApproveCertificate", {"CertificateArn": parn})[1]
    _check("approve -> issued", d["Status"] == "ISSUED")
    c = acm(r, "DescribeCertificate", {"CertificateArn": parn})[1]["Certificate"]
    _check("issued fields", c["Status"] == "ISSUED" and c["KeyAlgorithm"] == "RSA-2048" and c["Serial"].count(":") > 3 and c["NotAfter"] > c["NotBefore"]
           and c["DomainValidationOptions"][0]["ValidationStatus"] == "SUCCESS" and c["ExtendedKeyUsages"][0]["OID"] == "1.3.6.1.5.5.7.3.1")
    g = acm(r, "GetCertificate", {"CertificateArn": parn})[1]
    leaf = x509.load_pem_x509_certificate(g["Certificate"].encode())
    root = x509.load_pem_x509_certificate(g["CertificateChain"].encode())
    _check("real X.509 leaf signed by chain", leaf.issuer == root.subject and leaf.subject.rfc4514_string() == "CN=pend.example.com"
           and leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName) == ["pend.example.com"])
    root.public_key().verify(leaf.signature, leaf.tbs_certificate_bytes, __import__("cryptography.hazmat.primitives.asymmetric.padding", fromlist=["x"]).PKCS1v15(), hashes.SHA256())
    _check("chain signature verifies", True)

    # DNS auto-validation after the propagation delay
    acm(r, "VyomiSetAutoValidateSeconds", {"Seconds": 0})
    a2 = acm(r, "RequestCertificate", {"DomainName": "auto.example.com", "KeyAlgorithm": "EC_prime256v1"})[1]["CertificateArn"]
    d = acm(r, "DescribeCertificate", {"CertificateArn": a2})[1]["Certificate"]
    _check("dns auto issues (EC)", d["Status"] == "ISSUED" and d["KeyAlgorithm"] == "EC-prime256v1" and d["KeyUsages"] == [{"Name": "DIGITAL_SIGNATURE"}])

    # EMAIL validation never auto-issues; timeout after 72h
    e = acm(r, "RequestCertificate", {"DomainName": "mail.example.com", "ValidationMethod": "EMAIL"})[1]["CertificateArn"]
    d = acm(r, "DescribeCertificate", {"CertificateArn": e})[1]["Certificate"]
    o0 = d["DomainValidationOptions"][0]
    _check("email validation options", d["Status"] == "PENDING_VALIDATION" and "admin@mail.example.com" in o0["ValidationEmails"] and "ResourceRecord" not in o0)
    _check("resend email", acm(r, "ResendValidationEmail", {"CertificateArn": e, "Domain": "mail.example.com", "ValidationDomain": "example.com"})[0] == 200)
    _check("resend bad validation domain", acm(r, "ResendValidationEmail", {"CertificateArn": e, "Domain": "mail.example.com", "ValidationDomain": "other.org"})[0] == 400)
    acm(r, "VyomiAdvanceTime", {"Days": 4})
    d = acm(r, "DescribeCertificate", {"CertificateArn": e})[1]["Certificate"]
    _check("email times out after 72h", d["Status"] == "VALIDATION_TIMED_OUT" and d["FailureReason"] == "NO_AVAILABLE_CONTACTS")

    # tags
    t = acm(r, "ListTagsForCertificate", {"CertificateArn": arn})[1]["Tags"]
    _check("request tags", t == [{"Key": "env", "Value": "dev"}])
    acm(r, "AddTagsToCertificate", {"CertificateArn": arn, "Tags": [{"Key": "team", "Value": "x"}]})
    acm(r, "RemoveTagsFromCertificate", {"CertificateArn": arn, "Tags": [{"Key": "env"}]})
    _check("add/remove tags", acm(r, "ListTagsForCertificate", {"CertificateArn": arn})[1]["Tags"] == [{"Key": "team", "Value": "x"}])
    _check("aws: tag refused", acm(r, "AddTagsToCertificate", {"CertificateArn": arn, "Tags": [{"Key": "aws:x", "Value": "1"}]})[0] == 400)

    # import
    pem, key = selfsigned("imp.example.com", ["imp.example.com", "alt.example.com"])
    s, o = acm(r, "ImportCertificate", {"Certificate": B64(pem), "PrivateKey": B64(key), "Tags": [{"Key": "k", "Value": "v"}]})
    ia = o["CertificateArn"]
    d = acm(r, "DescribeCertificate", {"CertificateArn": ia})[1]["Certificate"]
    _check("import", s == 200 and d["Type"] == "IMPORTED" and d["DomainName"] == "imp.example.com" and d["SubjectAlternativeNames"] == ["imp.example.com", "alt.example.com"]
           and d["Status"] == "ISSUED" and d["RenewalEligibility"] == "INELIGIBLE" and "ImportedAt" in d)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    _check("mismatched key refused", acm(r, "ImportCertificate", {"Certificate": B64(pem), "PrivateKey": B64(other)})[0] == 400)
    _check("garbage refused", acm(r, "ImportCertificate", {"Certificate": B64(b"junk"), "PrivateKey": B64(key)})[0] == 400)
    ecpem, eckey = selfsigned("ec.example.com", key=ec.generate_private_key(ec.SECP384R1()))
    ea = acm(r, "ImportCertificate", {"Certificate": B64(ecpem), "PrivateKey": B64(eckey)})[1]["CertificateArn"]
    _check("import EC", acm(r, "DescribeCertificate", {"CertificateArn": ea})[1]["Certificate"]["KeyAlgorithm"] == "EC-secp384r1")
    pem2, key2 = selfsigned("imp.example.com")
    _check("reimport keeps arn", acm(r, "ImportCertificate", {"CertificateArn": ia, "Certificate": B64(pem2), "PrivateKey": B64(key2)})[1]["CertificateArn"] == ia)
    _check("reimport of issued refused", acm(r, "ImportCertificate", {"CertificateArn": parn, "Certificate": B64(pem2), "PrivateKey": B64(key2)})[0] == 400)
    _check("imported not exportable", acm(r, "ExportCertificate", {"CertificateArn": ia, "Passphrase": B64(b"secret")})[0] == 400)
    acm(r, "VyomiAdvanceTime", {"Days": 40})
    _check("imported expires", acm(r, "DescribeCertificate", {"CertificateArn": ia})[1]["Certificate"]["Status"] == "EXPIRED")

    # list + filters + paging
    s, o = acm(r, "ListCertificates", {"CertificateStatuses": ["ISSUED"]})
    _check("list filter by status", {x["Status"] for x in o["CertificateSummaryList"]} == {"ISSUED"})
    s, o = acm(r, "ListCertificates", {"MaxItems": 2})
    _check("list paging", len(o["CertificateSummaryList"]) == 2 and "NextToken" in o)
    s, o2 = acm(r, "ListCertificates", {"MaxItems": 100, "NextToken": o["NextToken"]})
    _check("list page 2", o2["CertificateSummaryList"] and not set(x["CertificateArn"] for x in o["CertificateSummaryList"]) & set(x["CertificateArn"] for x in o2["CertificateSummaryList"]))
    _check("region scoped", acm(r, "ListCertificates", region="eu-west-1")[1]["CertificateSummaryList"] == [])
    _check("other region not found", acm(r, "DescribeCertificate", {"CertificateArn": arn}, region="eu-west-1")[0] == 400)

    # export: needs Export=ENABLED
    _check("public not exportable", acm(r, "ExportCertificate", {"CertificateArn": parn, "Passphrase": B64(b"secret")})[0] == 400)
    xa = acm(r, "RequestCertificate", {"DomainName": "exp.example.com", "Options": {"Export": "ENABLED"}})[1]["CertificateArn"]
    s, o = acm(r, "ExportCertificate", {"CertificateArn": xa, "Passphrase": B64(b"secret")})
    _check("export encrypted key", s == 200 and "ENCRYPTED PRIVATE KEY" in o["PrivateKey"] and "BEGIN CERTIFICATE" in o["Certificate"])
    serialization.load_pem_private_key(o["PrivateKey"].encode(), password=b"secret")
    _check("export key decrypts with passphrase", True)
    _check("export eligible", acm(r, "DescribeCertificate", {"CertificateArn": xa})[1]["Certificate"]["RenewalEligibility"] == "ELIGIBLE")
    _check("export short passphrase refused", acm(r, "ExportCertificate", {"CertificateArn": xa, "Passphrase": B64(b"ab")})[0] == 400)

    # private CA
    pca_arn = bootstrap_root(r)
    pa = acm(r, "RequestCertificate", {"DomainName": "corp.internal.example.com", "CertificateAuthorityArn": pca_arn})[1]["CertificateArn"]
    d = acm(r, "DescribeCertificate", {"CertificateArn": pa})[1]["Certificate"]
    _check("private cert issued at once", d["Type"] == "PRIVATE" and d["Status"] == "ISSUED" and d["CertificateAuthorityArn"] == pca_arn)
    _check("private export", acm(r, "ExportCertificate", {"CertificateArn": pa, "Passphrase": B64(b"passw0rd")})[0] == 200)
    _check("private renew", acm(r, "RenewCertificate", {"CertificateArn": pa})[0] == 200)
    _check("bad pca arn", acm(r, "RequestCertificate", {"DomainName": "x.example.com", "CertificateAuthorityArn": "nope"})[0] == 400)

    # usage + delete + renewal window
    ua = acm(r, "RequestCertificate", {"DomainName": "use.example.com"})[1]["CertificateArn"]
    lb = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/x/abc"
    _check("associate", acm(r, "VyomiAssociateCertificate", {"CertificateArn": ua, "ResourceArn": lb})[1]["InUseBy"] == [lb])
    d = acm(r, "DescribeCertificate", {"CertificateArn": ua})[1]["Certificate"]
    _check("in use -> eligible", d["InUseBy"] == [lb] and d["RenewalEligibility"] == "ELIGIBLE")
    o = call(r, ACM, "CertificateManager", "DeleteCertificate", {"CertificateArn": ua})
    _check("delete in-use code", o[2]["x-amzn-errortype"] == "ResourceInUseException")
    old_serial = d["Serial"]
    acm(r, "VyomiAdvanceTime", {"Days": 340})        # inside the 60-day window of a 395-day cert
    d = acm(r, "DescribeCertificate", {"CertificateArn": ua})[1]["Certificate"]
    _check("auto renewed in window", d["RenewalSummary"]["RenewalStatus"] == "SUCCESS" and d["Serial"] != old_serial and d["Status"] == "ISSUED")
    acm(r, "VyomiDisassociateCertificate", {"CertificateArn": ua, "ResourceArn": lb})
    _check("delete after disassociate", acm(r, "DeleteCertificate", {"CertificateArn": ua})[0] == 200)
    _check("deleted is gone", acm(r, "DescribeCertificate", {"CertificateArn": ua})[0] == 400)
    _check("invalid arn", call(r, ACM, "CertificateManager", "DescribeCertificate", {"CertificateArn": "bad"})[2]["x-amzn-errortype"] == "InvalidArnException")

    # email renewal waits for approval
    ee = acm(r, "RequestCertificate", {"DomainName": "em2.example.com", "ValidationMethod": "EMAIL"})[1]["CertificateArn"]
    acm(r, "VyomiApproveCertificate", {"CertificateArn": ee})
    acm(r, "VyomiAssociateCertificate", {"CertificateArn": ee, "ResourceArn": lb})
    acm(r, "VyomiAdvanceTime", {"Days": 340})
    d = acm(r, "DescribeCertificate", {"CertificateArn": ee})[1]["Certificate"]
    _check("email renewal pending validation", d["RenewalSummary"]["RenewalStatus"] == "PENDING_VALIDATION")
    acm(r, "VyomiApproveCertificate", {"CertificateArn": ee})
    _check("email renewal approved", acm(r, "DescribeCertificate", {"CertificateArn": ee})[1]["Certificate"]["RenewalSummary"]["RenewalStatus"] == "SUCCESS")

    # account configuration + options
    _check("default expiry events", acm(r, "GetAccountConfiguration")[1] == {"ExpiryEvents": {"DaysBeforeExpiry": 45}})
    _check("put needs token", acm(r, "PutAccountConfiguration", {"ExpiryEvents": {"DaysBeforeExpiry": 10}})[0] == 400)
    _check("put range", acm(r, "PutAccountConfiguration", {"IdempotencyToken": "t", "ExpiryEvents": {"DaysBeforeExpiry": 99}})[0] == 400)
    acm(r, "PutAccountConfiguration", {"IdempotencyToken": "t", "ExpiryEvents": {"DaysBeforeExpiry": 20}})
    _check("get after put", acm(r, "GetAccountConfiguration")[1]["ExpiryEvents"]["DaysBeforeExpiry"] == 20)
    _check("update options", acm(r, "UpdateCertificateOptions", {"CertificateArn": xa, "Options": {"CertificateTransparencyLoggingPreference": "DISABLED"}})[0] == 200
           and acm(r, "DescribeCertificate", {"CertificateArn": xa})[1]["Certificate"]["Options"]["CertificateTransparencyLoggingPreference"] == "DISABLED")
    _check("unknown op", acm(r, "Nope", {"CertificateArn": arn})[0] == 400)


def test_shield():
    r = AwsWireRouter()
    _check("standard implicit: inactive", sh(r, "GetSubscriptionState")[1] == {"SubscriptionState": "INACTIVE"})
    s, o, h = sh(r, "DescribeSubscription")
    _check("no subscription", h["x-amzn-errortype"] == "ResourceNotFoundException")
    cf = "arn:aws:cloudfront::123456789012:distribution/E1ABCDEF"
    _check("protection needs subscription", sh(r, "CreateProtection", {"Name": "cf", "ResourceArn": cf})[2]["x-amzn-errortype"] == "InvalidOperationException")
    _check("subscribe", sh(r, "CreateSubscription")[0] == 200 and sh(r, "GetSubscriptionState")[1]["SubscriptionState"] == "ACTIVE")
    _check("double subscribe", sh(r, "CreateSubscription")[2]["x-amzn-errortype"] == "ResourceAlreadyExistsException")
    sub = sh(r, "DescribeSubscription")[1]["Subscription"]
    _check("subscription fields", sub["TimeCommitmentInSeconds"] == 31536000 and sub["AutoRenew"] == "ENABLED" and sub["ProactiveEngagementStatus"] == "DISABLED"
           and sub["SubscriptionLimits"]["ProtectionGroupLimits"]["MaxProtectionGroups"] > 0)
    _check("update autorenew", sh(r, "UpdateSubscription", {"AutoRenew": "DISABLED"})[0] == 200 and sh(r, "DescribeSubscription")[1]["Subscription"]["AutoRenew"] == "DISABLED")
    _check("delete locked", sh(r, "DeleteSubscription")[2]["x-amzn-errortype"] == "LockedSubscriptionException")

    pid = sh(r, "CreateProtection", {"Name": "cf", "ResourceArn": cf, "Tags": [{"Key": "a", "Value": "b"}]})[1]["ProtectionId"]
    _check("create protection", len(pid) == 36)
    _check("duplicate resource", sh(r, "CreateProtection", {"Name": "cf2", "ResourceArn": cf})[2]["x-amzn-errortype"] == "ResourceAlreadyExistsException")
    _check("unsupported resource", sh(r, "CreateProtection", {"Name": "x", "ResourceArn": "arn:aws:s3:::bucket"})[2]["x-amzn-errortype"] == "InvalidResourceException")
    alb = "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/web/50dc6c495c0c9188"
    eip = "arn:aws:ec2:us-east-1:123456789012:eip-allocation/eipalloc-0123456789abcdef0"
    sh(r, "CreateProtection", {"Name": "alb", "ResourceArn": alb})
    sh(r, "CreateProtection", {"Name": "eip", "ResourceArn": eip})
    d = sh(r, "DescribeProtection", {"ProtectionId": pid})[1]["Protection"]
    _check("describe by id", d["Name"] == "cf" and d["ProtectionArn"] == f"arn:aws:shield::123456789012:protection/{pid}" and d["HealthCheckIds"] == [])
    _check("describe by resource", sh(r, "DescribeProtection", {"ResourceArn": alb})[1]["Protection"]["Name"] == "alb")
    _check("list", [x["Name"] for x in sh(r, "ListProtections")[1]["Protections"]] == ["cf", "alb", "eip"])
    _check("list filter by type", [x["Name"] for x in sh(r, "ListProtections", {"InclusionFilters": {"ResourceTypes": ["APPLICATION_LOAD_BALANCER"]}})[1]["Protections"]] == ["alb"])
    o = sh(r, "ListProtections", {"MaxResults": 2})[1]
    _check("list paging", len(o["Protections"]) == 2 and o["NextToken"])
    hc = "arn:aws:route53:::healthcheck/11111111-2222-3333-4444-555555555555"
    sh(r, "AssociateHealthCheck", {"ProtectionId": pid, "HealthCheckArn": hc})
    _check("health check associated", sh(r, "DescribeProtection", {"ProtectionId": pid})[1]["Protection"]["HealthCheckIds"] == ["11111111-2222-3333-4444-555555555555"])
    _check("auto response on cf", sh(r, "EnableApplicationLayerAutomaticResponse", {"ResourceArn": cf, "Action": {"Block": {}}})[0] == 200
           and sh(r, "DescribeProtection", {"ProtectionId": pid})[1]["Protection"]["ApplicationLayerAutomaticResponseConfiguration"]["Status"] == "ENABLED")
    _check("auto response on eip refused", sh(r, "EnableApplicationLayerAutomaticResponse", {"ResourceArn": eip, "Action": {"Block": {}}})[2]["x-amzn-errortype"] == "InvalidOperationException")

    arn = f"arn:aws:shield::123456789012:protection/{pid}"
    sh(r, "TagResource", {"ResourceARN": arn, "Tags": [{"Key": "c", "Value": "d"}]})
    _check("tags", {t["Key"] for t in sh(r, "ListTagsForResource", {"ResourceARN": arn})[1]["Tags"]} == {"a", "c"})
    sh(r, "UntagResource", {"ResourceARN": arn, "TagKeys": ["a"]})
    _check("untag", [t["Key"] for t in sh(r, "ListTagsForResource", {"ResourceARN": arn})[1]["Tags"]] == ["c"])

    # groups
    _check("group all", sh(r, "CreateProtectionGroup", {"ProtectionGroupId": "all", "Aggregation": "SUM", "Pattern": "ALL"})[0] == 200)
    _check("group arbitrary needs members", sh(r, "CreateProtectionGroup", {"ProtectionGroupId": "a", "Aggregation": "MAX", "Pattern": "ARBITRARY"})[2]["x-amzn-errortype"] == "InvalidParameterException")
    sh(r, "CreateProtectionGroup", {"ProtectionGroupId": "web", "Aggregation": "MEAN", "Pattern": "ARBITRARY", "Members": [alb]})
    sh(r, "CreateProtectionGroup", {"ProtectionGroupId": "lbs", "Aggregation": "MEAN", "Pattern": "BY_RESOURCE_TYPE", "ResourceType": "APPLICATION_LOAD_BALANCER"})
    _check("list groups", [g["ProtectionGroupId"] for g in sh(r, "ListProtectionGroups")[1]["ProtectionGroups"]] == ["all", "web", "lbs"])
    _check("resources in group by type", sh(r, "ListResourcesInProtectionGroup", {"ProtectionGroupId": "lbs"})[1]["ResourceArns"] == [alb])
    _check("resources in group all", len(sh(r, "ListResourcesInProtectionGroup", {"ProtectionGroupId": "all"})[1]["ResourceArns"]) == 3)
    sh(r, "UpdateProtectionGroup", {"ProtectionGroupId": "web", "Aggregation": "SUM", "Pattern": "ARBITRARY", "Members": [alb, eip]})
    _check("update group", sh(r, "DescribeProtectionGroup", {"ProtectionGroupId": "web"})[1]["ProtectionGroup"]["Members"] == [alb, eip])
    _check("delete group", sh(r, "DeleteProtectionGroup", {"ProtectionGroupId": "all"})[0] == 200 and sh(r, "DescribeProtectionGroup", {"ProtectionGroupId": "all"})[2]["x-amzn-errortype"] == "ResourceNotFoundException")

    # attacks: honest empties
    _check("list attacks empty", sh(r, "ListAttacks")[1]["AttackSummaries"] == [])
    _check("describe attack unknown id is AccessDenied (the model has no not-found)", sh(r, "DescribeAttack", {"AttackId": "x"})[2]["x-amzn-errortype"] == "AccessDeniedException")
    st = sh(r, "DescribeAttackStatistics")[1]
    _check("attack statistics zero", st["DataItems"][0]["AttackCount"] == 0 and st["TimeRange"]["ToExclusive"] > st["TimeRange"]["FromInclusive"])

    # DRT + proactive engagement
    _check("drt empty", sh(r, "DescribeDRTAccess")[1] == {})
    _check("bad role", sh(r, "AssociateDRTRole", {"RoleArn": "nope"})[2]["x-amzn-errortype"] == "InvalidParameterException")
    _check("log bucket needs the DRT role", sh(r, "AssociateDRTLogBucket", {"LogBucket": "my-waf-logs"})[2]["x-amzn-errortype"] == "NoAssociatedRoleException")
    sh(r, "AssociateDRTRole", {"RoleArn": "arn:aws:iam::123456789012:role/AWSSRTAccess"})
    sh(r, "AssociateDRTLogBucket", {"LogBucket": "my-waf-logs"})
    _check("drt access", sh(r, "DescribeDRTAccess")[1] == {"RoleArn": "arn:aws:iam::123456789012:role/AWSSRTAccess", "LogBucketList": ["my-waf-logs"]})
    sh(r, "DisassociateDRTLogBucket", {"LogBucket": "my-waf-logs"})
    _check("proactive needs contacts", sh(r, "EnableProactiveEngagement")[2]["x-amzn-errortype"] == "InvalidOperationException")
    sh(r, "AssociateProactiveEngagementDetails", {"EmergencyContactList": [{"EmailAddress": "sec@example.com", "PhoneNumber": "+15555550100"}]})
    _check("contacts", sh(r, "DescribeEmergencyContactSettings")[1]["EmergencyContactList"][0]["EmailAddress"] == "sec@example.com")
    sh(r, "EnableProactiveEngagement")
    _check("proactive enabled", sh(r, "DescribeSubscription")[1]["Subscription"]["ProactiveEngagementStatus"] == "ENABLED")

    _check("delete protection", sh(r, "DeleteProtection", {"ProtectionId": pid})[0] == 200 and sh(r, "DescribeProtection", {"ProtectionId": pid})[2]["x-amzn-errortype"] == "ResourceNotFoundException")
    # commitment end: auto-renew disabled -> lapses
    sh(r, "VyomiAdvanceTime", {"Days": 366})
    _check("subscription lapsed", sh(r, "GetSubscriptionState")[1]["SubscriptionState"] == "INACTIVE")


if __name__ == "__main__":
    test_acm()
    test_shield()
    print("acm+shield: all ok")
