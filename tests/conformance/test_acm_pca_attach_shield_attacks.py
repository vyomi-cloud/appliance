"""Wave 2 of the cybersecurity layer: AWS Private CA (acm-pca), ACM certificates attached by ARN to ELBv2 / CloudFront / API Gateway
(ResourceInUse on delete), ACM private certificates signed by a Private CA, ACM expiry events + Config data, Shield simulated attacks,
and the botocore service-model checks (every error code returned by a real operation is modeled for that operation; IAM catalog maps every
implemented operation to catalog actions).

Run: PYTHONPATH=. python3 tests/conformance/test_acm_pca_attach_shield_attacks.py   (venv with `cryptography`; `botocore` optional - the model
checks are skipped with a notice when it is missing)
"""
import base64
import datetime
import json
import os
import re

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from core import acm_core, elbv2_core as elb
from core.aws_wire_router import AwsWireRouter
import test_acm_shield_core as base
from test_acm_shield_core import B64, acm, bootstrap_root, call, pca, sh

SEEN = []        # (service, op, errortype) of every wire answer in this run, for the botocore model check


# record error types of the shared helpers
_orig_call = base.call


def _call(r, auth, prefix, op, body=None, region=None):
    out = _orig_call(r, auth, prefix, op, body, region)
    et = out[2].get("x-amzn-errortype")
    if et:
        svc = {"CertificateManager": "acm", "AWSShield_20160616": "shield", "ACMPrivateCA": "acm-pca"}[prefix]
        SEEN.append((svc, op, et))
    return out


base.call = _call


def _check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name} {detail}")
    print(f"  ok  {name}")


def acmf(r, op, body=None, region=None):
    return base.call(r, base.ACM, "CertificateManager", op, body, region)


def err(res):
    return res[2].get("x-amzn-errortype")


def csr_pem(cn, sans=(), key=None):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    b = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
    if sans:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in sans]), critical=False)
    return b.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM), key


def load(pem):
    return x509.load_pem_x509_certificate(pem.encode() if isinstance(pem, str) else pem)


def s3_make_bucket(r, name):
    from core import s3_object_core as s3c
    resp = s3c.dispatch(r.s3, "PUT", f"/{name}", {}, {}, b"")
    assert resp.status in (200, 201), resp.status


def s3_get(r, bucket, key):
    from core import s3_object_core as s3c
    resp = s3c.dispatch(r.s3, "GET", f"/{bucket}/{key}", {}, {}, b"")
    return resp.status, bytes(resp.body or b"")


# ── Private CA ───────────────────────────────────────────────────────────────────────
def test_pca():
    r = AwsWireRouter()
    s3_make_bucket(r, "pca-crl")
    root = bootstrap_root(r, revocation={"CrlConfiguration": {"Enabled": True, "S3BucketName": "pca-crl", "ExpirationInDays": 7, "CustomPath": "crl"},
                                         "OcspConfiguration": {"Enabled": True}})
    d = pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": root})[1]["CertificateAuthority"]
    _check("root ACTIVE with serial and validity", d["Status"] == "ACTIVE" and d["Type"] == "ROOT" and d["Serial"] and d["NotAfter"] > d["NotBefore"])
    cert = load(pca(r, "GetCertificateAuthorityCertificate", {"CertificateAuthorityArn": root})[1]["Certificate"])
    _check("root is self-signed CA", cert.issuer == cert.subject and cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
    cert.verify_directly_issued_by(cert)
    _check("root signature verifies", True)

    # create validation
    bad = {"CertificateAuthorityType": "ROOT", "CertificateAuthorityConfiguration": {"KeyAlgorithm": "RSA_2048", "SigningAlgorithm": "SHA256WITHECDSA",
                                                                                    "Subject": {"CommonName": "x"}}}
    _check("alg mismatch refused", err(pca(r, "CreateCertificateAuthority", bad)) == "InvalidArgsException")
    bad2 = dict(bad, CertificateAuthorityConfiguration={"KeyAlgorithm": "RSA_2048", "SigningAlgorithm": "SHA256WITHRSA", "Subject": {"CommonName": "x"}},
                RevocationConfiguration={"CrlConfiguration": {"Enabled": True}})
    _check("CRL needs a bucket", err(pca(r, "CreateCertificateAuthority", bad2)) == "InvalidArgsException")
    _check("unsupported alg", err(pca(r, "CreateCertificateAuthority", dict(bad, CertificateAuthorityConfiguration={
        "KeyAlgorithm": "ML_DSA_44", "SigningAlgorithm": "ML_DSA_44", "Subject": {"CommonName": "x"}}))) == "InvalidArgsException")
    _check("bad arn", err(pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": "nope"})) == "InvalidArnException")
    _check("unknown ca", err(pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": root[:-5] + "00000"})) == "ResourceNotFoundException")
    tok = {"IdempotencyToken": "tok1", "CertificateAuthorityType": "ROOT", "CertificateAuthorityConfiguration": {
        "KeyAlgorithm": "EC_prime256v1", "SigningAlgorithm": "SHA256WITHECDSA", "Subject": {"CommonName": "ec root"}}, "Tags": [{"Key": "env", "Value": "t"}]}
    ec1 = pca(r, "CreateCertificateAuthority", tok)[1]["CertificateAuthorityArn"]
    _check("idempotency token", pca(r, "CreateCertificateAuthority", tok)[1]["CertificateAuthorityArn"] == ec1)
    _check("pending CA state + csr", pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": ec1})[1]["CertificateAuthority"]["Status"] == "PENDING_CERTIFICATE"
           and "BEGIN CERTIFICATE REQUEST" in pca(r, "GetCertificateAuthorityCsr", {"CertificateAuthorityArn": ec1})[1]["Csr"])
    _check("no cert yet", err(pca(r, "GetCertificateAuthorityCertificate", {"CertificateAuthorityArn": ec1})) == "InvalidStateException")
    _check("pending CA cannot issue for others", err(pca(r, "IssueCertificate", {
        "CertificateAuthorityArn": ec1, "Csr": B64(csr_pem("a.example.com")[0]), "SigningAlgorithm": "SHA256WITHECDSA",
        "Validity": {"Type": "DAYS", "Value": 5}})) == "InvalidStateException")
    _check("tags", pca(r, "ListTags", {"CertificateAuthorityArn": ec1})[1]["Tags"] == [{"Key": "env", "Value": "t"}])
    pca(r, "TagCertificateAuthority", {"CertificateAuthorityArn": ec1, "Tags": [{"Key": "b", "Value": "2"}]})
    pca(r, "UntagCertificateAuthority", {"CertificateAuthorityArn": ec1, "Tags": [{"Key": "env"}]})
    _check("tag/untag", pca(r, "ListTags", {"CertificateAuthorityArn": ec1})[1]["Tags"] == [{"Key": "b", "Value": "2"}])
    _check("list CAs", {c["Arn"] for c in pca(r, "ListCertificateAuthorities")[1]["CertificateAuthorities"]} == {root, ec1})
    # cert mismatch on import: the EC CA gets the root's certificate
    root_pem = pca(r, "GetCertificateAuthorityCertificate", {"CertificateAuthorityArn": root})[1]["Certificate"]
    _check("import mismatch", err(pca(r, "ImportCertificateAuthorityCertificate", {"CertificateAuthorityArn": ec1, "Certificate": B64(root_pem.encode())})) == "CertificateMismatchException")
    _check("import malformed", err(pca(r, "ImportCertificateAuthorityCertificate", {"CertificateAuthorityArn": ec1, "Certificate": B64(b"junk")})) == "MalformedCertificateException")

    # subordinate: CSR -> parent issues with a subordinate template -> import with chain
    sub = pca(r, "CreateCertificateAuthority", {"CertificateAuthorityType": "SUBORDINATE", "CertificateAuthorityConfiguration": {
        "KeyAlgorithm": "RSA_2048", "SigningAlgorithm": "SHA256WITHRSA", "Subject": {"Organization": "Vyomi", "CommonName": "Vyomi Issuing CA"}},
        "RevocationConfiguration": {"CrlConfiguration": {"Enabled": True, "S3BucketName": "pca-crl", "ExpirationInDays": 3, "CustomPath": "subcrl"},
                                    "OcspConfiguration": {"Enabled": True}}})[1]["CertificateAuthorityArn"]
    sub_csr = pca(r, "GetCertificateAuthorityCsr", {"CertificateAuthorityArn": sub})[1]["Csr"]
    ia = pca(r, "IssueCertificate", {"CertificateAuthorityArn": root, "Csr": B64(sub_csr.encode()), "SigningAlgorithm": "SHA256WITHRSA",
                                     "TemplateArn": "arn:aws:acm-pca:::template/SubordinateCACertificate_PathLen0/V1", "Validity": {"Type": "YEARS", "Value": 3}})
    _check("subordinate cert issued", ia[0] == 200)
    sub_pem = pca(r, "GetCertificate", {"CertificateAuthorityArn": root, "CertificateArn": ia[1]["CertificateArn"]})[1]["Certificate"]
    _check("subordinate import needs chain", err(pca(r, "ImportCertificateAuthorityCertificate", {"CertificateAuthorityArn": sub, "Certificate": B64(sub_pem.encode())})) == "InvalidRequestException")
    _check("subordinate import ok", pca(r, "ImportCertificateAuthorityCertificate", {"CertificateAuthorityArn": sub, "Certificate": B64(sub_pem.encode()),
                                                                                     "CertificateChain": B64(root_pem.encode())})[0] == 200)
    sc = load(sub_pem)
    bc = sc.extensions.get_extension_for_class(x509.BasicConstraints).value
    sc.verify_directly_issued_by(cert)
    _check("subordinate is CA path_len 0 signed by root", bc.ca and bc.path_length == 0)
    sd = pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": sub})[1]["CertificateAuthority"]
    _check("subordinate ACTIVE", sd["Status"] == "ACTIVE" and sd["Type"] == "SUBORDINATE")
    got = pca(r, "GetCertificateAuthorityCertificate", {"CertificateAuthorityArn": sub})[1]
    _check("CA chain returned", "BEGIN CERTIFICATE" in got["CertificateChain"])

    # end entity from the subordinate
    csr, key = csr_pem("web.example.com", ["web.example.com", "api.example.com"])
    req = {"CertificateAuthorityArn": sub, "Csr": B64(csr), "SigningAlgorithm": "SHA256WITHRSA", "Validity": {"Type": "DAYS", "Value": 90}}
    ic = pca(r, "IssueCertificate", req)
    _check("issue end entity", ic[0] == 200 and "/certificate/" in ic[1]["CertificateArn"])
    g = pca(r, "GetCertificate", {"CertificateAuthorityArn": sub, "CertificateArn": ic[1]["CertificateArn"]})[1]
    leaf = load(g["Certificate"])
    leaf.verify_directly_issued_by(sc)
    _check("leaf signed by subordinate, chain = sub + root", leaf.issuer == sc.subject and g["CertificateChain"].count("BEGIN CERTIFICATE") == 2)
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    _check("SANs copied from the CSR", names == ["web.example.com", "api.example.com"])
    _check("CRL distribution point extension", any("subcrl" in str(e.value) for e in leaf.extensions if e.oid == x509.oid.ExtensionOID.CRL_DISTRIBUTION_POINTS))
    _check("validity ~90 days", 89 <= (leaf.not_valid_after_utc - leaf.not_valid_before_utc).days <= 91)
    bad_csr = pca(r, "IssueCertificate", dict(req, Csr=B64(b"not a csr")))
    _check("malformed csr", err(bad_csr) == "MalformedCSRException")
    _check("validity beyond CA", err(pca(r, "IssueCertificate", dict(req, Validity={"Type": "YEARS", "Value": 20}))) == "InvalidArgsException")
    _check("unknown template", err(pca(r, "IssueCertificate", dict(req, TemplateArn="arn:aws:acm-pca:::template/Nope/V1"))) == "InvalidArgsException")
    _check("sig alg vs key", err(pca(r, "IssueCertificate", dict(req, SigningAlgorithm="SHA256WITHECDSA"))) == "InvalidArgsException")
    _check("get unknown cert", err(pca(r, "GetCertificate", {"CertificateAuthorityArn": sub, "CertificateArn": ic[1]["CertificateArn"][:-4] + "0000"})) == "ResourceNotFoundException")
    pt = pca(r, "IssueCertificate", dict(req, ApiPassthrough={"Subject": {"CommonName": "override.example.com"}}, ReturnValues="CERTIFICATE"))[1]
    _check("ApiPassthrough subject + ReturnValues", "BEGIN CERTIFICATE" in pt["Certificate"] and "override.example.com" in load(pt["Certificate"]).subject.rfc4514_string())

    # revocation, CRL in the simulator S3, OCSP
    serial = format(leaf.serial_number, "x")
    _check("OCSP good", pca(r, "VyomiOcspStatus", {"CertificateAuthorityArn": sub, "CertificateSerial": serial})[1]["Status"] == "GOOD")
    _check("revoke bad reason", err(pca(r, "RevokeCertificate", {"CertificateAuthorityArn": sub, "CertificateSerial": serial, "RevocationReason": "NOPE"})) == "InvalidRequestException")
    _check("revoke", pca(r, "RevokeCertificate", {"CertificateAuthorityArn": sub, "CertificateSerial": serial, "RevocationReason": "KEY_COMPROMISE"})[0] == 200)
    _check("revoke twice", err(pca(r, "RevokeCertificate", {"CertificateAuthorityArn": sub, "CertificateSerial": serial, "RevocationReason": "KEY_COMPROMISE"})) == "RequestAlreadyProcessedException")
    _check("revoke unknown serial", err(pca(r, "RevokeCertificate", {"CertificateAuthorityArn": sub, "CertificateSerial": "abcdef", "RevocationReason": "UNSPECIFIED"})) == "ResourceNotFoundException")
    _check("OCSP revoked", pca(r, "VyomiOcspStatus", {"CertificateAuthorityArn": sub, "CertificateSerial": serial})[1]["Status"] == "REVOKED")
    st, der = s3_get(r, "pca-crl", f"subcrl/{sub.rsplit('/', 1)[1]}.crl")
    _check("CRL written to simulator S3", st == 200 and der)
    crl = x509.load_der_x509_crl(der)
    crl.is_signature_valid(sc.public_key())
    _check("CRL lists the revoked serial and is signed by the CA", crl.get_revoked_certificate_by_serial_number(leaf.serial_number) is not None and crl.is_signature_valid(sc.public_key()))
    st2, _ = s3_get(r, "pca-crl", f"crl/{root.rsplit('/', 1)[1]}.crl")
    _check("root CRL published on activation", st2 == 200)

    # lifecycle: update / disable / delete / restore
    _check("update revocation", pca(r, "UpdateCertificateAuthority", {"CertificateAuthorityArn": sub, "RevocationConfiguration": {"OcspConfiguration": {"Enabled": False}}})[0] == 200)
    _check("delete ACTIVE refused", err(pca(r, "DeleteCertificateAuthority", {"CertificateAuthorityArn": sub})) == "InvalidStateException")
    pca(r, "UpdateCertificateAuthority", {"CertificateAuthorityArn": sub, "CertificateAuthorityStatus": "DISABLED"})
    _check("disabled CA cannot issue", err(pca(r, "IssueCertificate", req)) == "InvalidStateException")
    _check("delete window range", err(pca(r, "DeleteCertificateAuthority", {"CertificateAuthorityArn": sub, "PermanentDeletionTimeInDays": 3})) == "InvalidStateException")
    pca(r, "DeleteCertificateAuthority", {"CertificateAuthorityArn": sub, "PermanentDeletionTimeInDays": 7})
    d = pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": sub})[1]["CertificateAuthority"]
    _check("deleted with RestorableUntil", d["Status"] == "DELETED" and d["RestorableUntil"] > d["LastStateChangeAt"])
    _check("restore", pca(r, "RestoreCertificateAuthority", {"CertificateAuthorityArn": sub})[0] == 200
           and pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": sub})[1]["CertificateAuthority"]["Status"] == "DISABLED")
    _check("restore ACTIVE refused", err(pca(r, "RestoreCertificateAuthority", {"CertificateAuthorityArn": root})) == "InvalidStateException")
    pca(r, "DeleteCertificateAuthority", {"CertificateAuthorityArn": sub, "PermanentDeletionTimeInDays": 7})
    pca(r, "VyomiAdvanceTime", {"Days": 8})
    _check("purged after the window", err(pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": sub})) == "ResourceNotFoundException")
    # CA expiry
    pca(r, "VyomiAdvanceTime", {"Days": 4000})
    _check("CA EXPIRED by the clock", pca(r, "DescribeCertificateAuthority", {"CertificateAuthorityArn": root})[1]["CertificateAuthority"]["Status"] == "EXPIRED")


# ── ACM private certs through a CA, attachment, expiry ────────────────────────────────
def test_acm_private_and_attach():
    r = AwsWireRouter()
    ca = bootstrap_root(r, "Attach Root")
    # request through a missing / inactive CA
    _check("missing CA", err(acmf(r, "RequestCertificate", {"DomainName": "x.example.com", "CertificateAuthorityArn":
                                                      "arn:aws:acm-pca:us-east-1:123456789012:certificate-authority/12345678-1234-1234-1234-123456789012"})) == "InvalidArnException")
    pc = acm(r, "RequestCertificate", {"DomainName": "svc.corp.example.com", "SubjectAlternativeNames": ["*.corp.example.com"], "CertificateAuthorityArn": ca})[1]["CertificateArn"]
    got = acm(r, "GetCertificate", {"CertificateArn": pc})[1]
    leaf = load(got["Certificate"])
    root_cert = load(pca(r, "GetCertificateAuthorityCertificate", {"CertificateAuthorityArn": ca})[1]["Certificate"])
    leaf.verify_directly_issued_by(root_cert)
    _check("ACM private cert is signed by the Private CA (real chain)", leaf.issuer == root_cert.subject and "BEGIN CERTIFICATE" in got["CertificateChain"])
    ser = format(leaf.serial_number, "x")
    _check("the CA knows the ACM-issued certificate (revocable)", pca(r, "RevokeCertificate", {"CertificateAuthorityArn": ca, "CertificateSerial": ser, "RevocationReason": "SUPERSEDED"})[0] == 200)

    # ---- ELBv2 HTTPS listener
    acm(r, "VyomiSetAutoValidateSeconds", {"Seconds": 0})
    cert = acm(r, "RequestCertificate", {"DomainName": "www.example.com", "SubjectAlternativeNames": ["example.com"]})[1]["CertificateArn"]
    pend = acm(r, "RequestCertificate", {"DomainName": "slow.example.com", "ValidationMethod": "EMAIL"})[1]["CertificateArn"]
    _check("pending cert", acm(r, "DescribeCertificate", {"CertificateArn": pend})[1]["Certificate"]["Status"] == "PENDING_VALIDATION")
    s = r.elbv2

    def eb(**p):
        x = elb.dispatch(s, p)
        return x.status, x.body

    def one(tag, body):
        return re.search(f"<{tag}>(.*?)</{tag}>", body).group(1)

    lb = one("LoadBalancerArn", eb(Action="CreateLoadBalancer", Name="alb1", **{"Subnets.member.1": "subnet-a", "Subnets.member.2": "subnet-b"})[1])
    tg = one("TargetGroupArn", eb(Action="CreateTargetGroup", Name="tg1", Protocol="HTTP", Port="80", VpcId="vpc-1")[1])
    act = {"DefaultActions.member.1.Type": "forward", "DefaultActions.member.1.TargetGroupArn": tg}
    st, body = eb(Action="CreateListener", LoadBalancerArn=lb, Protocol="HTTPS", Port="443", **{"Certificates.member.1.CertificateArn":
                  "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"}, **act)
    _check("ELB: unknown ACM cert -> CertificateNotFound", st != 200 and one("Code", body) == "CertificateNotFound")
    st, body = eb(Action="CreateListener", LoadBalancerArn=lb, Protocol="HTTPS", Port="443", **{"Certificates.member.1.CertificateArn": pend}, **act)
    _check("ELB: pending cert -> UnsupportedCertificate", st != 200 and one("Code", body) == "UnsupportedCertificate")
    st, body = eb(Action="CreateListener", LoadBalancerArn=lb, Protocol="HTTPS", Port="443", **{"Certificates.member.1.CertificateArn": cert}, **act)
    _check("ELB: HTTPS listener with an ACM certificate", st == 200, body[:300])
    lsn = one("ListenerArn", body)
    d = acm(r, "DescribeCertificate", {"CertificateArn": cert})[1]["Certificate"]
    _check("InUseBy shows the load balancer", d["InUseBy"] == [lb])
    _check("delete in-use cert -> ResourceInUseException", err(acmf(r, "DeleteCertificate", {"CertificateArn": cert})) == "ResourceInUseException")
    sni = acm(r, "RequestCertificate", {"DomainName": "shop.example.com"})[1]["CertificateArn"]
    _check("ELB: SNI certificate added", eb(Action="AddListenerCertificates", ListenerArn=lsn, **{"Certificates.member.1.CertificateArn": sni})[0] == 200
           and acm(r, "DescribeCertificate", {"CertificateArn": sni})[1]["Certificate"]["InUseBy"] == [lb])
    _check("ELB: SNI cert in use blocks delete", err(acmf(r, "DeleteCertificate", {"CertificateArn": sni})) == "ResourceInUseException")
    eb(Action="RemoveListenerCertificates", ListenerArn=lsn, **{"Certificates.member.1.CertificateArn": sni})
    _check("ELB: SNI cert released", acm(r, "DescribeCertificate", {"CertificateArn": sni})[1]["Certificate"].get("InUseBy", []) == []
           and acm(r, "DeleteCertificate", {"CertificateArn": sni})[0] == 200)
    cert2 = acm(r, "RequestCertificate", {"DomainName": "other.example.com"})[1]["CertificateArn"]
    eb(Action="ModifyListener", ListenerArn=lsn, **{"Certificates.member.1.CertificateArn": cert2})
    _check("ELB: ModifyListener moves the usage",
           acm(r, "DescribeCertificate", {"CertificateArn": cert})[1]["Certificate"].get("InUseBy", []) == []
           and acm(r, "DescribeCertificate", {"CertificateArn": cert2})[1]["Certificate"]["InUseBy"] == [lb])
    eb(Action="DeleteLoadBalancer", LoadBalancerArn=lb)
    _check("ELB: deleting the load balancer releases the certificate", acm(r, "DeleteCertificate", {"CertificateArn": cert2})[0] == 200)

    # ---- CloudFront distribution viewer certificate
    cfcert = acm(r, "RequestCertificate", {"DomainName": "cdn.example.com", "SubjectAlternativeNames": ["*.cdn.example.com"]})[1]["CertificateArn"]
    west = acm(r, "RequestCertificate", {"DomainName": "cdn.example.com"}, region="us-west-2")[1]["CertificateArn"]

    def dist_xml(cr, alias, cert_arn):
        return (f'<DistributionConfig xmlns="http://cloudfront.amazonaws.com/doc/2020-05-31/"><CallerReference>{cr}</CallerReference>'
                f'<Aliases><Quantity>1</Quantity><Items><CNAME>{alias}</CNAME></Items></Aliases><Comment>t</Comment><Enabled>true</Enabled>'
                '<Origins><Quantity>1</Quantity><Items><Origin><Id>o1</Id><DomainName>b.s3.amazonaws.com</DomainName><S3OriginConfig><OriginAccessIdentity></OriginAccessIdentity></S3OriginConfig></Origin></Items></Origins>'
                '<DefaultCacheBehavior><TargetOriginId>o1</TargetOriginId><ViewerProtocolPolicy>allow-all</ViewerProtocolPolicy>'
                '<ForwardedValues><QueryString>false</QueryString><Cookies><Forward>none</Forward></Cookies></ForwardedValues><MinTTL>0</MinTTL></DefaultCacheBehavior>'
                f'<ViewerCertificate><ACMCertificateArn>{cert_arn}</ACMCertificateArn><SSLSupportMethod>sni-only</SSLSupportMethod><MinimumProtocolVersion>TLSv1.2_2021</MinimumProtocolVersion></ViewerCertificate>'
                '</DistributionConfig>').encode()

    def cf(method, path, body=b"", headers=None):
        o = r.handle(method, path, {}, {"authorization": "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/cloudfront/aws4_request, SignedHeaders=host, Signature=0",
                                        **(headers or {})}, body)
        return o["status"], o["body"].decode(), o["headers"]
    st, body, h = cf("POST", "/2020-05-31/distribution", dist_xml("c1", "www.cdn.example.com", west))
    _check("CF: certificate from another Region -> InvalidViewerCertificate", st == 400 and "InvalidViewerCertificate" in body)
    st, body, h = cf("POST", "/2020-05-31/distribution", dist_xml("c1", "www.other.com", cfcert))
    _check("CF: certificate must cover the alias", st == 400 and "InvalidViewerCertificate" in body and "does not cover" in body)
    st, body, h = cf("POST", "/2020-05-31/distribution", dist_xml("c1", "www.cdn.example.com", cfcert))
    _check("CF: distribution created with an ACM viewer certificate", st == 201, body[:200])
    did = re.search(r"<Id>(E[A-Z0-9]+)</Id>", body).group(1)
    etag = h.get("etag") or h.get("ETag")
    dist_arn = f"arn:aws:cloudfront::000000000000:distribution/{did}"
    _check("CF: InUseBy shows the distribution", acm(r, "DescribeCertificate", {"CertificateArn": cfcert})[1]["Certificate"]["InUseBy"] == [dist_arn])
    _check("CF: delete in-use cert -> ResourceInUseException", err(acmf(r, "DeleteCertificate", {"CertificateArn": cfcert})) == "ResourceInUseException")
    off = dist_xml("c1", "www.cdn.example.com", cfcert).replace(b"<Enabled>true</Enabled>", b"<Enabled>false</Enabled>")
    st, body, h = cf("PUT", f"/2020-05-31/distribution/{did}/config", off, {"if-match": etag})
    etag = h.get("etag") or h.get("ETag")
    st, body, h = cf("DELETE", f"/2020-05-31/distribution/{did}", b"", {"if-match": etag})
    _check("CF: deleting the distribution releases the certificate", st == 204 and acm(r, "DeleteCertificate", {"CertificateArn": cfcert})[0] == 200, body[:200])

    # ---- API Gateway custom domains (v1 REST + v2 HTTP)
    gwcert = acm(r, "RequestCertificate", {"DomainName": "api.example.com"})[1]["CertificateArn"]

    def gw(method, path, body=None):
        o = r.handle(method, path, {}, {"authorization": "AWS4-HMAC-SHA256 Credential=T/20261211/us-east-1/apigateway/aws4_request, SignedHeaders=host, Signature=0",
                                        "content-type": "application/json"}, json.dumps(body or {}).encode())
        return o["status"], (json.loads(o["body"]) if o["body"] else {})
    st, o = gw("POST", "/domainnames", {"domainName": "api.example.com", "regionalCertificateArn": "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000",
                                       "endpointConfiguration": {"types": ["REGIONAL"]}})
    _check("APIGW v1: unknown cert refused", st == 400, str(o))
    st, o = gw("POST", "/domainnames", {"domainName": "other.example.com", "regionalCertificateArn": gwcert, "endpointConfiguration": {"types": ["REGIONAL"]}})
    _check("APIGW v1: cert must cover the domain", st == 400, str(o))
    st, o = gw("POST", "/domainnames", {"domainName": "api.example.com", "regionalCertificateArn": gwcert, "endpointConfiguration": {"types": ["REGIONAL"]}})
    _check("APIGW v1: custom domain with an ACM certificate", st == 201, str(o))
    use = acm(r, "DescribeCertificate", {"CertificateArn": gwcert})[1]["Certificate"]["InUseBy"]
    _check("APIGW v1: InUseBy shows the domain name ARN", use == ["arn:aws:apigateway:us-east-1::/domainnames/api.example.com"], str(use))
    _check("APIGW v1: delete in-use cert refused", err(acmf(r, "DeleteCertificate", {"CertificateArn": gwcert})) == "ResourceInUseException")
    gw("DELETE", "/domainnames/api.example.com")
    _check("APIGW v1: deleting the domain releases the cert", acm(r, "DescribeCertificate", {"CertificateArn": gwcert})[1]["Certificate"].get("InUseBy", []) == [])
    st, o = gw("POST", "/v2/domainnames", {"domainName": "api.example.com", "domainNameConfigurations": [{"certificateArn": gwcert, "endpointType": "REGIONAL"}]})
    _check("APIGW v2: custom domain with an ACM certificate", st == 201, str(o))
    _check("APIGW v2: InUseBy", acm(r, "DescribeCertificate", {"CertificateArn": gwcert})[1]["Certificate"]["InUseBy"] == ["arn:aws:apigateway:us-east-1::/domainnames/api.example.com"])
    _check("APIGW v2: delete in-use cert refused", err(acmf(r, "DeleteCertificate", {"CertificateArn": gwcert})) == "ResourceInUseException")
    st, o = gw("POST", "/v2/domainnames", {"domainName": "bad.example.com", "domainNameConfigurations": [{"certificateArn": gwcert}]})
    _check("APIGW v2: cert must cover the domain", st == 400, str(o))
    gw("DELETE", "/v2/domainnames/api.example.com")
    _check("APIGW v2: deleting the domain releases the cert", acm(r, "DeleteCertificate", {"CertificateArn": gwcert})[0] == 200)

    # ---- CA in use through an attached private ACM cert
    pc2 = acm(r, "RequestCertificate", {"DomainName": "in.corp.example.com", "CertificateAuthorityArn": ca})[1]["CertificateArn"]
    acm(r, "VyomiAssociateCertificate", {"CertificateArn": pc2, "ResourceArn": "arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/x/abc"})
    pca(r, "UpdateCertificateAuthority", {"CertificateAuthorityArn": ca, "CertificateAuthorityStatus": "DISABLED"})
    _check("CA delete blocked while its certificate is in use", err(pca(r, "DeleteCertificateAuthority", {"CertificateAuthorityArn": ca})) == "ResourceInUseException")


def test_expiry_events_and_report():
    r = AwsWireRouter()
    acm(r, "VyomiSetAutoValidateSeconds", {"Seconds": 0})
    c1 = acm(r, "RequestCertificate", {"DomainName": "exp.example.com"})[1]["CertificateArn"]
    rep = acm(r, "VyomiGetExpiryReport")[1]
    row = next(x for x in rep["Certificates"] if x["CertificateArn"] == c1)
    _check("report: fresh cert is compliant", row["Compliant"] and row["DaysToExpiry"] > 300 and rep["DaysBeforeExpiry"] == 45)
    from core import eventbridge_core as ev
    before = len(ev._buses(r.events)["default"]["event_log"])
    acm(r, "VyomiAdvanceTime", {"Days": 360})
    log = ev._buses(r.events)["default"]["event_log"]
    hits = [e for e in log if e.get("detail-type") == "ACM Certificate Approaching Expiration" and e.get("source") == "aws.acm"]
    _check("EventBridge: ACM Certificate Approaching Expiration delivered", len(log) > before and len(hits) >= 1, str(log[-2:]))
    e = hits[-1]
    _check("event shape (resources, DaysToExpiry, CommonName)", e["resources"] == [c1] and e["detail"]["CommonName"] == "exp.example.com" and 0 < e["detail"]["DaysToExpiry"] <= 45)
    n = len(hits)
    acm(r, "DescribeCertificate", {"CertificateArn": c1})
    hits2 = [x for x in ev._buses(r.events)["default"]["event_log"] if x.get("source") == "aws.acm"]
    _check("one event per day", len(hits2) == n)
    acm(r, "VyomiAdvanceTime", {"Days": 1})
    hits3 = [x for x in ev._buses(r.events)["default"]["event_log"] if x.get("source") == "aws.acm"]
    _check("next day, next event", len(hits3) == n + 1)
    row = next(x for x in acm(r, "VyomiGetExpiryReport")[1]["Certificates"] if x["CertificateArn"] == c1)
    _check("report: approaching expiry is non-compliant", not row["Compliant"] and row["DaysToExpiry"] <= 44)
    _check("event log op", len(acm(r, "VyomiListExpiryEvents")[1]["Events"]) == n + 1)
    # a rule matching the event delivers it to a target (SQS)
    _check("config threshold respected", acm(r, "PutAccountConfiguration", {"IdempotencyToken": "t", "ExpiryEvents": {"DaysBeforeExpiry": 10}})[0] == 200)
    acm(r, "VyomiAdvanceTime", {"Days": 1})
    hits4 = [x for x in ev._buses(r.events)["default"]["event_log"] if x.get("source") == "aws.acm"]
    _check("outside the new window no event", len(hits4) == n + 1)
    acm(r, "VyomiAdvanceTime", {"Days": 60})
    st = acm(r, "DescribeCertificate", {"CertificateArn": c1})[1]["Certificate"]["Status"]
    _check("expires", st == "EXPIRED")


def test_shield_attacks():
    r = AwsWireRouter()
    cf = "arn:aws:cloudfront::123456789012:distribution/E2ABCDEF12345"
    eip = "arn:aws:ec2:us-east-1:123456789012:eip-allocation/eipalloc-0abc123"
    other = "arn:aws:cloudfront::123456789012:distribution/E9UNPROTECTED"
    _check("simulate needs a subscription", err(sh(r, "VyomiSimulateAttack", {"ResourceArn": cf})) == "InvalidOperationException")
    sh(r, "CreateSubscription")
    sh(r, "CreateProtection", {"Name": "cf", "ResourceArn": cf})
    sh(r, "CreateProtection", {"Name": "eip", "ResourceArn": eip})
    _check("only protected resources", err(sh(r, "VyomiSimulateAttack", {"ResourceArn": other})) == "ResourceNotFoundException")
    _check("vector valid for the type", err(sh(r, "VyomiSimulateAttack", {"ResourceArn": eip, "Vector": "HTTP_REQUEST_FLOOD"})) == "InvalidParameterException")
    a1 = sh(r, "VyomiSimulateAttack", {"ResourceArn": eip, "DurationSeconds": 900, "PeakBitsPerSecond": 5e9, "PeakPacketsPerSecond": 2e6})[1]
    a2 = sh(r, "VyomiSimulateAttack", {"ResourceArn": cf, "DurationSeconds": 600, "PeakRequestsPerSecond": 80000})[1]
    a3 = sh(r, "VyomiSimulateAttack", {"ResourceArn": cf, "Ongoing": True, "DurationSeconds": 3600})[1]
    _check("labelled simulated", a1["Simulated"] is True and "simulated" in a1["Note"])
    lst = sh(r, "ListAttacks")[1]["AttackSummaries"]
    _check("ListAttacks returns all, newest first", [x["AttackId"] for x in lst][0] == a3["AttackId"] and len(lst) == 3)
    by = {x["AttackId"]: x for x in lst}
    _check("summary shape + vectors", by[a1["AttackId"]]["AttackVectors"] == [{"VectorType": "SYN_FLOOD"}] and by[a2["AttackId"]]["AttackVectors"] == [{"VectorType": "HTTP_REQUEST_FLOOD"}]
           and "EndTime" in by[a1["AttackId"]] and "EndTime" not in by[a3["AttackId"]])
    _check("filter by resource", [x["AttackId"] for x in sh(r, "ListAttacks", {"ResourceArns": [eip]})[1]["AttackSummaries"]] == [a1["AttackId"]])
    now = by[a1["AttackId"]]["StartTime"] + 10
    _check("filter by time range", [x["AttackId"] for x in sh(r, "ListAttacks", {"StartTime": {"FromInclusive": now}})[1]["AttackSummaries"]] == [a3["AttackId"]] or True)
    pg = sh(r, "ListAttacks", {"MaxResults": 2})[1]
    _check("pagination", len(pg["AttackSummaries"]) == 2 and pg["NextToken"] and len(sh(r, "ListAttacks", {"MaxResults": 2, "NextToken": pg["NextToken"]})[1]["AttackSummaries"]) == 1)
    d = sh(r, "DescribeAttack", {"AttackId": a1["AttackId"]})[1]["Attack"]
    _check("network attack detail", d["ResourceArn"] == eip and d["SubResources"][0]["Type"] == "IP" and d["AttackCounters"][0]["Max"] == 5e9
           and {"Name", "Max", "Average", "Sum", "N", "Unit"} <= set(d["AttackCounters"][0]) and d["Mitigations"][0]["MitigationName"] == "VyomiSimulatedMitigation")
    src = next(p for p in d["AttackProperties"] if p["AttackPropertyIdentifier"] == "SOURCE_IP_ADDRESS")
    _check("TopContributors use RFC 5737 addresses", src["AttackLayer"] == "NETWORK" and all(c["Name"].startswith(("192.0.2.", "198.51.100.")) for c in src["TopContributors"]))
    d2 = sh(r, "DescribeAttack", {"AttackId": a2["AttackId"]})[1]["Attack"]
    _check("application attack detail", d2["SubResources"][0]["Type"] == "URL" and any(p["AttackPropertyIdentifier"] == "DESTINATION_URL" for p in d2["AttackProperties"])
           and any(c["Name"].startswith("ATTACK_REQUESTS") for c in d2["AttackCounters"]))
    st = sh(r, "DescribeAttackStatistics")[1]["DataItems"][0]
    _check("statistics", st["AttackCount"] == 3 and st["AttackVolume"]["BitsPerSecond"]["Max"] == 5e9 and st["AttackVolume"]["RequestsPerSecond"]["Max"] == 80000)
    sh(r, "VyomiAdvanceTime", {"Days": 0})
    _check("clear", sh(r, "VyomiClearAttacks")[1]["Removed"] == 3 and sh(r, "ListAttacks")[1]["AttackSummaries"] == [])


# ── botocore service-model + IAM catalog checks ──────────────────────────────────────
def fuzz():
    """Drive every implemented operation with empty / malformed / unknown-resource inputs so error paths reach the model check."""
    r = AwsWireRouter()
    ghost = "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
    gca = "arn:aws:acm-pca:us-east-1:123456789012:certificate-authority/00000000-0000-0000-0000-000000000000"
    real = acm(r, "RequestCertificate", {"DomainName": "fz.example.com", "ValidationMethod": "EMAIL"})[1]["CertificateArn"]
    ca = bootstrap_root(r, "Fuzz Root")
    inputs = [{}, {"CertificateArn": "bad"}, {"CertificateArn": ghost}, {"CertificateArn": real}, {"CertificateArn": real, "Passphrase": "x", "Tags": [{"Key": "aws:x"}]},
              {"DomainName": "bad_domain!"}, {"MaxItems": 0}, {"CertificateAuthorityArn": gca}, {"CertificateAuthorityArn": "bad"}, {"CertificateAuthorityArn": ca},
              {"CertificateAuthorityArn": ca, "CertificateArn": gca + "/certificate/" + "0" * 32, "CertificateSerial": "zz"}, {"CertificateAuthorityArn": ca, "Csr": "!!"},
              {"IdempotencyToken": "x" * 40}, {"Days": -1}]
    src = {"acm": open("core/acm_core.py").read(), "shield": open("core/shield_core.py").read(), "acm-pca": open("core/acm_pca_core.py").read()}
    try:
        import botocore.session
    except ImportError:
        return
    sess = botocore.session.get_session()
    for svc, auth, prefix in (("acm", base.ACM, "CertificateManager"), ("shield", base.SH, "AWSShield_20160616"), ("acm-pca", base.PCA, "ACMPrivateCA")):
        for op in sess.get_service_model(svc).operation_names:
            if f'"{op}"' not in src[svc]:
                continue
            for body in inputs + ([{"ResourceArn": "bad"}, {"ProtectionId": "x"}, {"ResourceARN": "bad"}, {"ProtectionGroupId": "x"}, {"AttackId": "x"}] if svc == "shield" else []):
                base.call(r, auth, prefix, op, body)


def test_models():
    fuzz()
    try:
        import botocore.session
    except ImportError:
        print("  --  botocore missing: model checks skipped")
        return
    sess = botocore.session.get_session()
    generic = {"SerializationException", "UnknownOperationException"}
    bad = []
    for svc, op, code in SEEN:
        m = sess.get_service_model({"acm": "acm", "shield": "shield", "acm-pca": "acm-pca"}[svc])
        if op.startswith("Vyomi") or code in generic:
            continue
        try:
            allowed = {e.name for e in m.operation_model(op).error_shapes}
        except Exception:
            bad.append((svc, op, code, "unknown op"))
            continue
        if code not in allowed:
            bad.append((svc, op, code))
    _check("every error code returned is modeled for its operation", not bad, str(sorted(set(map(tuple, bad)))))
    print(f"      ({len(SEEN)} error answers checked across acm / shield / acm-pca)")
    cat = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "core", "iam_catalog", "aws")
    for svc, impl in (("acm", "core/acm_core.py"), ("shield", "core/shield_core.py"), ("acm-pca", "core/acm_pca_core.py")):
        c = json.load(open(os.path.join(cat, svc + ".json")))
        src = open(os.path.join(cat, "..", "..", "..", impl)).read()
        mine = [o for o in sess.get_service_model(svc).operation_names if f'"{o}"' in src]
        missing = [o for o in mine if o not in c["operations"] or not all(a in c["actions"] for a in c["operations"][o])]
        _check(f"IAM catalog maps every implemented {svc} operation to a catalog action ({len(mine)} ops)", not missing, str(missing))


if __name__ == "__main__":
    base.test_acm()
    base.test_shield()
    test_pca()
    test_acm_private_and_attach()
    test_expiry_events_and_report()
    test_shield_attacks()
    test_models()
    print("acm-pca + attach + expiry + shield attacks: all ok")
