# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Private Certificate Authority (JSON 1.1, X-Amz-Target ``ACMPrivateCA.*``, SigV4 signing name ``acm-pca``) - substrate-independent.

State lives in ``store.account["acm_pca"]`` of the S3 ObjectStore (persisted with the buckets, carried by Nano's generic store snapshot).
Needs the python ``cryptography`` package (real keys, CSRs, X.509, CRLs); without it every operation answers RequestFailedException.

What is real here
  * CreateCertificateAuthority (ROOT or SUBORDINATE; RSA 2048/3072/4096, EC P-256/384/521; signing algorithm must match the key; subject,
    CRL/OCSP revocation configuration, tags, idempotency token, usage mode) generates a real private key and parks the CA in
    PENDING_CERTIFICATE. GetCertificateAuthorityCsr returns a real PKCS#10 CSR signed by that key.
  * Bootstrap exactly like AWS: a ROOT CA is activated by IssueCertificate (CA's own ARN, template RootCACertificate/V1, its own CSR) and
    ImportCertificateAuthorityCertificate; a SUBORDINATE CA gets its certificate from a parent CA (IssueCertificate with the parent ARN
    and SubordinateCACertificate_PathLenN/V1) and imports it with the chain. Import checks the certificate's public key against the CA key
    (CertificateMismatchException) and parses PEM (MalformedCertificateException). The CA becomes ACTIVE with Serial/NotBefore/NotAfter.
  * IssueCertificate (CSR parsed, MalformedCSRException; templates EndEntityCertificate/V1, EndEntityClientAuthCertificate/V1,
    EndEntityServerAuthCertificate/V1, CodeSigningCertificate/V1, OCSPSigningCertificate/V1, SubordinateCACertificate_PathLen0..3/V1,
    RootCACertificate/V1 and the *_CSRPassthrough variants; validity DAYS/MONTHS/YEARS/ABSOLUTE/END_DATE, capped by the CA's own validity;
    ApiPassthrough subject/SANs), GetCertificate (+ chain), RevokeCertificate (reason enum, RequestAlreadyProcessedException, unknown
    serial ResourceNotFoundException). Revocation regenerates a real X.509 CRL; with CrlConfiguration.Enabled the CRL is written to the
    configured bucket of the simulator's own S3 at ``crl/<ca-id>.crl`` (CustomPath honoured). OCSP is configuration only; the Vyomi-only
    VyomiOcspStatus op answers good/revoked for a serial.
  * UpdateCertificateAuthority (revocation config, ACTIVE <-> DISABLED), Delete (needs DISABLED/PENDING_CERTIFICATE, 7-30 day restore
    window, ResourceInUseException while an ACM certificate it issued is attached to a service), RestoreCertificateAuthority, List, tags.
  * ACM RequestCertificate with CertificateAuthorityArn is signed by the CA through ``issue_for_acm``; the certificate shows up in
    GetCertificate / RevokeCertificate here.

Honest limits: no HSM/FIPS (KeyStorageSecurityStandard is recorded only), no audit reports, replicas, policies/permissions (RAM) or ML-DSA/SM2
algorithms (InvalidArgsException). CRL publication is immediate, not on AWS's schedule. DeleteCertificateAuthority restore returns the CA
to DISABLED (or PENDING_CERTIFICATE when no certificate was installed) - the former state is not tracked. NO fastapi/boto3.
"""
from __future__ import annotations

import base64
import datetime
import json
import re
import time
import uuid

_ACCOUNT = "123456789012"
_DAY = 86400
_ARN_RE = re.compile(r"^arn:aws:acm-pca:([a-z0-9-]+):(\d{12}):certificate-authority/([0-9a-f-]{36})$")
_CERT_ARN_RE = re.compile(r"^arn:aws:acm-pca:([a-z0-9-]+):(\d{12}):certificate-authority/([0-9a-f-]{36})/certificate/([0-9a-f]{32})$")
_KEY_ALGS = {"RSA_2048", "RSA_3072", "RSA_4096", "EC_prime256v1", "EC_secp384r1", "EC_secp521r1"}
_SIG_ALGS = {"SHA256WITHECDSA", "SHA384WITHECDSA", "SHA512WITHECDSA", "SHA256WITHRSA", "SHA384WITHRSA", "SHA512WITHRSA",
             "SHA256WITHRSA_PSS", "SHA384WITHRSA_PSS", "SHA512WITHRSA_PSS"}
_UNSUPPORTED_ALGS = {"ML_DSA_44", "ML_DSA_65", "ML_DSA_87", "SM2", "SM3WITHSM2"}
_REASONS = {"UNSPECIFIED", "KEY_COMPROMISE", "CERTIFICATE_AUTHORITY_COMPROMISE", "AFFILIATION_CHANGED", "SUPERSEDED",
            "CESSATION_OF_OPERATION", "PRIVILEGE_WITHDRAWN", "A_A_COMPROMISE"}
_TEMPLATE_RE = re.compile(r"^arn:aws:acm-pca:::template/([A-Za-z0-9_]+)/V1$")
_TEMPLATES = {"EndEntityCertificate", "EndEntityClientAuthCertificate", "EndEntityServerAuthCertificate", "CodeSigningCertificate",
              "OCSPSigningCertificate", "RootCACertificate", "SubordinateCACertificate_PathLen0", "SubordinateCACertificate_PathLen1",
              "SubordinateCACertificate_PathLen2", "SubordinateCACertificate_PathLen3", "BlankEndEntityCertificate_CriticalBasicConstraints_CSRPassthrough",
              "BlankEndEntityCertificate_CSRPassthrough", "BlankSubordinateCACertificate_PathLen0_CSRPassthrough",
              "BlankSubordinateCACertificate_PathLen1_CSRPassthrough", "BlankSubordinateCACertificate_PathLen2_CSRPassthrough",
              "BlankSubordinateCACertificate_PathLen3_CSRPassthrough", "EndEntityCertificate_CSRPassthrough", "CodeSigningCertificate_CSRPassthrough",
              "OCSPSigningCertificate_CSRPassthrough"}
_MAX_TAGS = 50
_MAX_CAS = 200


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _json(doc):
    return {"status": 200, "headers": {"content-type": "application/x-amz-json-1.1", "x-amzn-requestid": "vyomi-acm-pca"}, "body": json.dumps(doc).encode()}


def _fail(code, msg, status=400):
    return {"status": status, "headers": {"content-type": "application/x-amz-json-1.1", "x-amzn-errortype": code, "x-amzn-requestid": "vyomi-acm-pca"},
            "body": json.dumps({"__type": code, "message": msg, "Message": msg}).encode()}


def _have_crypto() -> bool:
    try:
        import cryptography.x509  # noqa: F401
        return True
    except Exception:
        return False


def _st(store) -> dict:
    s = store.account.setdefault("acm_pca", {})
    s.setdefault("cas", {})
    s.setdefault("tokens", {})
    s.setdefault("offset", 0)
    return s


def _now(st) -> float:
    return time.time() + st.get("offset", 0)


def _dt(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)


# ── crypto helpers ──────────────────────────────────────────────────────────────────
def _hash(alg):
    from cryptography.hazmat.primitives import hashes
    return {"256": hashes.SHA256, "384": hashes.SHA384, "512": hashes.SHA512}[re.search(r"SHA(\d+)", alg).group(1)]()


def _sign_kwargs(alg):
    """-> (hash, rsa_padding or None) for x509 builders."""
    from cryptography.hazmat.primitives.asymmetric import padding
    h = _hash(alg)
    if alg.endswith("_PSS"):
        return h, padding.PSS(mgf=padding.MGF1(h), salt_length=h.digest_size)
    return h, None


def _sign_builder(builder, key, alg):
    h, pad = _sign_kwargs(alg)
    if pad is not None:
        return builder.sign(key, h, rsa_padding=pad)
    return builder.sign(key, h)


def _key_is_rsa(key):
    from cryptography.hazmat.primitives.asymmetric import rsa
    return isinstance(key, rsa.RSAPrivateKey) or isinstance(key, rsa.RSAPublicKey)


def _check_alg_match(key_alg, sig_alg):
    if sig_alg in _UNSUPPORTED_ALGS or key_alg in _UNSUPPORTED_ALGS:
        raise _Err("InvalidArgsException", f"The algorithm {sig_alg if sig_alg in _UNSUPPORTED_ALGS else key_alg} is not supported by this simulator.")
    if key_alg not in _KEY_ALGS:
        raise _Err("InvalidArgsException", f"KeyAlgorithm '{key_alg}' is not valid.")
    if sig_alg not in _SIG_ALGS:
        raise _Err("InvalidArgsException", f"SigningAlgorithm '{sig_alg}' is not valid.")
    if key_alg.startswith("RSA") != ("RSA" in sig_alg):
        raise _Err("InvalidArgsException", f"SigningAlgorithm {sig_alg} is not compatible with key algorithm {key_alg}.")


def _new_key(alg):
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    if alg.startswith("RSA_"):
        return rsa.generate_private_key(public_exponent=65537, key_size=int(alg[4:]))
    return ec.generate_private_key({"EC_prime256v1": ec.SECP256R1, "EC_secp384r1": ec.SECP384R1, "EC_secp521r1": ec.SECP521R1}[alg]())


def _pem_key(key):
    from cryptography.hazmat.primitives import serialization
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def _load_key(ca):
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_private_key(ca["_key"].encode(), password=None)


def _pub_der(pub):
    from cryptography.hazmat.primitives import serialization
    return pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


_SUBJ_OIDS = {"Country": "COUNTRY_NAME", "Organization": "ORGANIZATION_NAME", "OrganizationalUnit": "ORGANIZATIONAL_UNIT_NAME",
              "DistinguishedNameQualifier": "DN_QUALIFIER", "State": "STATE_OR_PROVINCE_NAME", "CommonName": "COMMON_NAME",
              "SerialNumber": "SERIAL_NUMBER", "Locality": "LOCALITY_NAME", "Title": "TITLE", "Surname": "SURNAME", "GivenName": "GIVEN_NAME",
              "Initials": "INITIALS", "Pseudonym": "PSEUDONYM", "GenerationQualifier": "GENERATION_QUALIFIER"}


def _name_from(subj):
    from cryptography import x509
    from cryptography.x509.oid import NameOID, ObjectIdentifier
    attrs = []
    for k, oid in _SUBJ_OIDS.items():
        v = subj.get(k)
        if v:
            attrs.append(x509.NameAttribute(getattr(NameOID, oid), str(v)))
    for ca in subj.get("CustomAttributes") or []:
        try:
            attrs.append(x509.NameAttribute(ObjectIdentifier(ca["ObjectIdentifier"]), str(ca["Value"])))
        except Exception:
            raise _Err("InvalidArgsException", "CustomAttributes entries need a valid ObjectIdentifier and a Value.")
    if not attrs:
        raise _Err("InvalidArgsException", "Subject must contain at least one attribute.")
    return x509.Name(attrs)


def _fmt_serial(n):
    h = f"{n:x}"
    return h


def _norm_serial(s):
    if not isinstance(s, str) or not re.match(r"^[0-9a-fA-F:]+$", s):
        raise _Err("InvalidRequestException", "CertificateSerial must be a hexadecimal string.")
    return s.replace(":", "").lower().lstrip("0") or "0"


def _blob(v, field, code="InvalidArgsException") -> bytes:
    if not isinstance(v, str) or not v:
        raise _Err(code, f"{field} is required.")
    try:
        return base64.b64decode(v, validate=True)
    except Exception:
        raise _Err(code, f"{field} must be base64-encoded.")


def _b64(b: bytes | str) -> str:
    return base64.b64encode(b if isinstance(b, bytes) else b.encode()).decode()


# ── records ─────────────────────────────────────────────────────────────────────────
def _tick(st, ca):
    if ca["Status"] == "ACTIVE" and ca.get("NotAfter") and _now(st) >= ca["NotAfter"]:
        ca["Status"] = "EXPIRED"
        ca["LastStateChangeAt"] = _now(st)
    if ca["Status"] == "DELETED" and _now(st) >= ca["RestorableUntil"]:
        ca["_purged"] = True
    return ca


def _find(st, arn):
    m = _ARN_RE.match(arn) if isinstance(arn, str) else None
    if not m:
        raise _Err("InvalidArnException", f"The ARN '{arn}' is not valid.")
    ca = st["cas"].get(arn)
    if not ca or ca.get("_purged"):
        raise _Err("ResourceNotFoundException", f"The certificate authority {arn} does not exist.")
    return _tick(st, ca)


def _view(ca):
    d = {"Arn": ca["Arn"], "OwnerAccount": _ACCOUNT, "CreatedAt": ca["CreatedAt"], "LastStateChangeAt": ca["LastStateChangeAt"],
         "Type": ca["Type"], "Status": ca["Status"], "CertificateAuthorityConfiguration": ca["Config"],
         "RevocationConfiguration": ca["Revocation"], "KeyStorageSecurityStandard": ca["KeyStorageSecurityStandard"], "UsageMode": ca["UsageMode"]}
    for k in ("Serial", "NotBefore", "NotAfter", "FailureReason", "RestorableUntil"):
        if ca.get(k) is not None:
            d[k] = ca[k]
    return d


def _tags_in(raw):
    out = {}
    for t in raw or []:
        k, v = t.get("Key"), t.get("Value")
        if not isinstance(k, str) or not 1 <= len(k) <= 128 or (v is not None and len(str(v)) > 256):
            raise _Err("InvalidTagException", "A tag key must be 1-128 characters and a value at most 256.")
        if k.lower().startswith("aws:"):
            raise _Err("InvalidTagException", f"Tag key '{k}' uses the reserved aws: prefix.")
        out[k] = v if v is not None else ""
    return out


def _revocation_in(rc):
    rc = rc or {}
    out = {}
    crl = rc.get("CrlConfiguration")
    if crl is not None:
        if not isinstance(crl.get("Enabled"), bool):
            raise _Err("InvalidArgsException", "CrlConfiguration.Enabled is required.")
        if crl["Enabled"]:
            if not crl.get("S3BucketName"):
                raise _Err("InvalidArgsException", "CrlConfiguration.S3BucketName is required when the CRL is enabled.")
            ex = crl.get("ExpirationInDays", 7)
            if not isinstance(ex, int) or not 1 <= ex <= 5000:
                raise _Err("InvalidArgsException", "CrlConfiguration.ExpirationInDays must be between 1 and 5000.")
            if crl.get("S3ObjectAcl") not in (None, "PUBLIC_READ", "BUCKET_OWNER_FULL_CONTROL"):
                raise _Err("InvalidArgsException", "S3ObjectAcl must be PUBLIC_READ or BUCKET_OWNER_FULL_CONTROL.")
            if crl.get("CrlType") not in (None, "COMPLETE", "PARTITIONED"):
                raise _Err("InvalidArgsException", "CrlType must be COMPLETE or PARTITIONED.")
            crl = {k: v for k, v in {**crl, "ExpirationInDays": ex, "S3ObjectAcl": crl.get("S3ObjectAcl", "PUBLIC_READ")}.items() if v is not None}
        out["CrlConfiguration"] = crl
    ocsp = rc.get("OcspConfiguration")
    if ocsp is not None:
        if not isinstance(ocsp.get("Enabled"), bool):
            raise _Err("InvalidArgsException", "OcspConfiguration.Enabled is required.")
        out["OcspConfiguration"] = {k: v for k, v in ocsp.items() if v is not None}
    return out


def _paginate(items, p, size=100, field="MaxResults"):
    n = p.get(field) or size
    if not isinstance(n, int) or not 1 <= n <= 1000:
        raise _Err("InvalidArgsException", f"{field} must be between 1 and 1000.")
    try:
        start = int(p.get("NextToken") or 0)
    except ValueError:
        raise _Err("InvalidNextTokenException", "NextToken is not valid.")
    return items[start:start + n], (str(start + n) if start + n < len(items) else None)


# ── CRL / OCSP ──────────────────────────────────────────────────────────────────────
def _build_crl(st, ca):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import CRLEntryExtensionOID
    key = _load_key(ca)
    cert = _ca_cert(ca)
    now = _dt(_now(st))
    days = ((ca["Revocation"].get("CrlConfiguration") or {}).get("ExpirationInDays")) or 7
    b = x509.CertificateRevocationListBuilder().issuer_name(cert.subject).last_update(now).next_update(now + datetime.timedelta(days=days))
    reasons = {"KEY_COMPROMISE": x509.ReasonFlags.key_compromise, "CERTIFICATE_AUTHORITY_COMPROMISE": x509.ReasonFlags.ca_compromise,
               "AFFILIATION_CHANGED": x509.ReasonFlags.affiliation_changed, "SUPERSEDED": x509.ReasonFlags.superseded,
               "CESSATION_OF_OPERATION": x509.ReasonFlags.cessation_of_operation, "PRIVILEGE_WITHDRAWN": x509.ReasonFlags.privilege_withdrawn,
               "A_A_COMPROMISE": x509.ReasonFlags.aa_compromise}
    for rec in ca["issued"].values():
        if rec.get("RevokedAt"):
            rb = x509.RevokedCertificateBuilder().serial_number(int(rec["serial"], 16)).revocation_date(_dt(rec["RevokedAt"]))
            if rec["Reason"] in reasons:
                rb = rb.add_extension(x509.CRLReason(reasons[rec["Reason"]]), critical=False)
            b = b.add_revoked_certificate(rb.build())
    del CRLEntryExtensionOID
    h = hashes.SHA256() if not ca["Config"]["SigningAlgorithm"].startswith("SHA") else _hash(ca["Config"]["SigningAlgorithm"])
    return b.sign(key, h)


def _publish_crl(store, st, ca):
    """Write the CRL to the configured simulator S3 bucket (best effort: the bucket must exist, like on AWS)."""
    crl_cfg = ca["Revocation"].get("CrlConfiguration") or {}
    if not crl_cfg.get("Enabled") or ca["Status"] not in ("ACTIVE", "DISABLED", "EXPIRED") or not ca.get("_cert"):
        return
    from cryptography.hazmat.primitives import serialization
    crl = _build_crl(st, ca)
    der = crl.public_bytes(serialization.Encoding.DER)
    path = (crl_cfg.get("CustomPath") or "crl").strip("/")
    key = f"{path}/{ca['Arn'].rsplit('/', 1)[1]}.crl"
    ca["_crlKey"] = key
    ca["_crlSerial"] = ca.get("_crlSerial", 0) + 1
    try:
        try:
            from core import s3_object_core as _s3c
        except ImportError:
            import s3_object_core as _s3c          # type: ignore
        _s3c.dispatch(store, "PUT", f"/{crl_cfg['S3BucketName']}/{key}", {}, {"content-type": "application/pkix-crl"}, der)
    except Exception:
        ca["_crlPublishFailed"] = True


def _create_audit_report(store, st, ca, p):
    """CreateCertificateAuthorityAuditReport: a JSON / CSV list of every certificate the CA issued or revoked, written to the caller's simulator S3
    bucket under audit-report/<caId>/<reportId>.<fmt>. The report reads CREATING on its first describe, SUCCESS afterwards."""
    if ca["Status"] not in ("ACTIVE", "DISABLED", "EXPIRED"):
        raise _Err("InvalidStateException", "The certificate authority is not in a state that allows an audit report.")
    fmt = p.get("AuditReportResponseFormat")
    if fmt not in ("JSON", "CSV"):
        raise _Err("InvalidArgsException", "AuditReportResponseFormat must be JSON or CSV.")
    bucket = p.get("S3BucketName") or ""
    if not store.bucket_exists(bucket):
        raise _Err("InvalidArgsException", f"The S3 bucket {bucket} does not exist.")
    rid = str(uuid.uuid4())
    key = f"audit-report/{ca['Arn'].rsplit('/', 1)[1]}/{rid}.{fmt.lower()}"
    rows = [{"awsAccountId": _ACCOUNT, "certificateArn": r["arn"], "serial": r["serial"], "subject": r.get("subject", ""), "template": r.get("template", ""),
             "issuedAt": _dt(r["IssuedAt"]).strftime("%Y-%m-%dT%H:%M:%SZ"), "notBefore": _dt(r["NotBefore"]).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "notAfter": _dt(r["NotAfter"]).strftime("%Y-%m-%dT%H:%M:%SZ"), "revokedAt": _dt(r["RevokedAt"]).strftime("%Y-%m-%dT%H:%M:%SZ") if r.get("RevokedAt") else "",
             "revocationReason": r.get("Reason", "")} for r in ca["issued"].values()]
    if fmt == "JSON":
        data, ctype = json.dumps(rows, indent=2).encode(), "application/json"
    else:
        cols = ["awsAccountId", "certificateArn", "serial", "subject", "template", "issuedAt", "notBefore", "notAfter", "revokedAt", "revocationReason"]
        data = ("\n".join([",".join(cols)] + [",".join('"%s"' % str(r[c]).replace('"', '""') for c in cols) for r in rows]) + "\n").encode()
        ctype = "text/csv"
    try:
        try:
            from core import s3_object_core as _s3c
        except ImportError:
            import s3_object_core as _s3c          # type: ignore
        _s3c.dispatch(store, "PUT", f"/{bucket}/{key}", {}, {"content-type": ctype}, data)
    except Exception:
        raise _Err("RequestFailedException", "The audit report could not be written to the S3 bucket.", 400)
    st.setdefault("audit", {})[rid] = {"ca": ca["Arn"], "bucket": bucket, "key": key, "created": _now(st), "polled": False}
    return {"AuditReportId": rid, "S3Key": key}


def _describe_audit_report(st, ca, p):
    rid = p.get("AuditReportId") or ""
    rep = (st.get("audit") or {}).get(rid)
    if not rep or rep["ca"] != ca["Arn"]:
        raise _Err("ResourceNotFoundException", f"The audit report {rid} does not exist.")
    status = "SUCCESS" if rep["polled"] else "CREATING"
    rep["polled"] = True
    return {"AuditReportStatus": status, "S3BucketName": rep["bucket"], "S3Key": rep["key"], "CreatedAt": rep["created"]}


def _ca_cert(ca):
    from cryptography import x509
    return x509.load_pem_x509_certificate(ca["_cert"].encode())


# ── issuing ─────────────────────────────────────────────────────────────────────────
def _validity(st, v, field="Validity"):
    now = _now(st)
    if v is None:
        return None
    t, n = v.get("Type"), v.get("Value")
    if t not in ("END_DATE", "ABSOLUTE", "DAYS", "MONTHS", "YEARS") or not isinstance(n, int) or n < 0:
        raise _Err("InvalidArgsException", f"{field} needs a Type (END_DATE, ABSOLUTE, DAYS, MONTHS, YEARS) and a non-negative Value.")
    if t == "DAYS":
        return now + n * _DAY
    if t == "MONTHS":
        return now + n * 30.4375 * _DAY
    if t == "YEARS":
        return now + n * 365.25 * _DAY
    if t == "ABSOLUTE":
        return float(n)
    try:
        d = datetime.datetime.strptime(str(n), "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise _Err("InvalidArgsException", "END_DATE must be YYYYMMDDHHMMSS.")
    return d.timestamp()


def _sign_cert(st, ca, csr, template, sig_alg, not_before, not_after, passthrough=None):
    """Build + sign a certificate for `csr` with CA record `ca`. -> (x509 cert, pem)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.x509.oid import ExtendedKeyUsageOID
    ca_key = _load_key(ca)
    # a root CA that has no certificate yet signs its own (the bootstrap IssueCertificate): issuer == subject, AKI == own key
    issuer_name = _ca_cert(ca).subject if ca.get("_cert") else csr.subject
    issuer_pub = _ca_cert(ca).public_key() if ca.get("_cert") else ca_key.public_key()
    subject = csr.subject
    sans = None
    pt = passthrough or {}
    if pt.get("Subject"):
        subject = _name_from(pt["Subject"])
    try:
        sans = list(csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value)
    except x509.ExtensionNotFound:
        sans = []
    for g in (pt.get("Extensions") or {}).get("SubjectAlternativeNames") or []:
        if g.get("DnsName"):
            sans.append(x509.DNSName(g["DnsName"]))
        elif g.get("RFC822Name"):
            sans.append(x509.RFC822Name(g["RFC822Name"]))
        elif g.get("UniformResourceIdentifier"):
            sans.append(x509.UniformResourceIdentifier(g["UniformResourceIdentifier"]))
    name = template.split("/")[-2] if template else "EndEntityCertificate"
    path_len = None
    is_ca = False
    if name == "RootCACertificate":
        is_ca = True
    elif name.startswith("SubordinateCACertificate_PathLen") or name.startswith("BlankSubordinateCACertificate_PathLen"):
        is_ca, path_len = True, int(re.search(r"PathLen(\d)", name).group(1))
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer_name).public_key(csr.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(_dt(not_before)).not_valid_after(_dt(not_after))
         .add_extension(x509.BasicConstraints(ca=is_ca, path_length=path_len), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(csr.public_key()), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_pub), critical=False))
    if is_ca:
        b = b.add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
                                          key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
    else:
        rsa = _key_is_rsa(csr.public_key())
        b = b.add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=rsa and "ClientAuth" not in name and name != "CodeSigningCertificate",
                                          data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        eku = {"EndEntityClientAuthCertificate": [ExtendedKeyUsageOID.CLIENT_AUTH], "EndEntityServerAuthCertificate": [ExtendedKeyUsageOID.SERVER_AUTH],
               "CodeSigningCertificate": [ExtendedKeyUsageOID.CODE_SIGNING], "OCSPSigningCertificate": [ExtendedKeyUsageOID.OCSP_SIGNING]}.get(
                   name, [ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH])
        b = b.add_extension(x509.ExtendedKeyUsage(eku), critical=False)
    if sans:
        b = b.add_extension(x509.SubjectAlternativeName(sans), critical=False)
    crl_cfg = ca["Revocation"].get("CrlConfiguration") or {}
    if crl_cfg.get("Enabled"):
        host = crl_cfg.get("CustomCname") or f"{crl_cfg['S3BucketName']}.s3.amazonaws.com"
        path = (crl_cfg.get("CustomPath") or "crl").strip("/")
        b = b.add_extension(x509.CRLDistributionPoints([x509.DistributionPoint(
            full_name=[x509.UniformResourceIdentifier(f"http://{host}/{path}/{ca['Arn'].rsplit('/', 1)[1]}.crl")], relative_name=None, reasons=None, crl_issuer=None)]),
            critical=False)
    cert = _sign_builder(b, ca_key, sig_alg)
    return cert, cert.public_bytes(serialization.Encoding.PEM).decode()


def _chain_pem(st, ca):
    return (ca.get("_cert", "") + ca.get("_chain", "")) if ca.get("_cert") else ""


def _issue(store, st, p):
    from cryptography import x509
    ca = _find(st, p.get("CertificateAuthorityArn"))
    sig = p.get("SigningAlgorithm")
    if sig in _UNSUPPORTED_ALGS or sig not in _SIG_ALGS:
        raise _Err("InvalidArgsException", f"SigningAlgorithm '{sig}' is not valid.")
    csr_pem = _blob(p.get("Csr"), "Csr", "MalformedCSRException")
    try:
        csr = x509.load_pem_x509_csr(csr_pem)
        if not csr.is_signature_valid:
            raise ValueError
    except Exception:
        raise _Err("MalformedCSRException", "The certificate signing request is malformed or its signature is invalid.")
    tok = p.get("IdempotencyToken")
    if tok is not None and (not isinstance(tok, str) or not re.match(r"^[\w]{1,36}$", tok)):
        raise _Err("InvalidArgsException", "IdempotencyToken must be 1-36 word characters.")
    if tok and f"{ca['Arn']}|{tok}" in ca["_tokens"]:
        return {"CertificateArn": ca["_tokens"][f"{ca['Arn']}|{tok}"]}
    tmpl = p.get("TemplateArn") or "arn:aws:acm-pca:::template/EndEntityCertificate/V1"
    tm = _TEMPLATE_RE.match(tmpl)
    if not tm or tm.group(1) not in _TEMPLATES:
        raise _Err("InvalidArgsException", f"TemplateArn '{tmpl}' is not a known certificate template.")
    tname = tm.group(1)
    # who may issue?
    bootstrap_root = (ca["Status"] == "PENDING_CERTIFICATE" and ca["Type"] == "ROOT" and tname == "RootCACertificate"
                      and _pub_der(csr.public_key()) == _pub_der(_load_key(ca).public_key()))
    if ca["Status"] != "ACTIVE" and not bootstrap_root:
        raise _Err("InvalidStateException", "The certificate authority is not in a state that allows issuing certificates (it must be ACTIVE).")
    if tname == "RootCACertificate" and not bootstrap_root:
        raise _Err("InvalidArgsException", "The RootCACertificate template is only valid for a root CA signing its own CSR.")
    _check_alg_match("RSA_2048" if _key_is_rsa(_load_key(ca)) else "EC_prime256v1", sig)
    now = _now(st)
    nb = _validity(st, p.get("ValidityNotBefore"), "ValidityNotBefore") or (now - 60)
    na = _validity(st, p.get("Validity"), "Validity")
    if na is None or na <= nb:
        raise _Err("InvalidArgsException", "Validity must end after it begins.")
    if not bootstrap_root and ca.get("NotAfter") and na > ca["NotAfter"]:
        raise _Err("InvalidArgsException", "The requested validity extends beyond the validity of the issuing certificate authority.")
    if len(ca["issued"]) >= 1000000:
        raise _Err("LimitExceededException", "Issued certificate limit reached.")
    cert, pem = _sign_cert(st, ca, csr, tmpl, sig, nb, na, p.get("ApiPassthrough"))
    cid = uuid.uuid4().hex
    arn = f"{ca['Arn']}/certificate/{cid}"
    ca["issued"][cid] = {"arn": arn, "pem": pem, "serial": _fmt_serial(cert.serial_number), "NotBefore": nb, "NotAfter": na, "IssuedAt": now,
                         "subject": cert.subject.rfc4514_string(), "template": tname}
    if tok:
        ca["_tokens"][f"{ca['Arn']}|{tok}"] = arn
    out = {"CertificateArn": arn}
    if p.get("ReturnValues") == "CERTIFICATE":
        out["Certificate"] = pem
        out["CertificateChain"] = ca.get("_cert", "") + ca.get("_chain", "")
    return out


def _find_cert(st, ca_arn, cert_arn):
    ca = _find(st, ca_arn)
    m = _CERT_ARN_RE.match(cert_arn) if isinstance(cert_arn, str) else None
    if not m:
        raise _Err("InvalidArnException", f"The ARN '{cert_arn}' is not valid.")
    rec = ca["issued"].get(m.group(4)) if f"arn:aws:acm-pca:{m.group(1)}:{m.group(2)}:certificate-authority/{m.group(3)}" == ca["Arn"] else None
    if not rec:
        raise _Err("ResourceNotFoundException", f"The certificate {cert_arn} does not exist.")
    return ca, rec


# ── operations ──────────────────────────────────────────────────────────────────────
def _create(store, st, p, region):
    cfg = p.get("CertificateAuthorityConfiguration")
    typ = p.get("CertificateAuthorityType")
    if not isinstance(cfg, dict) or typ not in ("ROOT", "SUBORDINATE"):
        raise _Err("InvalidArgsException", "CertificateAuthorityConfiguration and CertificateAuthorityType (ROOT or SUBORDINATE) are required.")
    ka, sa, subj = cfg.get("KeyAlgorithm"), cfg.get("SigningAlgorithm"), cfg.get("Subject")
    if not ka or not sa or not isinstance(subj, dict):
        raise _Err("InvalidArgsException", "KeyAlgorithm, SigningAlgorithm and Subject are required.")
    _check_alg_match(ka, sa)
    name = _name_from(subj)
    um = p.get("UsageMode") or "GENERAL_PURPOSE"
    if um not in ("GENERAL_PURPOSE", "SHORT_LIVED_CERTIFICATE", "SERVICE_AFFILIATED"):
        raise _Err("InvalidArgsException", "UsageMode is not valid.")
    kss = p.get("KeyStorageSecurityStandard") or "FIPS_140_2_LEVEL_3_OR_HIGHER"
    if kss not in ("FIPS_140_2_LEVEL_2_OR_HIGHER", "FIPS_140_2_LEVEL_3_OR_HIGHER", "CCPC_LEVEL_1_OR_HIGHER"):
        raise _Err("InvalidArgsException", "KeyStorageSecurityStandard is not valid.")
    rev = _revocation_in(p.get("RevocationConfiguration"))
    tags = _tags_in(p.get("Tags"))
    if len(tags) > _MAX_TAGS:
        raise _Err("InvalidTagException", f"At most {_MAX_TAGS} tags are allowed.")
    tok = p.get("IdempotencyToken")
    if tok is not None and (not isinstance(tok, str) or not re.match(r"^[\w]{1,36}$", tok)):
        raise _Err("InvalidArgsException", "IdempotencyToken must be 1-36 word characters.")
    if tok and f"{region}/{tok}" in st["tokens"] and st["tokens"][f"{region}/{tok}"] in st["cas"]:
        return {"CertificateAuthorityArn": st["tokens"][f"{region}/{tok}"]}
    if len([c for c in st["cas"].values() if not c.get("_purged") and c["Status"] != "DELETED"]) >= _MAX_CAS:
        raise _Err("LimitExceededException", f"At most {_MAX_CAS} certificate authorities per account and Region.")
    key = _new_key(ka)
    cid = str(uuid.uuid4())
    arn = f"arn:aws:acm-pca:{region}:{_ACCOUNT}:certificate-authority/{cid}"
    now = _now(st)
    ca = {"Arn": arn, "CreatedAt": now, "LastStateChangeAt": now, "Type": typ, "Status": "PENDING_CERTIFICATE",
          "Config": {"KeyAlgorithm": ka, "SigningAlgorithm": sa, "Subject": subj}, "Revocation": rev, "KeyStorageSecurityStandard": kss,
          "UsageMode": um, "Tags": tags, "issued": {}, "_tokens": {}, "_key": _pem_key(key), "_subject": name.rfc4514_string()}
    st["cas"][arn] = ca
    if tok:
        st["tokens"][f"{region}/{tok}"] = arn
    return {"CertificateAuthorityArn": arn}


def _csr(ca):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    key = _load_key(ca)
    subj = ca["Config"]["Subject"]
    b = x509.CertificateSigningRequestBuilder().subject_name(_name_from(subj))
    return _sign_builder(b, key, ca["Config"]["SigningAlgorithm"]).public_bytes(serialization.Encoding.PEM).decode()


def _import(store, st, p):
    from cryptography import x509
    ca = _find(st, p.get("CertificateAuthorityArn"))
    if ca["Status"] not in ("PENDING_CERTIFICATE", "ACTIVE", "DISABLED"):
        raise _Err("InvalidStateException", "The certificate authority is not in a state that allows importing its certificate.")
    cert_pem = _blob(p.get("Certificate"), "Certificate", "MalformedCertificateException")
    chain_pem = _blob(p["CertificateChain"], "CertificateChain", "MalformedCertificateException") if p.get("CertificateChain") else b""
    try:
        cert = x509.load_pem_x509_certificate(cert_pem)
    except Exception:
        raise _Err("MalformedCertificateException", "The certificate is not valid PEM-encoded X.509.")
    chain_ok = True
    if chain_pem:
        try:
            chain = x509.load_pem_x509_certificates(chain_pem)
            chain_ok = bool(chain)
        except Exception:
            chain_ok = False
    if not chain_ok:
        raise _Err("MalformedCertificateException", "The certificate chain is not valid PEM-encoded X.509.")
    if _pub_der(cert.public_key()) != _pub_der(_load_key(ca).public_key()):
        raise _Err("CertificateMismatchException", "The certificate does not match the private key of this certificate authority.")
    self_signed = cert.issuer == cert.subject
    if ca["Type"] == "SUBORDINATE" and not chain_pem:
        raise _Err("InvalidRequestException", "A subordinate CA certificate must be imported with its certificate chain.")
    if ca["Type"] == "ROOT" and not self_signed:
        raise _Err("InvalidRequestException", "A root CA certificate must be self-signed.")
    if ca["Status"] == "PENDING_CERTIFICATE" or ca.get("_cert") is None:
        ca["LastStateChangeAt"] = _now(st)
        ca["Status"] = "ACTIVE"
    ca["_cert"] = cert_pem.decode() if cert_pem.endswith(b"\n") else cert_pem.decode() + "\n"
    ca["_chain"] = chain_pem.decode() if chain_pem else ""
    ca["Serial"] = _fmt_serial(cert.serial_number)
    ca["NotBefore"] = cert.not_valid_before_utc.timestamp() if hasattr(cert, "not_valid_before_utc") else cert.not_valid_before.replace(tzinfo=datetime.timezone.utc).timestamp()
    ca["NotAfter"] = cert.not_valid_after_utc.timestamp() if hasattr(cert, "not_valid_after_utc") else cert.not_valid_after.replace(tzinfo=datetime.timezone.utc).timestamp()
    _publish_crl(store, st, ca)
    return {}


def handle_op(store, st, op, p, region):
    if op == "ListCertificateAuthorities":
        if p.get("ResourceOwner") not in (None, "SELF", "OTHER_ACCOUNTS"):
            raise _Err("InvalidArgsException", "ResourceOwner must be SELF or OTHER_ACCOUNTS.")
        items = [] if p.get("ResourceOwner") == "OTHER_ACCOUNTS" else [_view(_tick(st, c)) for c in st["cas"].values() if not c.get("_purged")]
        page, nxt = _paginate(items, p)
        return {"CertificateAuthorities": page, **({"NextToken": nxt} if nxt else {})}
    if op == "VyomiAdvanceTime":      # Vyomi-only: move the CA clock so CA expiry and the restore window can be exercised
        d = p.get("Days")
        if not isinstance(d, (int, float)) or d < 0:
            raise _Err("InvalidArgsException", "Days must be a non-negative number.")
        st["offset"] = st.get("offset", 0) + d * _DAY
        for c in st["cas"].values():
            _tick(st, c)
        return {"OffsetDays": st["offset"] / _DAY}
    if not _have_crypto():
        raise _Err("RequestFailedException", "AWS Private CA needs the python 'cryptography' package, which this substrate does not have.", 400)
    if op == "CreateCertificateAuthority":
        return _create(store, st, p, region)
    arn = p.get("CertificateAuthorityArn")
    if op == "GetCertificate":
        ca, rec = _find_cert(st, arn, p.get("CertificateArn"))
        return {"Certificate": rec["pem"], "CertificateChain": ca.get("_cert", "") + ca.get("_chain", "")}
    if op == "RevokeCertificate":
        ca = _find(st, arn)
        ser = _norm_serial(p.get("CertificateSerial"))
        if p.get("RevocationReason") not in _REASONS:
            raise _Err("InvalidRequestException", "RevocationReason is not valid.")
        if ca["Status"] not in ("ACTIVE", "DISABLED", "EXPIRED"):
            raise _Err("InvalidStateException", "The certificate authority is not in a state that allows revoking certificates.")
        rec = next((r for r in ca["issued"].values() if r["serial"].lstrip("0") == ser), None)
        if not rec:
            raise _Err("ResourceNotFoundException", f"No certificate with serial {ser} was issued by this certificate authority.")
        if rec.get("RevokedAt"):
            raise _Err("RequestAlreadyProcessedException", "The certificate is already revoked.")
        rec["RevokedAt"], rec["Reason"] = _now(st), p["RevocationReason"]
        _publish_crl(store, st, ca)
        return {}
    ca = _find(st, arn)
    if op == "DescribeCertificateAuthority":
        return {"CertificateAuthority": _view(ca)}
    if op == "GetCertificateAuthorityCsr":
        if ca["Status"] in ("DELETED", "EXPIRED", "FAILED", "CREATING"):
            raise _Err("InvalidStateException", "The certificate authority is not in a state that allows retrieving its CSR.")
        return {"Csr": _csr(ca)}
    if op == "GetCertificateAuthorityCertificate":
        if not ca.get("_cert"):
            raise _Err("InvalidStateException", "The certificate authority has no certificate installed yet.")
        return {"Certificate": ca["_cert"], **({"CertificateChain": ca["_chain"]} if ca.get("_chain") else {})}
    if op == "CreateCertificateAuthorityAuditReport":
        return _create_audit_report(store, st, ca, p)
    if op == "DescribeCertificateAuthorityAuditReport":
        return _describe_audit_report(st, ca, p)
    if op == "ImportCertificateAuthorityCertificate":
        return _import(store, st, p)
    if op == "IssueCertificate":
        return _issue(store, st, p)
    if op == "UpdateCertificateAuthority":
        if ca["Status"] not in ("ACTIVE", "DISABLED", "PENDING_CERTIFICATE", "EXPIRED"):
            raise _Err("InvalidStateException", "The certificate authority is not in a state that allows updating it.")
        s = p.get("CertificateAuthorityStatus")
        if s is not None:
            if s not in ("ACTIVE", "DISABLED"):
                raise _Err("InvalidArgsException", "CertificateAuthorityStatus must be ACTIVE or DISABLED.")
            if ca["Status"] not in ("ACTIVE", "DISABLED"):
                raise _Err("InvalidStateException", "Only an ACTIVE or DISABLED certificate authority can change status.")
            if s != ca["Status"]:
                ca["Status"], ca["LastStateChangeAt"] = s, _now(st)
        if "RevocationConfiguration" in p:
            ca["Revocation"] = _revocation_in(p["RevocationConfiguration"])
            _publish_crl(store, st, ca)
        return {}
    if op == "DeleteCertificateAuthority":
        if ca["Status"] not in ("DISABLED", "PENDING_CERTIFICATE", "CREATING", "FAILED", "EXPIRED"):
            raise _Err("InvalidStateException", "A certificate authority must be DISABLED (or still pending a certificate) before it can be deleted.")
        d = p.get("PermanentDeletionTimeInDays", 30)
        if not isinstance(d, int) or not 7 <= d <= 30:
            raise _Err("InvalidStateException", "PermanentDeletionTimeInDays must be between 7 and 30.")
        for u in in_use(store, ca["Arn"]):
            raise _Err("ResourceInUseException", f"The certificate authority issued an ACM certificate that is in use by {u}.")
        ca["_prev"] = ca["Status"]
        ca["Status"], ca["LastStateChangeAt"], ca["RestorableUntil"] = "DELETED", _now(st), _now(st) + d * _DAY
        return {}
    if op == "RestoreCertificateAuthority":
        if ca["Status"] != "DELETED":
            raise _Err("InvalidStateException", "Only a DELETED certificate authority can be restored.")
        ca["Status"] = "DISABLED" if ca.get("_cert") else "PENDING_CERTIFICATE"
        ca.pop("RestorableUntil", None)
        ca["LastStateChangeAt"] = _now(st)
        return {}
    if op == "TagCertificateAuthority":
        new = _tags_in(p.get("Tags"))
        merged = {**ca["Tags"], **new}
        if len(merged) > _MAX_TAGS:
            raise _Err("TooManyTagsException", f"A certificate authority can have at most {_MAX_TAGS} tags.")
        ca["Tags"] = merged
        return {}
    if op == "UntagCertificateAuthority":
        for t in _tags_in(p.get("Tags")) if p.get("Tags") else {}:
            ca["Tags"].pop(t, None)
        return {}
    if op == "ListTags":
        page, nxt = _paginate([{"Key": k, "Value": v} for k, v in ca["Tags"].items()], p)
        return {"Tags": page, **({"NextToken": nxt} if nxt else {})}
    if op == "VyomiOcspStatus":       # Vyomi-only: what the CA's OCSP responder would answer for a serial
        ser = _norm_serial(p.get("CertificateSerial"))
        rec = next((r for r in ca["issued"].values() if r["serial"].lstrip("0") == ser), None)
        if not (ca["Revocation"].get("OcspConfiguration") or {}).get("Enabled"):
            raise _Err("InvalidRequestException", "OCSP is not enabled for this certificate authority.")
        if not rec:
            return {"Status": "UNKNOWN"}
        return {"Status": "REVOKED" if rec.get("RevokedAt") else "GOOD", **({"RevokedAt": rec["RevokedAt"], "Reason": rec["Reason"]} if rec.get("RevokedAt") else {})}
    raise _Err("InvalidRequestException", f"Unknown operation {op}.")


# ── hooks for the ACM core ──────────────────────────────────────────────────────────
def ca_for_acm(store, arn):
    """Validate that `arn` is an ACTIVE private CA of this account (used by ACM RequestCertificate)."""
    st = _st(store)
    ca = st["cas"].get(arn)
    if not ca or ca.get("_purged"):
        raise _Err("ResourceNotFoundException", f"The certificate authority {arn} does not exist.")
    _tick(st, ca)
    if ca["Status"] != "ACTIVE":
        raise _Err("InvalidStateException", f"The certificate authority {arn} is {ca['Status']}, not ACTIVE.")
    return ca


def issue_for_acm(store, arn, public_key, cn, names, not_before, not_after):
    """Sign an ACM private certificate with CA `arn`. -> (leaf PEM, chain PEM, serial int)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    st = _st(store)
    ca = ca_for_acm(store, arn)
    ca_cert = _ca_cert(ca)
    key = _load_key(ca)
    sig = ca["Config"]["SigningAlgorithm"]
    rsa = _key_is_rsa(public_key)
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])).issuer_name(ca_cert.subject)
         .public_key(public_key).serial_number(x509.random_serial_number()).not_valid_before(_dt(not_before))
         .not_valid_after(_dt(min(not_after, ca["NotAfter"])))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)
         .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=rsa, data_encipherment=False,
                                      key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
         .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False))
    crl_cfg = ca["Revocation"].get("CrlConfiguration") or {}
    if crl_cfg.get("Enabled"):
        host = crl_cfg.get("CustomCname") or f"{crl_cfg['S3BucketName']}.s3.amazonaws.com"
        b = b.add_extension(x509.CRLDistributionPoints([x509.DistributionPoint(
            full_name=[x509.UniformResourceIdentifier(f"http://{host}/{(crl_cfg.get('CustomPath') or 'crl').strip('/')}/{ca['Arn'].rsplit('/', 1)[1]}.crl")],
            relative_name=None, reasons=None, crl_issuer=None)]), critical=False)
    cert = _sign_builder(b, key, sig)
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    cid = uuid.uuid4().hex
    ca["issued"][cid] = {"arn": f"{ca['Arn']}/certificate/{cid}", "pem": pem, "serial": _fmt_serial(cert.serial_number), "NotBefore": not_before,
                         "NotAfter": min(not_after, ca["NotAfter"]), "IssuedAt": _now(st), "subject": cert.subject.rfc4514_string(), "template": "ACM"}
    return pem, ca.get("_cert", "") + ca.get("_chain", ""), cert.serial_number, ca["issued"][cid]["arn"]


def in_use(store, ca_arn):
    """Resources that use ACM certificates issued by CA `ca_arn` (blocks CA deletion)."""
    out = []
    for c in (store.account.get("acm") or {}).get("certs", {}).values():
        if c.get("CertificateAuthorityArn") == ca_arn:
            out.extend(c.get("InUseBy") or [])
    return out


def revoked_serials(store, ca_arn):
    ca = _st(store)["cas"].get(ca_arn)
    return {r["serial"] for r in (ca or {}).get("issued", {}).values() if r.get("RevokedAt")}


def handle(store, target: str, body: bytes, region: str = "us-east-1"):
    op = (target or "").split(".", 1)[-1]
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except ValueError:
        return _fail("SerializationException", "The request body must be a JSON object.")
    st = _st(store)
    try:
        out = handle_op(store, st, op, p, region or "us-east-1")
    except _Err as e:
        return _fail(e.code, e.msg, e.status)
    store.persist()
    return _json(out)
