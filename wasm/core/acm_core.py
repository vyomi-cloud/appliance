# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""AWS Certificate Manager (JSON 1.1, X-Amz-Target ``CertificateManager.*``, SigV4 signing name ``acm``) - substrate-independent.

Certificates live in ``store.account["acm"]`` of the S3 ObjectStore (persisted with the buckets, carried by Nano's generic store
snapshot). Wire shapes follow the real service: json-1.1, so timestamps are epoch NUMBERS and unset fields are omitted.

What is real here
  * RequestCertificate (DNS or EMAIL validation, SANs, idempotency token, key algorithm, options, tags, private CA arn) walks the real
    state machine: PENDING_VALIDATION -> ISSUED (DNS: after the simulated propagation delay or VyomiApproveCertificate; EMAIL: only after
    VyomiApproveCertificate, i.e. the approver clicking the link) or VALIDATION_TIMED_OUT after 72 hours. DomainValidationOptions carry
    the real-looking CNAME ResourceRecord (same name/value for the same domain, shared by the apex and its wildcard), ValidationEmails
    and ValidationDomain.
  * ISSUED certificates are real X.509 (python ``cryptography``): leaf signed by a per-account simulator CA, SANs, key usage, EKU,
    13-month validity, serial, and a chain. GetCertificate returns parseable PEM; ExportCertificate returns the private key as an
    ENCRYPTED PKCS#8 PEM protected with the caller's passphrase (private-CA certs and public certs with Options.Export=ENABLED).
  * ImportCertificate parses the PEM (key must match the certificate, RSA 1024-4096 and EC P-256/384/521), supports re-import by ARN.
  * Renewal: ACM-issued/private certs that are in use or exportable are RenewalEligibility ELIGIBLE and renew inside the 60-day window
    (DNS: automatically, EMAIL: RenewalSummary PENDING_VALIDATION until approved). VyomiAdvanceTime shifts the account clock so expiry,
    renewal and timeout can be exercised without waiting.
  * Account configuration (ExpiryEvents.DaysBeforeExpiry 1-45), tags, usage associations (InUseBy; DeleteCertificate on an in-use
    certificate fails with ResourceInUseException).

Service attachment: ELBv2 HTTPS/TLS listeners (default + SNI certificates), CloudFront viewer certificates, API Gateway v1/v2 custom
domain names call ``validate_certificate`` (existing, ISSUED, right Region, covering the host names) and ``sync_usage`` (InUseBy); DeleteCertificate
of an attached certificate is ResourceInUseException. ``bind(store, event_sink)`` wires the account store and EventBridge (the "ACM
Certificate Approaching Expiration" event, daily from DaysBeforeExpiry). ``expiry_report`` / VyomiGetExpiryReport expose the data an AWS
Config acm-certificate-expiration-check rule needs. Private certificates (CertificateAuthorityArn) are really signed by the AWS Private CA
core (core/acm_pca_core) when the CA exists and is ACTIVE.

Honest limits: the simulator CA is not publicly trusted (Describe reports Issuer "Amazon" like the real service, the X.509 issuer is
the Vyomi simulator CA); DNS validation does not look up real DNS; the expiry event goes to the default bus once per simulated day when
the certificate is next touched or the clock advances (no background scheduler). Without the ``cryptography`` package
(Nano without it) only RSA-2048 certificates are issued - self-signed with the stdlib builder - and Import/Export are refused.
NO fastapi/boto3.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re
import time
import uuid

_ACCOUNT = "123456789012"
_REGION = "us-east-1"
_DAY = 86400
_VALIDATION_TIMEOUT = 72 * 3600
_RENEW_WINDOW = 60 * _DAY
_PUBLIC_VALIDITY = 395 * _DAY            # 13 months, like public ACM certificates
_PRIVATE_VALIDITY = 13 * 30 * _DAY
_AUTO_VALIDATE_SECONDS = 5               # simulated DNS propagation
_KEY_ALGS = {"RSA_1024": "RSA-1024", "RSA_2048": "RSA-2048", "RSA_3072": "RSA-3072", "RSA_4096": "RSA-4096",
             "EC_prime256v1": "EC-prime256v1", "EC_secp384r1": "EC-secp384r1", "EC_secp521r1": "EC-secp521r1"}
_REQ_KEY_ALGS = {"RSA_2048", "RSA_3072", "RSA_4096", "EC_prime256v1", "EC_secp384r1", "EC_secp521r1"}
_DOMAIN_RE = re.compile(r"^(\*\.)?(?:[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?\.)+[A-Za-z0-9][A-Za-z0-9-]{0,61}[A-Za-z0-9]$")
_ARN_RE = re.compile(r"^arn:aws:acm:([a-z0-9-]+):(\d{12}):certificate/([0-9a-f-]{36})$")
_PCA_RE = re.compile(r"^arn:aws:acm-pca:[a-z0-9-]+:\d{12}:certificate-authority/[0-9a-f-]{36}$")
_MAX_NAMES = 100
_MAX_TAGS = 50


class _Err(Exception):
    def __init__(self, code, msg, status=400):
        self.code, self.msg, self.status = code, msg, status


def _json(status, doc):
    return {"status": status, "headers": {"content-type": "application/x-amz-json-1.1", "x-amzn-requestid": "vyomi-acm"},
            "body": b"" if doc is None else json.dumps(doc).encode()}


def _fail(code, msg, status=400):
    return {"status": status, "headers": {"content-type": "application/x-amz-json-1.1", "x-amzn-errortype": code, "x-amzn-requestid": "vyomi-acm"},
            "body": json.dumps({"__type": code, "message": msg, "Message": msg}).encode()}


_BOUND = {"store": None, "sink": None, "cur": None}


def bind(store, event_sink=None) -> None:
    """Wire the account store (used by ELB/CloudFront/API Gateway through validate_certificate/sync_usage) and an EventBridge sink
    ``sink(entries)`` taking PutEvents entries (expiry events)."""
    _BOUND["store"], _BOUND["sink"] = store, event_sink


def _the_store():
    return _BOUND["cur"] or _BOUND["store"]


def _st(store) -> dict:
    s = store.account.setdefault("acm", {})
    s.setdefault("certs", {})
    s.setdefault("tokens", {})
    s.setdefault("config", {"ExpiryEvents": {"DaysBeforeExpiry": 45}})
    s.setdefault("offset", 0)
    return s


def _now(st) -> float:
    return time.time() + st.get("offset", 0)


def _have_crypto() -> bool:
    try:
        import cryptography.x509  # noqa: F401
        return True
    except Exception:
        return False


# ── X.509 ─────────────────────────────────────────────────────────────────────────────
def _ca(st):
    """Per-account simulator root CA (RSA-2048, 10 years). Returns (cert, key) objects."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    ca = st.get("ca")
    if ca:
        return (x509.load_pem_x509_certificate(ca["cert"].encode()),
                serialization.load_pem_private_key(ca["key"].encode(), password=None))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Vyomi Simulator"),
                      x509.NameAttribute(NameOID.COMMON_NAME, "Vyomi Simulated Amazon Root CA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    st["ca"] = {"cert": cert.public_bytes(serialization.Encoding.PEM).decode(),
                "key": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()}
    return cert, key


def _new_key(alg):
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    if alg.startswith("RSA_"):
        return rsa.generate_private_key(public_exponent=65537, key_size=int(alg[4:]))
    return ec.generate_private_key({"EC_prime256v1": ec.SECP256R1, "EC_secp384r1": ec.SECP384R1, "EC_secp521r1": ec.SECP521R1}[alg]())


def _issue_material(st, c):
    """Generate key + certificate for record `c` (fills PEM fields, serial, validity)."""
    now = _now(st)
    valid = _PUBLIC_VALIDITY if c["Type"] == "AMAZON_ISSUED" else _PRIVATE_VALIDITY
    names = c["SubjectAlternativeNames"]
    if _have_crypto():
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
        key = _new_key(c["_alg"])
        if c.get("CertificateAuthorityArn") and _the_store() is not None:       # signed by the AWS Private CA core
            try:
                from core import acm_pca_core as _pcac
            except ImportError:
                import acm_pca_core as _pcac        # type: ignore
            try:
                leaf, chain, serial, _ = _pcac.issue_for_acm(_the_store(), c["CertificateAuthorityArn"], key.public_key(), c["DomainName"], names,
                                                            now - 60, now + valid)
            except _pcac._Err as e:
                raise _Err("InvalidStateException", e.msg)
            c["_cert"], c["_chain"] = leaf, chain
            c["_key"] = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
            c["Serial"] = _fmt_serial(serial)
            c["SignatureAlgorithm"] = "SHA256WITHRSA"
            c["KeyUsages"] = ["DIGITAL_SIGNATURE"] + (["KEY_ENCIPHERMENT"] if isinstance(key, rsa.RSAPrivateKey) else [])
            c["NotBefore"], c["NotAfter"], c["IssuedAt"] = now - 60, now + valid, now
            c["EKU"] = ["TLS_WEB_SERVER_AUTHENTICATION", "TLS_WEB_CLIENT_AUTHENTICATION"]
            return
        ca_cert, ca_key = _ca(st)
        nb = datetime.datetime.fromtimestamp(now - 60, datetime.timezone.utc)
        na = datetime.datetime.fromtimestamp(now + valid, datetime.timezone.utc)
        is_rsa = isinstance(key, rsa.RSAPrivateKey)
        b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, c["DomainName"])]))
             .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(nb).not_valid_after(na)
             .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
             .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
             .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=is_rsa, data_encipherment=False,
                                          key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False))
        cert = b.sign(ca_key, hashes.SHA256())
        c["_cert"] = cert.public_bytes(serialization.Encoding.PEM).decode()
        c["_chain"] = ca_cert.public_bytes(serialization.Encoding.PEM).decode()
        c["_key"] = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        c["Serial"] = _fmt_serial(cert.serial_number)
        c["SignatureAlgorithm"] = "SHA256WITHRSA"
        c["KeyUsages"] = ["DIGITAL_SIGNATURE"] + (["KEY_ENCIPHERMENT"] if is_rsa else [])
        del ec
    else:
        if c["_alg"] != "RSA_2048":
            raise _Err("ValidationException", "This Vyomi substrate has no cryptography package: only RSA_2048 certificates can be issued.")
        try:
            from core import azure_keyvault_x509_core as x
        except ImportError:
            import azure_keyvault_x509_core as x     # type: ignore
        k = x.rsa_generate(2048)
        der, nb, na = x.build_certificate(k, f"CN={c['DomainName']}", names, round(valid / _DAY / 30.44), ["digitalSignature", "keyEncipherment"],
                                          ["1.3.6.1.5.5.7.3.1", "1.3.6.1.5.5.7.3.2"])
        c["_cert"] = x._pem("CERTIFICATE", der)
        c["_chain"] = ""
        c["_key"] = x._pem("PRIVATE KEY", x._pkcs8(k))
        c["Serial"] = _fmt_serial(int.from_bytes(hashlib.sha256(der).digest()[:16], "big"))
        c["SignatureAlgorithm"] = "SHA256WITHRSA"
        c["KeyUsages"] = ["DIGITAL_SIGNATURE", "KEY_ENCIPHERMENT"]
    c["NotBefore"] = now - 60
    c["NotAfter"] = now + valid
    c["IssuedAt"] = now
    c["EKU"] = ["TLS_WEB_SERVER_AUTHENTICATION", "TLS_WEB_CLIENT_AUTHENTICATION"]


def _fmt_serial(n: int) -> str:
    h = f"{n:x}"
    if len(h) % 2:
        h = "0" + h
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


_EKU_OID = {"TLS_WEB_SERVER_AUTHENTICATION": "1.3.6.1.5.5.7.3.1", "TLS_WEB_CLIENT_AUTHENTICATION": "1.3.6.1.5.5.7.3.2",
            "CODE_SIGNING": "1.3.6.1.5.5.7.3.3", "EMAIL_PROTECTION": "1.3.6.1.5.5.7.3.4", "TIME_STAMPING": "1.3.6.1.5.5.7.3.8",
            "OCSP_SIGNING": "1.3.6.1.5.5.7.3.9", "IPSEC_END_SYSTEM": "1.3.6.1.5.5.7.3.5", "IPSEC_TUNNEL": "1.3.6.1.5.5.7.3.6",
            "IPSEC_USER": "1.3.6.1.5.5.7.3.7"}


def _parse_import(cert_pem: bytes, key_pem: bytes, chain_pem: bytes):
    """Validate + extract the fields of an imported certificate. Returns a dict of record fields."""
    if not _have_crypto():
        raise _Err("ValidationException", "ImportCertificate needs the cryptography package, which this Vyomi substrate does not have.")
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from cryptography.x509.oid import ExtensionOID, NameOID
    try:
        cert = x509.load_pem_x509_certificate(cert_pem)
    except Exception:
        raise _Err("ValidationException", "The certificate field contains an invalid PEM-encoded certificate.")
    try:
        key = serialization.load_pem_private_key(key_pem, password=None)
    except TypeError:
        raise _Err("ValidationException", "The private key must not be encrypted with a passphrase.")
    except Exception:
        raise _Err("ValidationException", "The private key field contains an invalid PEM-encoded private key.")
    if chain_pem:
        try:
            if not x509.load_pem_x509_certificates(chain_pem):
                raise ValueError
        except Exception:
            raise _Err("ValidationException", "The certificate chain field contains an invalid PEM-encoded certificate chain.")
    pub = cert.public_key()
    fmt = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if pub.public_bytes(*fmt) != key.public_key().public_bytes(*fmt):
        raise _Err("ValidationException", "The private key does not match the public key of the certificate.")
    if isinstance(pub, rsa.RSAPublicKey):
        if pub.key_size not in (1024, 2048, 3072, 4096):
            raise _Err("ValidationException", f"RSA-{pub.key_size} keys are not supported by ACM.")
        alg = f"RSA_{pub.key_size}"
    elif isinstance(pub, ec.EllipticCurvePublicKey) and pub.curve.name in ("secp256r1", "secp384r1", "secp521r1"):
        alg = {"secp256r1": "EC_prime256v1", "secp384r1": "EC_secp384r1", "secp521r1": "EC_secp521r1"}[pub.curve.name]
    else:
        raise _Err("ValidationException", "The certificate public key algorithm is not supported by ACM.")
    cn = next((a.value for a in cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)), None)
    sans = []
    try:
        ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        sans = [d for d in ext.get_values_for_type(x509.DNSName)]
    except x509.ExtensionNotFound:
        pass
    domain = cn or (sans[0] if sans else None)
    if not domain:
        raise _Err("ValidationException", "The certificate has neither a common name nor a DNS subject alternative name.")
    names = [domain] + [s for s in sans if s.lower() != domain.lower()]
    kus, ekus = [], []
    try:
        ku = cert.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
        for attr, nm in (("digital_signature", "DIGITAL_SIGNATURE"), ("content_commitment", "NON_REPUDIATION"), ("key_encipherment", "KEY_ENCIPHERMENT"),
                         ("data_encipherment", "DATA_ENCIPHERMENT"), ("key_cert_sign", "KEY_CERTIFICATE_SIGNING"), ("crl_sign", "CRL_SIGNING")):
            if getattr(ku, attr):
                kus.append(nm)
        if ku.key_agreement:
            kus.append("KEY_AGREEMENT")
    except x509.ExtensionNotFound:
        pass
    try:
        rev = {v: k for k, v in _EKU_OID.items()}
        ekus = [rev.get(o.dotted_string, o.dotted_string) for o in cert.extensions.get_extension_for_oid(ExtensionOID.EXTENDED_KEY_USAGE).value]
    except x509.ExtensionNotFound:
        pass
    sig = cert.signature_hash_algorithm.name.upper() if cert.signature_hash_algorithm else "UNKNOWN"
    sig += "WITHRSA" if isinstance(pub, rsa.RSAPublicKey) else "WITHECDSA"
    issuer_cn = next((a.value for a in cert.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)), None) or cert.issuer.rfc4514_string()
    return {"DomainName": domain, "SubjectAlternativeNames": names, "_alg": alg, "NotBefore": cert.not_valid_before_utc.timestamp(),
            "NotAfter": cert.not_valid_after_utc.timestamp(), "Serial": _fmt_serial(cert.serial_number), "SignatureAlgorithm": sig,
            "KeyUsages": kus, "EKU": ekus, "Issuer": issuer_cn, "Subject": cert.subject.rfc4514_string()}


# ── helpers ───────────────────────────────────────────────────────────────────────────
def _blob(v, field) -> bytes:
    if not isinstance(v, str) or not v:
        raise _Err("ValidationException", f"{field} is required.")
    try:
        return base64.b64decode(v, validate=True)
    except Exception:
        raise _Err("ValidationException", f"{field} is not valid base64.")


def _arn(region, cid):
    return f"arn:aws:acm:{region}:{_ACCOUNT}:certificate/{cid}"


def _valid_domain(d, field="DomainName"):
    if not isinstance(d, str) or not d or len(d) > 253 or not _DOMAIN_RE.match(d) or any(len(p) > 63 for p in d.split(".")):
        raise _Err("ValidationException", f"{field} '{d}' is not a valid domain name.")
    if "*" in d[2:] if d.startswith("*.") else "*" in d:
        raise _Err("ValidationException", f"{field} '{d}': a wildcard is only allowed as the leftmost label.")


def _rec_hash(region, domain):
    h = hashlib.sha256(f"{_ACCOUNT}/{region}/{domain.lstrip('*.')}".encode()).hexdigest()
    base = domain[2:] if domain.startswith("*.") else domain
    return {"Name": f"_{h[:32]}.{base}.", "Type": "CNAME", "Value": f"_{h[32:64]}.acm-validations.aws."}


def _find(st, arn, region):
    m = _ARN_RE.match(arn or "")
    if not m:
        raise _Err("InvalidArnException", f"The ARN '{arn}' is not valid.")
    c = st["certs"].get(arn)
    if not c or (region and m.group(1) != region):
        raise _Err("ResourceNotFoundException", f"Could not find certificate {arn}.")
    return _tick(st, c)


def _tags_in(raw):
    out = {}
    for t in raw or []:
        k, v = t.get("Key"), t.get("Value")
        if not isinstance(k, str) or not k or len(k) > 128 or (v is not None and len(str(v)) > 256):
            raise _Err("InvalidTagException", "A tag key must be 1-128 characters and a value at most 256.")
        if k.lower().startswith("aws:"):
            raise _Err("InvalidTagException", f"Tag key '{k}' uses the reserved aws: prefix.")
        out[k] = v
    return out


def _put_tags(c, new):
    merged = dict(c["Tags"])
    merged.update(new)
    if len(merged) > _MAX_TAGS:
        raise _Err("TooManyTagsException", f"A certificate can have at most {_MAX_TAGS} tags.")
    c["Tags"] = merged


def _eligible(c):
    if c["Type"] == "IMPORTED" or c["Status"] != "ISSUED":
        return "INELIGIBLE"
    return "ELIGIBLE" if (c["InUseBy"] or (c.get("Options") or {}).get("Export") == "ENABLED" or c["Type"] == "PRIVATE" and c.get("_exportable")) else "INELIGIBLE"


def _tick(st, c):
    """Advance the lazy state machine for one record to the account clock."""
    now = _now(st)
    if c["Status"] == "PENDING_VALIDATION":
        if c["ValidationMethod"] == "DNS" and now >= c["CreatedAt"] + st.get("autoValidate", _AUTO_VALIDATE_SECONDS) and not c.get("_noauto"):
            _approve(st, c)
        elif now >= c["CreatedAt"] + _VALIDATION_TIMEOUT:
            c["Status"] = "VALIDATION_TIMED_OUT"
            c["FailureReason"] = "NO_AVAILABLE_CONTACTS" if c["ValidationMethod"] == "EMAIL" else "OTHER"
            for d in c["DomainValidationOptions"]:
                d["ValidationStatus"] = "FAILED"
    if c["Status"] == "ISSUED":
        _expiry_event(st, c, now)
        if now >= c["NotAfter"]:
            c["Status"] = "EXPIRED"
        elif c["Type"] != "IMPORTED" and _eligible(c) == "ELIGIBLE" and now >= c["NotAfter"] - _RENEW_WINDOW:
            r = c.get("RenewalSummary")
            if c["ValidationMethod"] == "EMAIL" and not c.get("_renewApproved"):
                c["RenewalSummary"] = {"RenewalStatus": "PENDING_VALIDATION", "DomainValidationOptions": [
                    {**d, "ValidationStatus": "PENDING_VALIDATION"} for d in c["DomainValidationOptions"]], "UpdatedAt": now}
            else:
                try:
                    _issue_material(st, c)
                except _Err:      # the private CA is gone/disabled/expired: renewal fails like on AWS
                    c["RenewalSummary"] = {"RenewalStatus": "FAILED", "RenewalStatusReason": "PCA_INVALID_STATE", "DomainValidationOptions": [
                        {**d, "ValidationStatus": "FAILED"} for d in c["DomainValidationOptions"]], "UpdatedAt": now}
                else:
                    c["RenewalSummary"] = {"RenewalStatus": "SUCCESS", "DomainValidationOptions": [
                        {**d, "ValidationStatus": "SUCCESS"} for d in c["DomainValidationOptions"]], "UpdatedAt": now}
                    c["_renewApproved"] = False
            del r
    return c


def _approve(st, c):
    now = _now(st)
    if c["Status"] == "PENDING_VALIDATION":
        for d in c["DomainValidationOptions"]:
            d["ValidationStatus"] = "SUCCESS"
        _issue_material(st, c)
        c["Status"] = "ISSUED"
        c["Issuer"] = "Amazon"
        c["Subject"] = f"CN={c['DomainName']}"
    elif c["Status"] == "ISSUED" and (c.get("RenewalSummary") or {}).get("RenewalStatus") == "PENDING_VALIDATION":
        c["_renewApproved"] = True
        _tick(st, c)
    del now


def _view(c):
    """CertificateDetail (omit unset fields, strip private underscore fields)."""
    d = {k: v for k, v in c.items() if not k.startswith("_") and k not in ("Tags", "EKU", "KeyUsages", "ValidationMethod", "Exportable")}
    d["KeyAlgorithm"] = _KEY_ALGS[c["_alg"]]
    d["KeyUsages"] = [{"Name": n} for n in c["KeyUsages"]]
    d["ExtendedKeyUsages"] = [{"Name": n, "OID": _EKU_OID.get(n, n)} for n in c["EKU"]]
    d["RenewalEligibility"] = _eligible(c)
    d["Options"] = c.get("Options") or {"CertificateTransparencyLoggingPreference": "ENABLED"}
    d["DomainValidationOptions"] = [{k: v for k, v in o.items() if not k.startswith("_")} for o in c["DomainValidationOptions"]]
    if c["Type"] == "IMPORTED":
        d.pop("DomainValidationOptions", None)
    if c.get("RenewalSummary"):
        d["RenewalSummary"] = c["RenewalSummary"]
    return {k: v for k, v in d.items() if v not in (None, "", [])} | ({"InUseBy": c["InUseBy"]} if True else {})


def _summary(c):
    sans = c["SubjectAlternativeNames"]
    d = {"CertificateArn": c["CertificateArn"], "DomainName": c["DomainName"], "SubjectAlternativeNameSummaries": sans[:100],
         "HasAdditionalSubjectAlternativeNames": len(sans) > 100, "Status": c["Status"], "Type": c["Type"], "KeyAlgorithm": _KEY_ALGS[c["_alg"]],
         "KeyUsages": c["KeyUsages"], "ExtendedKeyUsages": c["EKU"],
         "ExportOption": (c.get("Options") or {}).get("Export", "DISABLED"), "InUse": bool(c["InUseBy"]), "Exported": bool(c.get("_exported")),
         "RenewalEligibility": _eligible(c), "NotBefore": c.get("NotBefore"), "NotAfter": c.get("NotAfter"), "CreatedAt": c["CreatedAt"],
         "IssuedAt": c.get("IssuedAt"), "ImportedAt": c.get("ImportedAt"), "RevokedAt": c.get("RevokedAt")}
    return {k: v for k, v in d.items() if v is not None}


# ── expiry events + Config data ────────────────────────────────────────────────────
def days_to_expiry(st, c) -> int | None:
    if not c.get("NotAfter"):
        return None
    return int((c["NotAfter"] - _now(st)) // _DAY)


def _expiry_event(st, c, now):
    """ACM Certificate Approaching Expiration: once per account-clock day, from DaysBeforeExpiry days before NotAfter."""
    sink = _BOUND["sink"]
    if not sink or not c.get("NotAfter") or now >= c["NotAfter"]:
        return
    threshold = (st["config"].get("ExpiryEvents") or {}).get("DaysBeforeExpiry", 45)
    left = days_to_expiry(st, c)
    day = int(now // _DAY)
    if left is None or (c["NotAfter"] - now) > threshold * _DAY:
        return
    if c.get("_expiryEventDay") == day:
        return
    c["_expiryEventDay"] = day
    try:
        sink([{"Source": "aws.acm", "DetailType": "ACM Certificate Approaching Expiration", "Resources": [c["CertificateArn"]],
               "Detail": json.dumps({"DaysToExpiry": left, "CommonName": c["DomainName"]})}])
    except Exception:
        pass
    st.setdefault("expiryEvents", []).append({"CertificateArn": c["CertificateArn"], "DaysToExpiry": left, "At": now})
    del st["expiryEvents"][:-200]


def expiry_report(store, region=None) -> list:
    """Data an AWS Config acm-certificate-expiration-check rule needs (one row per certificate)."""
    st = _st(store)
    thr = (st["config"].get("ExpiryEvents") or {}).get("DaysBeforeExpiry", 45)
    out = []
    for c in list(st["certs"].values()):
        if region and _ARN_RE.match(c["CertificateArn"]).group(1) != region:
            continue
        _tick(st, c)
        d = days_to_expiry(st, c)
        row = {"CertificateArn": c["CertificateArn"], "DomainName": c["DomainName"], "Status": c["Status"], "Type": c["Type"],
               "InUse": bool(c["InUseBy"]), "RenewalEligibility": _eligible(c), "NotAfter": c.get("NotAfter"), "DaysToExpiry": d,
               "DaysBeforeExpiryThreshold": thr}
        row["Compliant"] = c["Status"] not in ("EXPIRED", "REVOKED") and (d is None or d > thr)
        out.append({k: v for k, v in row.items() if v is not None})
    return out


# ── attaching certificates to services ─────────────────────────────────────────────
class CertError(Exception):
    """kind: notfound | notissued | notcovered (consumers map to their own error codes)."""
    def __init__(self, kind, msg):
        super().__init__(msg)
        self.kind, self.msg = kind, msg


def _covers(c, host):
    host = host.lower().rstrip(".")
    for n in [c["DomainName"]] + list(c["SubjectAlternativeNames"]):
        n = n.lower()
        if n == host or (n.startswith("*.") and host.count(".") == n.count(".") and host.endswith(n[1:])):
            return True
    return False


def validate_certificate(arn, *, store=None, region=None, hosts=()):
    """Check an ACM certificate ARN a service wants to attach. Non-ACM ARNs (IAM server certificates) and an unbound runtime pass.
    Raises CertError(notfound|notissued|notcovered)."""
    m = _ARN_RE.match(arn) if isinstance(arn, str) else None
    store = store or _BOUND["store"]
    if not m and store is not None and isinstance(arn, str) and re.match(r"^arn:aws[a-z-]*:acm:", arn):
        raise CertError("notfound", f"Certificate '{arn}' not found" + (f" in {region}" if region else ""))   # an ACM ARN that is no certificate id at all
    if not m or store is None:
        return
    st = _st(store)
    c = st["certs"].get(arn)
    if not c or (region and m.group(1) != region):
        raise CertError("notfound", f"Certificate '{arn}' not found" + (f" in {region}" if region else ""))
    _tick(st, c)
    if c["Status"] != "ISSUED":
        raise CertError("notissued", f"Certificate '{arn}' is {c['Status']}; only ISSUED certificates can be attached to a service.")
    for h in hosts:
        if h and not _covers(c, h):
            raise CertError("notcovered", f"Certificate '{arn}' does not cover the host name '{h}'.")


def sync_usage(key, display_arn, cert_arns, *, store=None) -> None:
    """Record that resource `key` (displayed in InUseBy as `display_arn`) uses exactly `cert_arns` (empty = released)."""
    store = store or _BOUND["store"]
    if store is None:
        return
    st = _st(store)
    want = set(a for a in cert_arns if a)
    changed = False
    for arn, c in st["certs"].items():
        uses = c.setdefault("_uses", {})
        if arn in want:
            if uses.get(key) != display_arn:
                uses[key] = display_arn
                changed = True
        elif key in uses:
            del uses[key]
            changed = True
        _recompute(c)
    if changed:
        store.persist()


def _recompute(c):
    seen = []
    for a in list(c.get("_manual", [])) + list(c.get("_uses", {}).values()):
        if a not in seen:
            seen.append(a)
    c["InUseBy"] = seen


# ── operations ────────────────────────────────────────────────────────────────────────
def _request(st, p, region):
    domain = p.get("DomainName")
    _valid_domain(domain)
    vm = p.get("ValidationMethod", "DNS")
    if vm not in ("DNS", "EMAIL"):
        raise _Err("ValidationException", f"ValidationMethod '{vm}' is not supported: use DNS or EMAIL.")
    tok = p.get("IdempotencyToken")
    if tok is not None and (not isinstance(tok, str) or not re.match(r"^\w+$", tok) or len(tok) > 32):
        raise _Err("ValidationException", "IdempotencyToken must be 1-32 word characters.")
    if tok and (region, tok) and f"{region}/{tok}" in st["tokens"] and st["tokens"][f"{region}/{tok}"] in st["certs"]:
        return {"CertificateArn": st["tokens"][f"{region}/{tok}"]}
    names = [domain]
    for s in p.get("SubjectAlternativeNames") or []:
        _valid_domain(s, "SubjectAlternativeNames entry")
        if s.lower() not in [n.lower() for n in names]:
            names.append(s)
    if len(names) > _MAX_NAMES:
        raise _Err("LimitExceededException", f"A certificate can have at most {_MAX_NAMES} domain names.")
    alg = p.get("KeyAlgorithm") or "RSA_2048"
    if alg not in _REQ_KEY_ALGS:
        raise _Err("ValidationException", f"KeyAlgorithm '{alg}' is not supported for requested certificates.")
    pca = p.get("CertificateAuthorityArn")
    if pca and not _PCA_RE.match(pca):
        raise _Err("InvalidArnException", f"The certificate authority ARN '{pca}' is not valid.")
    if pca and _have_crypto() and _the_store() is not None:
        try:
            from core import acm_pca_core as _pcac
        except ImportError:
            import acm_pca_core as _pcac        # type: ignore
        try:
            _pcac.ca_for_acm(_the_store(), pca)
        except _pcac._Err as e:
            raise _Err("InvalidArnException" if e.code == "ResourceNotFoundException" else "InvalidParameterException", e.msg)
    opts = p.get("Options") or {}
    if opts.get("CertificateTransparencyLoggingPreference") not in (None, "ENABLED", "DISABLED"):
        raise _Err("ValidationException", "CertificateTransparencyLoggingPreference must be ENABLED or DISABLED.")
    if opts.get("Export") not in (None, "ENABLED", "DISABLED"):
        raise _Err("ValidationException", "Export must be ENABLED or DISABLED.")
    ovr = {}
    for o in p.get("DomainValidationOptions") or []:
        if o.get("DomainName") not in names:
            raise _Err("InvalidDomainValidationOptionsException", f"DomainValidationOptions refers to {o.get('DomainName')}, which is not in the certificate.")
        vd = o.get("ValidationDomain")
        dn = o["DomainName"].lstrip("*.")
        if vd and not (dn == vd or dn.endswith("." + vd)):
            raise _Err("InvalidDomainValidationOptionsException", f"ValidationDomain {vd} must be {dn} or a parent of it.")
        ovr[o["DomainName"]] = vd
    tags = _tags_in(p.get("Tags"))
    cid = str(uuid.uuid4())
    arn = _arn(region, cid)
    now = _now(st)
    private = bool(pca)
    c = {"CertificateArn": arn, "DomainName": domain, "SubjectAlternativeNames": names, "Status": "PENDING_VALIDATION", "Type": "PRIVATE" if private else "AMAZON_ISSUED",
         "CreatedAt": now, "InUseBy": [], "Tags": tags, "ValidationMethod": vm, "_alg": alg,
         "Options": {"CertificateTransparencyLoggingPreference": opts.get("CertificateTransparencyLoggingPreference", "ENABLED"),
                     **({"Export": opts["Export"]} if opts.get("Export") else {})},
         "KeyUsages": [], "EKU": [], "Issuer": "Amazon", "DomainValidationOptions": []}
    if private:
        c["CertificateAuthorityArn"] = pca
        c["Options"].pop("CertificateTransparencyLoggingPreference", None)
    if p.get("ManagedBy"):
        c["ManagedBy"] = p["ManagedBy"]
    for n in names:
        base = n[2:] if n.startswith("*.") else n
        o = {"DomainName": n, "ValidationStatus": "PENDING_VALIDATION", "ValidationMethod": vm}
        if vm == "DNS":
            o["ResourceRecord"] = _rec_hash(region, n)
            o["ValidationDomain"] = ovr.get(n) or n
        else:
            vd = ovr.get(n) or base
            o["ValidationDomain"] = vd
            o["ValidationEmails"] = [f"{u}@{vd}" for u in ("administrator", "hostmaster", "postmaster", "webmaster", "admin")]
        c["DomainValidationOptions"].append(o)
    if private:
        for o in c["DomainValidationOptions"]:
            o.pop("ResourceRecord", None)
            o.pop("ValidationEmails", None)
            o["ValidationStatus"] = "SUCCESS"
        c["ValidationMethod"] = "DNS"
        c["Status"] = "PENDING_VALIDATION"
        _issue_material(st, c)
        c["Status"] = "ISSUED"
        c["Issuer"] = "PrivateCA"
        c["Subject"] = f"CN={domain}"
        c["DomainValidationOptions"] = []
        c["_exportable"] = True
    st["certs"][arn] = c
    if tok:
        st["tokens"][f"{region}/{tok}"] = arn
    return {"CertificateArn": arn}


def _import(st, p, region):
    cert_pem, key_pem = _blob(p.get("Certificate"), "Certificate"), _blob(p.get("PrivateKey"), "PrivateKey")
    chain_pem = _blob(p["CertificateChain"], "CertificateChain") if p.get("CertificateChain") else b""
    f = _parse_import(cert_pem, key_pem, chain_pem)
    now = _now(st)
    arn = p.get("CertificateArn")
    tags = _tags_in(p.get("Tags"))
    if arn:
        c = _find(st, arn, region)
        if c["Type"] != "IMPORTED":
            raise _Err("ValidationException", "Only imported certificates can be re-imported.")
        if tags:
            raise _Err("InvalidParameterException", "Tags cannot be supplied when re-importing; use AddTagsToCertificate.")
    else:
        cid = str(uuid.uuid4())
        arn = _arn(region, cid)
        c = {"CertificateArn": arn, "CreatedAt": now, "InUseBy": [], "Tags": tags, "Type": "IMPORTED", "ValidationMethod": "DNS", "DomainValidationOptions": []}
        st["certs"][arn] = c
    c.update(f)
    c.update({"_cert": cert_pem.decode(), "_chain": chain_pem.decode(), "_key": key_pem.decode(), "ImportedAt": now,
              "Status": "EXPIRED" if f["NotAfter"] <= now else "ISSUED", "Options": {"CertificateTransparencyLoggingPreference": "DISABLED"}})
    return {"CertificateArn": arn}


def _export(st, p, region):
    c = _find(st, p.get("CertificateArn"), region)
    if c["Type"] == "IMPORTED":
        raise _Err("ValidationException", "Imported certificates cannot be exported.")
    if not (c["Type"] == "PRIVATE" or (c.get("Options") or {}).get("Export") == "ENABLED"):
        raise _Err("ValidationException", "This certificate is not exportable: request it with Options.Export=ENABLED or from a private CA.")
    if c["Status"] != "ISSUED":
        raise _Err("RequestInProgressException", "The certificate request is in process and the certificate is not yet available.")
    pw = _blob(p.get("Passphrase"), "Passphrase")
    if not (4 <= len(pw) <= 128):
        raise _Err("ValidationException", "Passphrase must be 4-128 bytes.")
    if not _have_crypto():
        raise _Err("ValidationException", "ExportCertificate needs the cryptography package, which this Vyomi substrate does not have.")
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(c["_key"].encode(), password=None)
    enc = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(pw)).decode()
    c["_exported"] = True
    return {"Certificate": c["_cert"], "CertificateChain": c["_chain"], "PrivateKey": enc}


def _paginate(items, p, token_field="NextToken", size_field="MaxItems", default=1000):
    n = p.get(size_field) or default
    if not isinstance(n, int) or n < 1 or n > 1000:
        raise _Err("ValidationException", f"{size_field} must be between 1 and 1000.")
    try:
        start = int(p.get(token_field) or 0)
    except ValueError:
        raise _Err("InvalidParameterException", "NextToken is not valid.")
    page = items[start:start + n]
    return page, (str(start + n) if start + n < len(items) else None)


def _list(st, p, region):
    sts = p.get("CertificateStatuses")
    inc = p.get("Includes") or {}
    kt = inc.get("keyTypes")
    cs = [_tick(st, c) for c in st["certs"].values() if _ARN_RE.match(c["CertificateArn"]).group(1) == region]
    if sts:
        cs = [c for c in cs if c["Status"] in sts]
    if kt:
        cs = [c for c in cs if c["_alg"] in kt]
    if inc.get("keyUsage"):
        cs = [c for c in cs if set(inc["keyUsage"]) <= set(c["KeyUsages"])]
    if inc.get("extendedKeyUsage"):
        cs = [c for c in cs if set(inc["extendedKeyUsage"]) <= set(c["EKU"])]
    cs.sort(key=lambda c: c["CreatedAt"], reverse=(p.get("SortOrder") == "DESCENDING"))
    page, nxt = _paginate(cs, p)
    out = {"CertificateSummaryList": [_summary(c) for c in page]}
    if nxt:
        out["NextToken"] = nxt
    return out


def _tag_list(c):
    return [({"Key": k, "Value": v} if v is not None else {"Key": k}) for k, v in c["Tags"].items()]


# ── newer ACM operations (botocore acm model): tags for non-certificate resources, domain validations, revocation, search ──────────────
_REVOKE_REASONS = ("UNSPECIFIED", "KEY_COMPROMISE", "CA_COMPROMISE", "AFFILIATION_CHANGED", "SUPERCEDED", "SUPERSEDED", "CESSATION_OF_OPERATION",
                   "CERTIFICATE_HOLD", "REMOVE_FROM_CRL", "PRIVILEGE_WITHDRAWN", "A_A_COMPROMISE")
_ACM_ARN_RE = re.compile(r"^arn:aws[a-z-]*:acm:([a-z0-9-]+):(\d{12}):([a-z\-]+)/(.+)$")
_ACME_FAMILY = ("Acme", "Member", "Inventory")


def _resource_tags_arn(arn):
    """TagResource / UntagResource / ListTagsForResource exist for the NON-certificate ACM resource types (ACME endpoints, ACME domain validations, ...).
    Vyomi has no such resources, so a well-formed ACM ARN of another type is ResourceNotFoundException and a certificate ARN is rejected like AWS does."""
    m = _ACM_ARN_RE.match(arn) if isinstance(arn, str) else None
    if not m:
        raise _Err("ValidationException", f"The ARN '{arn}' is not a valid ACM resource ARN.")
    if m.group(3) == "certificate":
        raise _Err("ValidationException", "For certificates use AddTagsToCertificate, RemoveTagsFromCertificate and ListTagsForCertificate.")
    raise _Err("ResourceNotFoundException", f"Resource {arn} does not exist (Vyomi implements no ACM resource type other than certificates).")


def _revoke(st, c, p):
    reason = p.get("RevocationReason")
    if reason not in _REVOKE_REASONS:
        raise _Err("ValidationException", "RevocationReason must be one of " + ", ".join(_REVOKE_REASONS) + ".")
    if c["Status"] == "REVOKED":
        raise _Err("ConflictException", f"Certificate {c['CertificateArn']} is already revoked.")
    if c["Type"] != "AMAZON_ISSUED":
        raise _Err("ValidationException", "Only public certificates issued by ACM can be revoked (imported certificates are revoked at their CA, private certificates through AWS Private CA).")
    if c["Status"] != "ISSUED":
        raise _Err("ValidationException", f"Only ISSUED certificates can be revoked; this certificate is {c['Status']}.")
    if not c.get("_exported"):
        raise _Err("ValidationException", "ACM can only revoke certificates that have been previously exported (ExportCertificate).")
    if c["InUseBy"]:
        raise _Err("ResourceInUseException", f"Certificate {c['CertificateArn']} is in use by {', '.join(c['InUseBy'])}.")
    c["Status"], c["RevokedAt"], c["RevocationReason"] = "REVOKED", _now(st), reason
    if c.get("RenewalSummary"):
        c["RenewalSummary"] = None
    return {"CertificateArn": c["CertificateArn"]}


def _domain_validations(st, c, p):
    items = []
    for o in c.get("DomainValidationOptions") or []:
        cfg = {"ValidationMethod": o.get("ValidationMethod") or c["ValidationMethod"], "ValidationStatus": o["ValidationStatus"]}
        if o.get("ResourceRecord"):
            cfg["ValidationChallenge"] = {"DnsValidationChallenge": {"ResourceRecord": o["ResourceRecord"]}}
        elif o.get("ValidationEmails"):
            cfg["ValidationChallenge"] = {"EmailValidationChallenge": {"ValidationEmails": o["ValidationEmails"], "ValidationDomain": o.get("ValidationDomain")}}
        items.append({"DomainName": o["DomainName"], "ActiveValidationConfiguration": cfg})
    page, nxt = _paginate(items, p)
    return {"DomainValidationSummaryList": page, **({"NextToken": nxt} if nxt else {})}


def _cert_x509(c):
    cn = c["DomainName"] if c["Type"] != "IMPORTED" else (str(c.get("Subject") or "").split("CN=")[-1].split(",")[0] or c["DomainName"])
    return {"Issuer": {"CommonName": str(c.get("Issuer") or "")}, "Subject": {"CommonName": cn}, "SubjectAlternativeNames": [{"DnsName": n} for n in c["SubjectAlternativeNames"]],
            "ExtendedKeyUsages": list(c["EKU"]), "KeyAlgorithm": c["_alg"], "KeyUsages": list(c["KeyUsages"]), "SerialNumber": c.get("Serial") or "",
            **({"NotAfter": c["NotAfter"]} if c.get("NotAfter") is not None else {}), **({"NotBefore": c["NotBefore"]} if c.get("NotBefore") is not None else {})}


def _cert_meta(c):
    return {k: v for k, v in {
        "CreatedAt": c.get("CreatedAt"), "Exported": bool(c.get("_exported")), "ImportedAt": c.get("ImportedAt"), "InUse": bool(c["InUseBy"]), "IssuedAt": c.get("IssuedAt"),
        "RenewalEligibility": _eligible(c), "RevokedAt": c.get("RevokedAt"), "Status": c["Status"], "RenewalStatus": (c.get("RenewalSummary") or {}).get("RenewalStatus"),
        "Type": c["Type"], "ExportOption": (c.get("Options") or {}).get("Export", "DISABLED"), "ManagedBy": c.get("ManagedBy"),
        "ValidationMethod": c["ValidationMethod"] if c["Type"] != "IMPORTED" else None, "CertificateKeyPairOrigin": "CUSTOMER_PROVIDED" if c["Type"] == "IMPORTED" else "AWS_MANAGED"}.items() if v is not None}


def _str_filter(f, val):
    v, op = f.get("Value"), f.get("ComparisonOperator", "EQUALS")
    if not isinstance(v, str) or op not in ("EQUALS", "CONTAINS"):
        raise _Err("ValidationException", "A name filter needs a Value and a ComparisonOperator of EQUALS or CONTAINS.")
    return (v.lower() == str(val).lower()) if op == "EQUALS" else (v.lower() in str(val).lower())


def _range_ok(rng, t):
    if t is None:
        return False
    return (rng.get("Start") is None or t >= rng["Start"]) and (rng.get("End") is None or t <= rng["End"])


def _match_filter(f, c):
    if f.get("CertificateArn") is not None and c["CertificateArn"] != f["CertificateArn"]:
        return False
    x = f.get("X509AttributeFilter") or {}
    xa = _cert_x509(c)
    for k, v in x.items():
        if k == "Subject":
            if not _str_filter((v or {}).get("CommonName") or {}, xa["Subject"]["CommonName"]):
                return False
        elif k == "SubjectAlternativeName":
            if not any(_str_filter((v or {}).get("DnsName") or {}, n["DnsName"]) for n in xa["SubjectAlternativeNames"]):
                return False
        elif k == "ExtendedKeyUsage":
            if v not in xa["ExtendedKeyUsages"] and not (v == "NONE" and not xa["ExtendedKeyUsages"]) and v != "ANY":
                return False
        elif k == "KeyUsage":
            if v not in xa["KeyUsages"] and v != "ANY":
                return False
        elif k == "KeyAlgorithm":
            if v != xa["KeyAlgorithm"]:
                return False
        elif k == "SerialNumber":
            if str(v).lower().replace(":", "") != str(xa["SerialNumber"]).lower().replace(":", ""):
                return False
        elif k in ("NotAfter", "NotBefore"):
            if not _range_ok(v or {}, xa.get(k)):
                return False
        else:
            raise _Err("ValidationException", f"X509AttributeFilter.{k} is not a valid filter.")
    md = _cert_meta(c)
    for k, v in (f.get("AcmCertificateMetadataFilter") or {}).items():
        if md.get(k) != v:
            return False
    return True


def _eval_stmt(stmt, c, depth=0):
    if depth > 8:
        raise _Err("ValidationException", "The filter statement is nested too deeply.")
    keys = [k for k in ("And", "Or", "Not", "Filter") if stmt.get(k) is not None]
    if len(keys) != 1:
        raise _Err("ValidationException", "A FilterStatement needs exactly one of And, Or, Not or Filter.")
    k = keys[0]
    if k == "And":
        return all(_eval_stmt(s, c, depth + 1) for s in stmt["And"])
    if k == "Or":
        return any(_eval_stmt(s, c, depth + 1) for s in stmt["Or"])
    if k == "Not":
        return not _eval_stmt(stmt["Not"], c, depth + 1)
    return _match_filter(stmt["Filter"], c)


_SEARCH_SORT = {"CREATED_AT": lambda c: c["CreatedAt"], "NOT_AFTER": lambda c: c.get("NotAfter") or 0, "NOT_BEFORE": lambda c: c.get("NotBefore") or 0,
                "STATUS": lambda c: c["Status"], "TYPE": lambda c: c["Type"], "KEY_ALGORITHM": lambda c: c["_alg"], "CERTIFICATE_ARN": lambda c: c["CertificateArn"],
                "COMMON_NAME": lambda c: c["DomainName"], "REVOKED_AT": lambda c: c.get("RevokedAt") or 0, "ISSUED_AT": lambda c: c.get("IssuedAt") or 0,
                "IMPORTED_AT": lambda c: c.get("ImportedAt") or 0, "EXPORT_OPTION": lambda c: (c.get("Options") or {}).get("Export", "DISABLED"),
                "VALIDATION_METHOD": lambda c: c["ValidationMethod"], "IN_USE": lambda c: bool(c["InUseBy"]), "EXPORTED": lambda c: bool(c.get("_exported")),
                "RENEWAL_ELIGIBILITY": lambda c: _eligible(c), "RENEWAL_STATUS": lambda c: (c.get("RenewalSummary") or {}).get("RenewalStatus", ""),
                "MANAGED_BY": lambda c: c.get("ManagedBy", ""), "ACME_ENDPOINT_ARN": lambda c: "", "ACME_ACCOUNT_ID": lambda c: "", "CERTIFICATE_KEY_PAIR_ORIGIN": lambda c: "AWS_MANAGED"}


def _search(st, p, region):
    stmt = p.get("FilterStatement")
    if not isinstance(stmt, dict):
        raise _Err("ValidationException", "FilterStatement is required.")
    n = p.get("MaxResults", 100)
    if not isinstance(n, int) or not 1 <= n <= 500:
        raise _Err("ValidationException", "MaxResults must be between 1 and 500.")
    sb = p.get("SortBy")
    if sb is not None and sb not in _SEARCH_SORT:
        raise _Err("ValidationException", f"SortBy {sb} is not valid.")
    if p.get("SortOrder") not in (None, "ASCENDING", "DESCENDING"):
        raise _Err("ValidationException", "SortOrder must be ASCENDING or DESCENDING.")
    cs = [_tick(st, c) for c in st["certs"].values() if _ARN_RE.match(c["CertificateArn"]).group(1) == region]
    cs = [c for c in cs if _eval_stmt(stmt, c)]
    cs.sort(key=_SEARCH_SORT[sb or "CREATED_AT"], reverse=(p.get("SortOrder") == "DESCENDING"))
    try:
        start = int(p.get("NextToken") or 0)
    except ValueError:
        raise _Err("ValidationException", "NextToken is not valid.")
    page = cs[start:start + n]
    out = {"Results": [{"CertificateArn": c["CertificateArn"], "X509Attributes": _cert_x509(c), "CertificateMetadata": {"AcmCertificateMetadata": _cert_meta(c)}} for c in page]}
    if start + n < len(cs):
        out["NextToken"] = str(start + n)
    return out


def handle_op(st, op, p, region):
    if op == "RequestCertificate":
        return _request(st, p, region)
    if op == "ImportCertificate":
        return _import(st, p, region)
    if op == "ListCertificates":
        return _list(st, p, region)
    if op == "GetAccountConfiguration":
        return dict(st["config"])
    if op == "PutAccountConfiguration":
        if not p.get("IdempotencyToken"):
            raise _Err("ValidationException", "IdempotencyToken is required.")
        d = (p.get("ExpiryEvents") or {}).get("DaysBeforeExpiry")
        if d is None:
            raise _Err("ValidationException", "ExpiryEvents.DaysBeforeExpiry is required.")
        if not isinstance(d, int) or not 1 <= d <= 45:
            raise _Err("ValidationException", "DaysBeforeExpiry must be between 1 and 45.")
        st["config"] = {"ExpiryEvents": {"DaysBeforeExpiry": d}}
        return {}
    if op == "VyomiAdvanceTime":      # Vyomi-only: move the account clock so expiry/renewal/timeouts can be exercised
        d = p.get("Days")
        if not isinstance(d, (int, float)) or d < 0:
            raise _Err("ValidationException", "Days must be a non-negative number.")
        st["offset"] = st.get("offset", 0) + d * _DAY
        for c in st["certs"].values():
            _tick(st, c)
        return {"OffsetDays": st["offset"] / _DAY}
    if op == "VyomiGetExpiryReport":     # Vyomi-only: the data an AWS Config acm-certificate-expiration-check rule evaluates
        return {"Certificates": expiry_report(_the_store(), region), "DaysBeforeExpiry": st["config"]["ExpiryEvents"]["DaysBeforeExpiry"]}
    if op == "VyomiListExpiryEvents":    # Vyomi-only: the expiry events emitted so far (also delivered to EventBridge)
        return {"Events": list(st.get("expiryEvents", []))}
    if op == "VyomiSetAutoValidateSeconds":     # Vyomi-only: simulated DNS propagation delay (0 = issue at once, large = stay pending)
        s = p.get("Seconds")
        if not isinstance(s, (int, float)) or s < 0:
            raise _Err("ValidationException", "Seconds must be a non-negative number.")
        st["autoValidate"] = s
        return {}
    if op in ("TagResource", "UntagResource", "ListTagsForResource"):
        _resource_tags_arn(p.get("ResourceArn"))
    if op == "SearchCertificates":
        return _search(st, p, region)
    if any(f in op for f in _ACME_FAMILY) and not op.startswith("Vyomi"):
        raise _Err("UnknownOperationException", f"{op} is in the ACM service model but Vyomi does not implement it: ACME endpoints (managed ACME servers), "
                   "organization member-certificate operations and the certificate inventory are not simulated.")
    arn = p.get("CertificateArn")
    c = _find(st, arn, region)
    if op == "RevokeCertificate":
        return _revoke(st, c, p)
    if op == "ListCertificateDomainValidations":
        return _domain_validations(st, _tick(st, c), p)
    if op == "DescribeCertificate":
        return {"Certificate": _view(c)}
    if op == "GetCertificate":
        if c["Status"] != "ISSUED" and c["Status"] != "EXPIRED":
            raise _Err("RequestInProgressException", "The certificate request is in process and the certificate is not yet available.")
        out = {"Certificate": c["_cert"]}
        if c["_chain"]:
            out["CertificateChain"] = c["_chain"]
        return out
    if op == "ExportCertificate":
        return _export(st, p, region)
    if op == "DeleteCertificate":
        if c["InUseBy"]:
            raise _Err("ResourceInUseException", f"Certificate {arn} is in use by {', '.join(c['InUseBy'])}.")
        del st["certs"][arn]
        return {}
    if op == "AddTagsToCertificate":
        _put_tags(c, _tags_in(p.get("Tags")))
        return {}
    if op == "RemoveTagsFromCertificate":
        for t in p.get("Tags") or []:
            k = t.get("Key")
            if k in c["Tags"] and (t.get("Value") is None or c["Tags"][k] == t.get("Value")):
                del c["Tags"][k]
        return {}
    if op == "ListTagsForCertificate":
        return {"Tags": _tag_list(c)}
    if op == "UpdateCertificateOptions":
        o = p.get("Options") or {}
        if c["Type"] == "IMPORTED":
            raise _Err("ValidationException", "Options cannot be changed on imported certificates.")
        if o.get("Export") == "DISABLED" and (c.get("Options") or {}).get("Export") == "ENABLED":
            raise _Err("ValidationException", "Export cannot be disabled once enabled.")
        cur = c.setdefault("Options", {})
        for k in ("CertificateTransparencyLoggingPreference", "Export"):
            if k in o:
                if o[k] not in ("ENABLED", "DISABLED"):
                    raise _Err("ValidationException", f"{k} must be ENABLED or DISABLED.")
                cur[k] = o[k]
        return {}
    if op == "RenewCertificate":
        if c["Type"] != "PRIVATE":
            raise _Err("ValidationException", "Only exportable private certificates can be renewed on demand.")
        if c["Status"] != "ISSUED":
            raise _Err("InvalidStateException", "Only an ISSUED certificate can be renewed.")
        _issue_material(st, c)
        c["RenewalSummary"] = {"RenewalStatus": "SUCCESS", "DomainValidationOptions": [], "UpdatedAt": _now(st)}
        return {}
    if op == "ResendValidationEmail":
        if c["ValidationMethod"] != "EMAIL" or c["Status"] != "PENDING_VALIDATION":
            raise _Err("InvalidStateException", "A validation email can only be resent for an EMAIL-validated certificate that is pending validation.")
        d = p.get("Domain")
        vd = p.get("ValidationDomain")
        o = next((x for x in c["DomainValidationOptions"] if x["DomainName"] == d), None)
        if not o:
            raise _Err("InvalidDomainValidationOptionsException", f"{d} is not a domain of this certificate.")
        if not vd or not (d.lstrip("*.") == vd or d.lstrip("*.").endswith("." + vd)):
            raise _Err("InvalidDomainValidationOptionsException", f"ValidationDomain {vd} must be {d} or a parent of it.")
        c["_emailsSent"] = c.get("_emailsSent", 1) + 1
        return {}
    if op == "VyomiApproveCertificate":     # Vyomi-only: the approver clicks the validation e-mail link / the DNS record resolves now
        _approve(st, c)
        return {"Status": c["Status"]}
    if op in ("VyomiAssociateCertificate", "VyomiDisassociateCertificate"):     # Vyomi-only: a service (ELB/CloudFront/API Gateway) uses the certificate
        ra = p.get("ResourceArn")
        if not isinstance(ra, str) or not ra.startswith("arn:aws:"):
            raise _Err("ValidationException", "ResourceArn must be an ARN.")
        if op == "VyomiAssociateCertificate":
            if c["Status"] != "ISSUED":
                raise _Err("InvalidStateException", "Only an ISSUED certificate can be used by a service.")
            if ra not in c.setdefault("_manual", []):
                c["_manual"].append(ra)
        elif ra in c.get("_manual", []):
            c["_manual"].remove(ra)
        _recompute(c)
        return {"InUseBy": c["InUseBy"]}
    raise _Err("UnknownOperationException", f"Unknown operation {op}.")


def associate_usage(store, arn: str, resource_arn: str) -> None:
    """In-process hook for the services that consume a certificate (ELB listeners, CloudFront, API Gateway domain names)."""
    c = _st(store)["certs"].get(arn)
    if c and resource_arn not in c.setdefault("_manual", []):
        c["_manual"].append(resource_arn)
        _recompute(c)
        store.persist()


# Error codes the botocore model does not list for an operation are reported with the nearest modeled code (checked by
# tests/conformance/test_acm_pca_attach_shield_attacks.py against the service model).
_MODELED = {("ListCertificateDomainValidations", "InvalidArnException"): "InvalidArgsException",
            ("RequestCertificate", "ValidationException"): "InvalidParameterException",
            ("RenewCertificate", "InvalidStateException"): "ValidationException"}


def handle(store, target: str, body: bytes, region: str = _REGION):
    op = (target or "").split(".", 1)[-1]
    try:
        p = json.loads(body) if body else {}
        if not isinstance(p, dict):
            raise ValueError
    except ValueError:
        return _fail("SerializationException", "The request body must be a JSON object.")
    st = _st(store)
    _BOUND["cur"] = store
    try:
        out = handle_op(st, op, p, region or _REGION)
    except _Err as e:
        return _fail(_MODELED.get((op, e.code), e.code), e.msg, e.status if e.status != 400 else 400)
    store.persist()
    return _json(200, out)
