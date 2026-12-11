# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Certificate Authority Service (privateca.googleapis.com v1) behavior engine - substrate-free, state lives in the account bag.

CA pools (tier, issuance policy, publishing options), certificate authorities (self-signed roots and subordinates: CSR fetch + activate),
certificates (from a CSR or from a public key + subject config) and revocation with a signed X.509 CRL. Every certificate, CA and CRL is
REAL DER X.509 that `openssl verify` / `openssl crl` accept: the DER is assembled here; keys and signatures come from the pure-Python
ECDSA P-256 in gcp_binauthz_core (works on Pyodide/Nano) and, when the `cryptography` module is present, RSA and P-384 as well.
Not modelled: Cloud KMS-backed CA keys (keys are kept in the simulator state), certificate templates beyond predefinedValues storage, IAM
conditions on pools, CMEK, import/export of CA bundles.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import time
import uuid

try:
    from core import gcp_binauthz_core as _ba
except ImportError:  # pragma: no cover - Pyodide flat layout
    import gcp_binauthz_core as _ba  # type: ignore

try:  # optional: RSA + P-384
    from cryptography.hazmat.primitives import hashes as _h, serialization as _ser
    from cryptography.hazmat.primitives.asymmetric import ec as _ec, rsa as _rsa, padding as _pad
    HAVE_CRYPTO = True
except Exception:  # pragma: no cover
    HAVE_CRYPTO = False

ALGS = ("EC_P256_SHA256", "EC_P384_SHA384", "RSA_PKCS1_2048_SHA256", "RSA_PKCS1_3072_SHA256", "RSA_PKCS1_4096_SHA256")
_NOCRYPTO_ALGS = ("EC_P256_SHA256",)
REASONS = ("REVOCATION_REASON_UNSPECIFIED", "KEY_COMPROMISE", "CERTIFICATE_AUTHORITY_COMPROMISE", "AFFILIATION_CHANGED", "SUPERSEDED",
           "CESSATION_OF_OPERATION", "CERTIFICATE_HOLD", "PRIVILEGE_WITHDRAWN", "ATTRIBUTE_AUTHORITY_COMPROMISE")
_REASON_CODE = {"REVOCATION_REASON_UNSPECIFIED": 0, "KEY_COMPROMISE": 1, "CERTIFICATE_AUTHORITY_COMPROMISE": 2, "AFFILIATION_CHANGED": 3, "SUPERSEDED": 4,
                "CESSATION_OF_OPERATION": 5, "CERTIFICATE_HOLD": 6, "PRIVILEGE_WITHDRAWN": 9, "ATTRIBUTE_AUTHORITY_COMPROMISE": 10}   # RFC 5280 CRLReason


class _Err(Exception):
    def __init__(self, status, code, msg):
        super().__init__(msg)
        self.status, self.code, self.msg = status, code, msg


def _resp(status, obj):
    return {"status": status, "headers": {"content-type": "application/json"}, "body": json.dumps(obj).encode()}


def _error(status, code, msg):
    return _resp(status, {"error": {"code": status, "message": msg, "status": code}})


def _iso(t=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime(time.time() if t is None else t))


def _state(bag):
    s = bag.setdefault("gcp_privateca", {})
    for k in ("pools", "cas", "certs", "crls", "templates", "ops"):
        s.setdefault(k, {})
    return s


# ═════════════════════════════════════════════════════════════════════════════════════════
# DER
# ═════════════════════════════════════════════════════════════════════════════════════════
def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, content):
    return bytes([tag]) + _len(len(content)) + content


def _seq(*xs):
    return _tlv(0x30, b"".join(xs))


def _set(*xs):
    return _tlv(0x31, b"".join(xs))


def _int(v):
    b = v.to_bytes(max(1, (v.bit_length() + 8) // 8), "big")
    return _tlv(0x02, b)


def _oid(s):
    p = [int(x) for x in s.split(".")]
    out = bytes([40 * p[0] + p[1]])
    for n in p[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.append(0x80 | (n & 0x7F))
            n >>= 7
        out += bytes(reversed(chunk))
    return _tlv(0x06, out)


def _bits(b, unused=0):
    return _tlv(0x03, bytes([unused]) + b)


def _octets(b):
    return _tlv(0x04, b)


def _utf8(s):
    return _tlv(0x0C, s.encode())


def _bool(v):
    return _tlv(0x01, b"\xff" if v else b"\x00")


def _time(t):
    tm = time.gmtime(t)
    if 1950 <= tm.tm_year < 2050:
        return _tlv(0x17, time.strftime("%y%m%d%H%M%SZ", tm).encode())
    return _tlv(0x18, time.strftime("%Y%m%d%H%M%SZ", tm).encode())


def _ctx(n, content, constructed=True):
    return _tlv((0xA0 if constructed else 0x80) | n, content)


def read_tlv(b, i=0):
    """-> (tag, content, next_index)"""
    tag = b[i]
    ln = b[i + 1]
    j = i + 2
    if ln & 0x80:
        k = ln & 0x7F
        ln = int.from_bytes(b[j:j + k], "big")
        j += k
    return tag, b[j:j + ln], j + ln


def read_children(content):
    out, i = [], 0
    while i < len(content):
        tag, c, i2 = read_tlv(content, i)
        out.append((tag, c, content[i:i2]))
        i = i2
    return out


def _pem(label, der):
    b = base64.b64encode(der).decode()
    return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, "\n".join(b[i:i + 64] for i in range(0, len(b), 64)), label)


def _unpem(text):
    m = re.search(r"-----BEGIN [A-Z0-9 ]+-----(.*?)-----END", text or "", re.S)
    if not m:
        raise _Err(400, "INVALID_ARGUMENT", "The PEM could not be parsed.")
    try:
        return base64.b64decode("".join(m.group(1).split()))
    except Exception:
        raise _Err(400, "INVALID_ARGUMENT", "The PEM body is not valid base64.")


def _pem_chain(text):
    return [base64.b64decode("".join(m.split())) for m in re.findall(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", text or "", re.S)]


_ATTR = {"commonName": ("2.5.4.3", 0x0C), "country": ("2.5.4.6", 0x13), "locality": ("2.5.4.7", 0x0C), "province": ("2.5.4.8", 0x0C),
         "organization": ("2.5.4.10", 0x0C), "organizationalUnit": ("2.5.4.11", 0x0C), "streetAddress": ("2.5.4.9", 0x0C),
         "postalCode": ("2.5.4.17", 0x0C)}
_ATTR_ORDER = ["country", "province", "locality", "organization", "organizationalUnit", "commonName"]
_OID_ATTR = {v[0]: k for k, v in _ATTR.items()}


def _name(subject):
    rdns = []
    for k in _ATTR_ORDER + [x for x in _ATTR if x not in _ATTR_ORDER]:
        if subject.get(k):
            oid, tag = _ATTR[k]
            rdns.append(_set(_seq(_oid(oid), _tlv(tag, str(subject[k]).encode()))))
    return _seq(*rdns)


def _decode_oid(c):
    parts = [c[0] // 40, c[0] % 40]
    n = 0
    for b in c[1:]:
        n = (n << 7) | (b & 0x7F)
        if not b & 0x80:
            parts.append(n)
            n = 0
    return ".".join(str(x) for x in parts)


def _parse_name(der):
    """Name DER (with header) -> dict of the attributes we model"""
    out = {}
    _t, c, _n = read_tlv(der)
    for _t1, rdn, _raw in read_children(c):
        for _t2, atv, _r in read_children(rdn):
            kids = read_children(atv)
            if len(kids) == 2:
                k = _OID_ATTR.get(_decode_oid(kids[0][1]))
                if k:
                    out[k] = kids[1][1].decode("utf8", "replace")
    return out


# ═════════════════════════════════════════════════════════════════════════════════════════
# keys + signatures
# ═════════════════════════════════════════════════════════════════════════════════════════
_OID_ECDSA256, _OID_ECDSA384, _OID_RSA256 = "1.2.840.10045.4.3.2", "1.2.840.10045.4.3.3", "1.2.840.113549.1.1.11"


def _sigalg(alg):
    if alg.startswith("EC_P256"):
        return _seq(_oid(_OID_ECDSA256))
    if alg.startswith("EC_P384"):
        return _seq(_oid(_OID_ECDSA384))
    return _seq(_oid(_OID_RSA256), _tlv(0x05, b""))


def supported_algorithms():
    return list(ALGS if HAVE_CRYPTO else _NOCRYPTO_ALGS)


def gen_key(alg):
    """-> (private-key string kept in state, SubjectPublicKeyInfo DER)"""
    if alg not in ALGS:
        raise _Err(400, "INVALID_ARGUMENT", "Invalid keySpec.algorithm '%s'. Valid values: %s." % (alg, ", ".join(ALGS)))
    if alg == "EC_P256_SHA256":
        while True:
            d = int.from_bytes(os.urandom(32), "big")
            if 1 <= d < _ba._N:
                break
        x, y = _ba.public_point(d)
        return "ecp256:%064x" % d, _ba._SPKI_P256 + b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    if not HAVE_CRYPTO:
        raise _Err(400, "INVALID_ARGUMENT", "keySpec.algorithm %s needs the cryptography module, absent in this runtime; use EC_P256_SHA256." % alg)
    if alg.startswith("EC_P384"):
        k = _ec.generate_private_key(_ec.SECP384R1())
    else:
        k = _rsa.generate_private_key(65537, int(alg.split("_")[2]))
    pem = k.private_bytes(_ser.Encoding.PEM, _ser.PrivateFormat.PKCS8, _ser.NoEncryption()).decode()
    return pem, k.public_key().public_bytes(_ser.Encoding.DER, _ser.PublicFormat.SubjectPublicKeyInfo)


def sign(priv, alg, data):
    if priv.startswith("ecp256:"):
        return _ba.ecdsa_sign(int(priv[7:], 16), data)
    k = _ser.load_pem_private_key(priv.encode(), None)
    if alg.startswith("EC_P384"):
        return k.sign(data, _ec.ECDSA(_h.SHA384()))
    return k.sign(data, _pad.PKCS1v15(), _h.SHA256())


def verify_sig(spki, alg_oid, data, sig):
    """Verify `sig` over `data` with the issuer key (used on CSRs and activate). Falls back to True only for algorithms we cannot check."""
    if spki.startswith(_ba._SPKI_P256) and alg_oid == _OID_ECDSA256:
        pt = (int.from_bytes(spki[-64:-32], "big"), int.from_bytes(spki[-32:], "big"))
        return _ba.ecdsa_verify(pt, data, sig)
    if HAVE_CRYPTO:
        try:
            k = _ser.load_der_public_key(spki)
            if alg_oid == _OID_RSA256:
                k.verify(sig, data, _pad.PKCS1v15(), _h.SHA256())
            else:
                k.verify(sig, data, _ec.ECDSA(_h.SHA384() if alg_oid == _OID_ECDSA384 else _h.SHA256()))
            return True
        except Exception:
            return False
    return False


def _alg_of_spki(spki):
    if spki.startswith(_ba._SPKI_P256):
        return "EC_P256_SHA256"
    if HAVE_CRYPTO:
        k = _ser.load_der_public_key(spki)
        if isinstance(k, _rsa.RSAPublicKey):
            return "RSA_PKCS1_%d_SHA256" % (3072 if k.key_size == 3072 else 4096 if k.key_size == 4096 else 2048)
        return "EC_P384_SHA384"
    raise _Err(400, "INVALID_ARGUMENT", "Unsupported public key type in this runtime.")


# ═════════════════════════════════════════════════════════════════════════════════════════
# X.509 assembly
# ═════════════════════════════════════════════════════════════════════════════════════════
def _san_der(san):
    names = []
    for d in san.get("dnsNames") or []:
        names.append(_tlv(0x82, d.encode()))
    for e in san.get("emailAddresses") or []:
        names.append(_tlv(0x81, e.encode()))
    for u in san.get("uris") or []:
        names.append(_tlv(0x86, u.encode()))
    for ip in san.get("ipAddresses") or []:
        try:
            names.append(_tlv(0x87, ipaddress.ip_address(ip).packed))
        except ValueError:
            raise _Err(400, "INVALID_ARGUMENT", "Invalid IP address '%s' in subjectAltName." % ip)
    return _seq(*names)


_KU_BITS = ["digitalSignature", "contentCommitment", "keyEncipherment", "dataEncipherment", "keyAgreement", "certSign", "crlSign",
            "encipherOnly", "decipherOnly"]
_EKU = {"serverAuth": "1.3.6.1.5.5.7.3.1", "clientAuth": "1.3.6.1.5.5.7.3.2", "codeSigning": "1.3.6.1.5.5.7.3.3",
        "emailProtection": "1.3.6.1.5.5.7.3.4", "timeStamping": "1.3.6.1.5.5.7.3.8", "ocspSigning": "1.3.6.1.5.5.7.3.9"}


def _ku_der(base):
    val = 0
    for i, n in enumerate(_KU_BITS):
        if base.get(n):
            val |= 0x8000 >> i
    if not val:
        return None
    two = val.to_bytes(2, "big")
    last = two[1] if two[1] else two[0]
    zeros = 0
    while not (last >> zeros) & 1:
        zeros += 1
    raw = two if two[1] else two[:1]
    return _bits(raw, zeros)


def _ext(oid, value, critical=False):
    return _seq(_oid(oid), *([_bool(True)] if critical else []), _octets(value))


def _ski(spki):
    # the BIT STRING of the SPKI
    kids = read_children(read_tlv(spki)[1])
    return hashlib.sha1(kids[1][1][1:]).digest()


def build_extensions(x509, spki, issuer_ski, is_ca_default, san=None, crl_url=None, aia_url=None, ca_key_usage_default=False):
    x509 = x509 or {}
    ext = []
    ca = x509.get("caOptions") or {}
    is_ca = bool(ca.get("isCa")) if "isCa" in ca else is_ca_default
    if is_ca_default or "caOptions" in x509:
        body = (_bool(True) if is_ca else b"")
        if is_ca and ca.get("maxIssuerPathLength") is not None:
            body += _int(int(ca["maxIssuerPathLength"]))
        elif is_ca and ca.get("zeroMaxIssuerPathLength"):
            body += _int(0)
        ext.append(_ext("2.5.29.19", _seq(body), True))
    ku = (x509.get("keyUsage") or {}).get("baseKeyUsage") or {}
    if not ku and ca_key_usage_default:
        ku = {"certSign": True, "crlSign": True}
    kd = _ku_der(ku)
    if kd:
        ext.append(_ext("2.5.29.15", kd, True))
    eku = (x509.get("keyUsage") or {}).get("extendedKeyUsage") or {}
    ekus = [_oid(o) for n, o in _EKU.items() if eku.get(n)] + [_oid(".".join(str(x) for x in o["objectIdPath"])) for o in (x509.get("keyUsage") or {}).get("unknownExtendedKeyUsages") or [] if o.get("objectIdPath")]
    if ekus:
        ext.append(_ext("2.5.29.37", _seq(*ekus)))
    if san and any(san.get(k) for k in ("dnsNames", "emailAddresses", "uris", "ipAddresses")):
        ext.append(_ext("2.5.29.17", _san_der(san)))
    ext.append(_ext("2.5.29.14", _octets(_ski(spki))))
    if issuer_ski:
        ext.append(_ext("2.5.29.35", _seq(_tlv(0x80, issuer_ski))))
    if crl_url:
        dp = _seq(_seq(_ctx(0, _ctx(0, _tlv(0x86, crl_url.encode())))))
        ext.append(_ext("2.5.29.31", dp))
    if aia_url:
        ext.append(_ext("1.3.6.1.5.5.7.1.1", _seq(_seq(_oid("1.3.6.1.5.5.7.48.2"), _tlv(0x86, aia_url.encode())))))
    return _ctx(3, _seq(*ext))


def build_cert(serial, issuer_name_der, subject_name_der, spki, not_before, not_after, issuer_priv, issuer_alg, extensions_der):
    sa = _sigalg(issuer_alg)
    tbs = _seq(_ctx(0, _int(2)), _int(serial), sa, issuer_name_der, _seq(_time(not_before), _time(not_after)), subject_name_der, spki, extensions_der)
    return _seq(tbs, sa, _bits(sign(issuer_priv, issuer_alg, tbs)))


def build_crl(issuer_name_der, issuer_priv, issuer_alg, issuer_ski, number, revoked, this_update, next_update):
    sa = _sigalg(issuer_alg)
    entries = []
    for serial, when, reason in revoked:
        e = [_int(serial), _time(when)]
        if reason:
            e.append(_seq(_seq(_oid("2.5.29.21"), _octets(_tlv(0x0A, bytes([reason]))))))
        entries.append(_seq(*e))
    exts = _ctx(0, _seq(_seq(_oid("2.5.29.35"), _octets(_seq(_tlv(0x80, issuer_ski)))), _seq(_oid("2.5.29.20"), _octets(_int(number)))))
    tbs = _seq(_int(1), sa, issuer_name_der, _time(this_update), _time(next_update), *([_seq(*entries)] if entries else []), exts)
    return _seq(tbs, sa, _bits(sign(issuer_priv, issuer_alg, tbs)))


def describe_cert(der):
    """Parse the certificate we (or a client) hold: subject/issuer/serial/validity/SKI/AKI/extensions -> CertificateDescription fields"""
    _t, cert, _n = read_tlv(der)
    kids = read_children(cert)
    tbs = read_children(kids[0][1])
    i = 0
    if tbs[0][0] == 0xA0:
        i = 1
    serial = int.from_bytes(tbs[i][1], "big")
    issuer = _parse_name(tbs[i + 2][2])
    val = read_children(tbs[i + 3][1])
    subject = _parse_name(tbs[i + 4][2])
    spki = tbs[i + 5][2]
    out = {"serial": serial, "issuer": issuer, "subject": subject, "spki": spki, "notBefore": _parse_time(val[0]), "notAfter": _parse_time(val[1]),
           "tbs": kids[0][2], "sigalg_oid": _decode_oid(read_children(kids[1][1])[0][1]), "sig": kids[2][1][1:], "exts": {}}
    for tag, c, _raw in tbs[i + 6:]:
        if tag == 0xA3:
            for _t2, e, _r in read_children(read_children(c)[0][1]):
                parts = read_children(e)
                out["exts"][_decode_oid(parts[0][1])] = (len(parts) == 3 and parts[1][1] == b"\xff", parts[-1][1])
    return out


def _parse_time(tl):
    tag, c, _raw = tl
    s = c.decode()
    import calendar
    if tag == 0x17:
        yy = int(s[:2])
        s = ("19" if yy >= 50 else "20") + s
    return calendar.timegm(time.strptime(s[:14], "%Y%m%d%H%M%S"))


def _fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def _subject_description(d, lifetime_s):
    return {"subject": {k: v for k, v in d["subject"].items()}, "subjectAltName": {}, "hexSerialNumber": "%x" % d["serial"],
            "lifetime": "%ds" % lifetime_s, "notBeforeTime": _iso(d["notBefore"]), "notAfterTime": _iso(d["notAfter"])}


def _x509_description(d):
    cr = d["exts"].get("2.5.29.19")
    ca = {}
    if cr:
        body = read_children(read_tlv(cr[1])[1])
        ca = {"isCa": bool(body and body[0][0] == 0x01 and body[0][1] == b"\xff")}
        for tag, c, _r in body:
            if tag == 0x02:
                ca["maxIssuerPathLength"] = int.from_bytes(c, "big")
    out = {}
    if ca:
        out["caOptions"] = ca
    ku = d["exts"].get("2.5.29.15")
    if ku:
        raw = ku[1][2:]
        bits = int.from_bytes(raw[1:], "big") << (8 * (2 - len(raw[1:])))
        out["keyUsage"] = {"baseKeyUsage": {n: True for i, n in enumerate(_KU_BITS) if bits & (0x8000 >> i)}}
    return out


def _describe(der, lifetime_s):
    d = describe_cert(der)
    sd = _subject_description(d, lifetime_s)
    san = d["exts"].get("2.5.29.17")
    if san:
        alt = {"dnsNames": [], "emailAddresses": [], "uris": [], "ipAddresses": []}
        for tag, c, _r in read_children(read_tlv(san[1])[1]):
            if tag == 0x82:
                alt["dnsNames"].append(c.decode())
            elif tag == 0x81:
                alt["emailAddresses"].append(c.decode())
            elif tag == 0x86:
                alt["uris"].append(c.decode())
            elif tag == 0x87:
                alt["ipAddresses"].append(str(ipaddress.ip_address(c)))
        sd["subjectAltName"] = {k: v for k, v in alt.items() if v}
    desc = {"subjectDescription": sd, "x509Description": _x509_description(d),
            "publicKey": {"key": base64.b64encode(d["spki"]).decode(), "format": "PEM"},
            "subjectKeyId": {"keyId": _ski(d["spki"]).hex()}, "certFingerprint": {"sha256Hash": _fingerprint(der)}}
    desc["publicKey"]["key"] = base64.b64encode(_pem("PUBLIC KEY", d["spki"]).encode()).decode()
    aki = d["exts"].get("2.5.29.35")
    if aki:
        k = read_children(read_tlv(aki[1])[1])
        if k:
            desc["authorityKeyId"] = {"keyId": k[0][1].hex()}
    return desc, d


# ═════════════════════════════════════════════════════════════════════════════════════════
# resources
# ═════════════════════════════════════════════════════════════════════════════════════════
_RES = re.compile(r"^/v1/projects/([^/]+)/locations/([^/]+)/(caPools|certificateTemplates)(?:/([^/:]+))?"
                  r"(?:/(certificateAuthorities|certificates)(?:/([^/:]+))?(?:/(certificateRevocationLists)(?:/([^/:]+))?)?)?(?::(\w+))?$")
_OP = re.compile(r"^/v1/projects/([^/]+)/locations/([^/]+)/operations(?:/([^/:]+))?$")
_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{1,63}$")


def handles(path):
    p = path.split("?", 1)[0]
    return bool(_RES.match(p) or (_OP.match(p) and "/operations/privateca-" in p) or re.match(r"^/v1/projects/[^/]+/locations/[^/]+/(?:caPools|certificateTemplates)(?:/|:|$)", p))


def _lro(st, project, loc, target, result, verb):
    oid = "privateca-" + uuid.uuid4().hex[:16]
    name = "projects/%s/locations/%s/operations/%s" % (project, loc, oid)
    op = {"name": name, "metadata": {"@type": "type.googleapis.com/google.cloud.security.privateca.v1.OperationMetadata", "createTime": _iso(), "endTime": _iso(),
                                       "target": target, "verb": verb, "requestedCancellation": False, "apiVersion": "v1"},
          "done": True, "response": dict(result, **{"@type": "type.googleapis.com/google.cloud.security.privateca.v1." + _TYPE_OF(target)})}
    st["ops"][name] = op
    return op


def _TYPE_OF(target):
    return "CertificateRevocationList" if "/certificateRevocationLists/" in target else "CertificateAuthority" if "/certificateAuthorities/" in target else "CaPool"


def _page(rows, q, key):
    try:
        size = int(q.get("pageSize") or 0) or 100
    except ValueError:
        raise _Err(400, "INVALID_ARGUMENT", "Invalid pageSize.")
    start = int(q.get("pageToken") or 0) if str(q.get("pageToken") or "0").isdigit() else 0
    chunk = rows[start:start + size]
    out = {key: chunk}
    if start + size < len(rows):
        out["nextPageToken"] = str(start + size)
    return out


def _lifetime(v, default):
    if v is None:
        return default
    m = re.match(r"^(\d+)(?:\.\d+)?s$", str(v))
    if not m or int(m.group(1)) <= 0:
        raise _Err(400, "INVALID_ARGUMENT", "Invalid lifetime '%s': a positive duration in seconds such as \"3600s\" is required." % v)
    return int(m.group(1))


def _issuer_subject_of(ca):
    return ca["_subject"]


def _crl_name(ca_name):
    return ca_name + "/certificateRevocationLists/1"


def _public_ca(ca):
    return {k: v for k, v in ca.items() if not k.startswith("_")}


def _public_cert(c):
    return {k: v for k, v in c.items() if not k.startswith("_")}


def _config_subject(cfg):
    sc = (cfg or {}).get("subjectConfig") or {}
    subj = dict(sc.get("subject") or {})
    if not subj.get("commonName") and not any(subj.get(k) for k in _ATTR):
        raise _Err(400, "INVALID_ARGUMENT", "config.subjectConfig.subject must carry at least one attribute (commonName is recommended).")
    return subj, sc.get("subjectAltName") or {}


def _create_pool(st, project, loc, pid, data):
    name = "projects/%s/locations/%s/caPools/%s" % (project, loc, pid)
    if not _ID_RE.match(pid or ""):
        raise _Err(400, "INVALID_ARGUMENT", "caPoolId must be 1-63 characters of letters, digits, underscore or hyphen.")
    if name in st["pools"]:
        raise _Err(409, "ALREADY_EXISTS", "Resource '%s' already exists" % name)
    tier = data.get("tier") or "ENTERPRISE"
    if tier not in ("ENTERPRISE", "DEVOPS"):
        raise _Err(400, "INVALID_ARGUMENT", "tier must be ENTERPRISE or DEVOPS.")
    pool = {"name": name, "tier": tier, "issuancePolicy": data.get("issuancePolicy") or {},
            "publishingOptions": data.get("publishingOptions") or {"publishCaCert": True, "publishCrl": tier == "ENTERPRISE", "encodingFormat": "PEM"},
            "labels": data.get("labels") or {}, "createTime": _iso(), "updateTime": _iso()}
    for a in (pool["issuancePolicy"].get("allowedKeyTypes") or []):
        alg = ((a.get("rsa") and "RSA") or (a.get("ellipticCurve") and "EC") or "")
        if not alg:
            raise _Err(400, "INVALID_ARGUMENT", "issuancePolicy.allowedKeyTypes entries need rsa or ellipticCurve.")
    if pool["issuancePolicy"].get("maximumLifetime"):
        _lifetime(pool["issuancePolicy"]["maximumLifetime"], 0)
    st["pools"][name] = pool
    return pool


def _key_type_ok(policy, alg):
    types = policy.get("allowedKeyTypes") or []
    if not types:
        return True
    for t in types:
        if "rsa" in t and alg.startswith("RSA"):
            bits = int(alg.split("_")[2])
            r = t["rsa"]
            if bits >= int(r.get("minModulusSize", 0) or 0) and (not r.get("maxModulusSize") or bits <= int(r["maxModulusSize"])):
                return True
        if "ellipticCurve" in t and alg.startswith("EC"):
            sig = (t["ellipticCurve"] or {}).get("signatureAlgorithm", "")
            want = {"ECDSA_P256": "P256", "ECDSA_P384": "P384", "EDDSA_25519": "ED"}.get(sig, "")
            if not sig or sig == "EC_SIGNATURE_ALGORITHM_UNSPECIFIED" or want in alg:
                return True
    return False


def _create_ca(st, project, loc, pool, cid, data, base):
    pname = "projects/%s/locations/%s/caPools/%s" % (project, loc, pool)
    if pname not in st["pools"]:
        raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % pname)
    name = pname + "/certificateAuthorities/" + cid
    if not _ID_RE.match(cid or ""):
        raise _Err(400, "INVALID_ARGUMENT", "certificateAuthorityId must be 1-63 characters of letters, digits, underscore or hyphen.")
    if name in st["cas"]:
        raise _Err(409, "ALREADY_EXISTS", "Resource '%s' already exists" % name)
    typ = data.get("type") or "SELF_SIGNED"
    if typ not in ("SELF_SIGNED", "SUBORDINATE"):
        raise _Err(400, "INVALID_ARGUMENT", "type must be SELF_SIGNED or SUBORDINATE.")
    cfg = data.get("config") or {}
    subj, san = _config_subject(cfg)
    x509 = cfg.get("x509Config") or {}
    if not (x509.get("caOptions") or {}).get("isCa"):
        raise _Err(400, "INVALID_ARGUMENT", "config.x509Config.caOptions.isCa must be true for a certificate authority.")
    alg = (data.get("keySpec") or {}).get("algorithm") or "EC_P256_SHA256"
    pool_rec = st["pools"][pname]
    if not _key_type_ok(pool_rec.get("issuancePolicy") or {}, alg):
        raise _Err(400, "INVALID_ARGUMENT", "keySpec.algorithm %s is not allowed by the CA pool's issuancePolicy.allowedKeyTypes." % alg)
    life = _lifetime(data.get("lifetime"), 10 * 365 * 86400)
    priv, spki = gen_key(alg)
    ca = {"name": name, "type": typ, "config": cfg, "lifetime": "%ds" % life, "keySpec": {"algorithm": alg}, "state": "STAGED" if typ == "SELF_SIGNED" else "AWAITING_USER_ACTIVATION", "tier": pool_rec["tier"],
          "pemCaCertificates": [], "caCertificateDescriptions": [], "gcsBucket": data.get("gcsBucket", ""), "accessUrls": {},
          "createTime": _iso(), "updateTime": _iso(), "labels": data.get("labels") or {},
          "_priv": priv, "_spki": base64.b64encode(spki).decode(), "_subject": subj, "_alg": alg}
    ca["accessUrls"] = {"caCertificateAccessUrl": "%s/_privateca/%s/%s/%s/ca.crt" % (base, project, pool, cid),
                        "crlAccessUrls": ["%s/_privateca/%s/%s/%s/crl.crl" % (base, project, pool, cid)]}
    ca["_base"] = base
    if typ == "SELF_SIGNED":
        now = int(time.time())
        ext = build_extensions(x509, spki, None, True, san, crl_url=ca["accessUrls"]["crlAccessUrls"][0], ca_key_usage_default=True)
        der = build_cert(int.from_bytes(os.urandom(15), "big") | 1, _name(subj), _name(subj), spki, now - 60, now + life, priv, alg, ext)
        desc, _d = _describe(der, life)
        ca["pemCaCertificates"] = [_pem("CERTIFICATE", der)]
        ca["caCertificateDescriptions"] = [desc]
        ca["_chain_der"] = [base64.b64encode(der).decode()]
    st["cas"][name] = ca
    return ca


def _ca_cert_der(ca):
    return base64.b64decode(ca["_chain_der"][0]) if ca.get("_chain_der") else None


def _csr_for_subordinate(ca):
    cfg = ca["config"]
    spki = base64.b64decode(ca["_spki"])
    x509 = cfg.get("x509Config") or {}
    subj, san = _config_subject(cfg)
    exts = build_extensions(x509, spki, None, True, san, ca_key_usage_default=True)
    # PKCS#10: attributes carry the extensionRequest (1.2.840.113549.1.9.14)
    ext_seq = read_children(exts)[0][1]
    attrs = _ctx(0, _seq(_oid("1.2.840.113549.1.9.14"), _set(ext_seq)))
    info = _seq(_int(0), _name(subj), spki, attrs)
    return _pem("CERTIFICATE REQUEST", _seq(info, _sigalg(ca["_alg"]), _bits(sign(ca["_priv"], ca["_alg"], info))))


def parse_csr(pem):
    der = _unpem(pem)
    kids = read_children(read_tlv(der)[1])
    info = read_children(kids[0][1])
    spki = info[2][2]
    alg_oid = _decode_oid(read_children(kids[1][1])[0][1])
    if not verify_sig(spki, alg_oid, kids[0][2], kids[2][1][1:]):
        raise _Err(400, "INVALID_ARGUMENT", "The CSR signature does not verify against its public key.")
    san, x509 = {}, {}
    for tag, c, _raw in info[3:]:
        if tag == 0xA0:
            for _t, a, _r in read_children(c):
                ak = read_children(a)
                if _decode_oid(ak[0][1]) == "1.2.840.113549.1.9.14":
                    for _t2, ee, _r2 in read_children(read_children(ak[1][1])[0][1]):
                        parts = read_children(ee)
                        eoid = _decode_oid(parts[0][1])
                        if eoid == "2.5.29.19":
                            bc = read_children(read_tlv(parts[-1][1])[1])
                            if bc and bc[0][0] == 0x01 and bc[0][1] == b"\xff":
                                x509["caOptions"] = {"isCa": True}
                                for t4, c4, _r4 in bc:
                                    if t4 == 0x02:
                                        x509["caOptions"]["maxIssuerPathLength"] = int.from_bytes(c4, "big")
                        elif eoid == "2.5.29.15":
                            raw_bits = parts[-1][1][2:]
                            bits = int.from_bytes(raw_bits[1:], "big") << (8 * (2 - len(raw_bits[1:])))
                            x509.setdefault("keyUsage", {})["baseKeyUsage"] = {n: True for i, n in enumerate(_KU_BITS) if bits & (0x8000 >> i)}
                        elif eoid == "2.5.29.37":
                            rev = {v: k for k, v in _EKU.items()}
                            x509.setdefault("keyUsage", {})["extendedKeyUsage"] = {rev[_decode_oid(c5)]: True for _t5, c5, _r5 in read_children(read_tlv(parts[-1][1])[1]) if _decode_oid(c5) in rev}
                        if eoid == "2.5.29.17":
                            for t3, c3, _r3 in read_children(read_tlv(parts[-1][1])[1]):
                                key = {0x82: "dnsNames", 0x81: "emailAddresses", 0x86: "uris"}.get(t3)
                                if key:
                                    san.setdefault(key, []).append(c3.decode())
                                elif t3 == 0x87:
                                    san.setdefault("ipAddresses", []).append(str(ipaddress.ip_address(c3)))
    return _parse_name(info[1][2]), spki, san, x509


def _issue(st, project, loc, pool, cid, data, q, base):
    pname = "projects/%s/locations/%s/caPools/%s" % (project, loc, pool)
    prec = st["pools"].get(pname)
    if prec is None:
        raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % pname)
    cid = cid or "cert-" + uuid.uuid4().hex[:12]
    name = pname + "/certificates/" + cid
    if name in st["certs"]:
        if q.get("requestId") and st["certs"][name].get("_requestId") == q["requestId"]:
            return st["certs"][name]
        raise _Err(409, "ALREADY_EXISTS", "Resource '%s' already exists" % name)
    want_ca = q.get("issuerCertificateAuthority") or ""
    cands = [c for n, c in sorted(st["cas"].items()) if n.startswith(pname + "/certificateAuthorities/") and c["state"] == "ENABLED"]
    if want_ca:
        full = pname + "/certificateAuthorities/" + want_ca.rsplit("/", 1)[-1]
        ca = st["cas"].get(full)
        if ca is None:
            raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % full)
        if ca["state"] != "ENABLED":
            raise _Err(400, "FAILED_PRECONDITION", "Certificate authority %s is %s: only ENABLED CAs can issue certificates." % (full, ca["state"]))
    elif cands:
        ca = cands[0]
    else:
        raise _Err(400, "FAILED_PRECONDITION", "CA pool %s has no ENABLED certificate authority to issue the certificate." % pname)
    policy = prec.get("issuancePolicy") or {}
    life = _lifetime(data.get("lifetime"), 30 * 86400)
    maxl = policy.get("maximumLifetime")
    if maxl and life > _lifetime(maxl, 0):
        raise _Err(400, "FAILED_PRECONDITION", "Requested lifetime %ds exceeds the CA pool issuancePolicy.maximumLifetime %s." % (life, maxl))
    modes = policy.get("allowedIssuanceModes") or {}
    if data.get("pemCsr"):
        if modes and modes.get("allowCsrBasedIssuance") is False:
            raise _Err(400, "FAILED_PRECONDITION", "CSR-based issuance is not allowed by this CA pool's allowedIssuanceModes.")
        subj, spki, san, x509 = parse_csr(data["pemCsr"])
    elif data.get("config"):
        if modes and modes.get("allowConfigBasedIssuance") is False:
            raise _Err(400, "FAILED_PRECONDITION", "Config-based issuance is not allowed by this CA pool's allowedIssuanceModes.")
        cfg = data["config"]
        subj, san = _config_subject(cfg)
        pk = cfg.get("publicKey") or {}
        if not pk.get("key"):
            raise _Err(400, "INVALID_ARGUMENT", "config.publicKey.key is required (base64 of a PEM SubjectPublicKeyInfo).")
        try:
            spki = _unpem(base64.b64decode(pk["key"]).decode())
        except Exception:
            raise _Err(400, "INVALID_ARGUMENT", "config.publicKey.key must be base64 of a PEM public key.")
        x509 = cfg.get("x509Config") or {}
    else:
        raise _Err(400, "INVALID_ARGUMENT", "Exactly one of pemCsr or config is required.")
    alg = _alg_of_spki(spki)
    if not _key_type_ok(policy, alg):
        raise _Err(400, "FAILED_PRECONDITION", "The certificate's public key type (%s) is not allowed by the CA pool's issuancePolicy.allowedKeyTypes." % alg)
    idc = policy.get("identityConstraints") or {}
    if idc.get("allowSubjectPassthrough") is False and data.get("pemCsr"):
        subj = {}
    if idc.get("allowSubjectAltNamesPassthrough") is False and data.get("pemCsr"):
        san = {}
    if not subj and not any(san.values()):
        raise _Err(400, "INVALID_ARGUMENT", "The certificate needs a subject or subjectAltNames.")
    base_vals = (policy.get("baselineValues") or {})
    if not x509.get("keyUsage") and base_vals.get("keyUsage"):
        x509 = dict(x509, keyUsage=base_vals["keyUsage"])
    cadesc = ca["caCertificateDescriptions"][0] if ca["caCertificateDescriptions"] else None
    ca_der = _ca_cert_der(ca)
    if ca_der is None:
        raise _Err(400, "FAILED_PRECONDITION", "Certificate authority %s has no CA certificate yet." % ca["name"])
    issuer = describe_cert(ca_der)
    now = int(time.time())
    life = min(life, max(60, issuer["notAfter"] - now))
    serial = int.from_bytes(os.urandom(15), "big") | 1
    exts = build_extensions(x509 or {}, spki, _ski(base64.b64decode(ca["_spki"])), False, san,
                            crl_url=ca["accessUrls"]["crlAccessUrls"][0] if prec["tier"] == "ENTERPRISE" and prec["publishingOptions"].get("publishCrl", True) else None,
                            aia_url=ca["accessUrls"]["caCertificateAccessUrl"])
    der = build_cert(serial, _name(ca["_subject"]) if not ca.get("_chain_der") else describe_cert_name_der(ca_der), _name(subj), spki, now - 60, now + life,
                     ca["_priv"], ca["_alg"], exts)
    desc, _d = _describe(der, life)
    chain = [_pem("CERTIFICATE", base64.b64decode(c)) for c in ca["_chain_der"]]
    cert = {"name": name, "pemCertificate": _pem("CERTIFICATE", der), "certificateDescription": desc, "pemCertificateChain": chain,
            "createTime": _iso(), "updateTime": _iso(), "lifetime": "%ds" % life, "issuerCertificateAuthority": ca["name"],
            "labels": data.get("labels") or {}, "_serial": serial, "_der": base64.b64encode(der).decode(), "_requestId": q.get("requestId", "")}
    if data.get("pemCsr"):
        cert["pemCsr"] = data["pemCsr"]
    else:
        cert["config"] = data["config"]
    if data.get("certificateTemplate"):
        cert["certificateTemplate"] = data["certificateTemplate"]
    st["certs"][name] = cert
    return cert


def describe_cert_name_der(der):
    """the Name DER (with header) of a certificate's subject, reused verbatim as the issuer of what it signs"""
    kids = read_children(read_tlv(der)[1])
    tbs = read_children(kids[0][1])
    i = 1 if tbs[0][0] == 0xA0 else 0
    return tbs[i + 4][2]


def _regen_crl(st, ca):
    pool = ca["name"].rsplit("/certificateAuthorities/", 1)[0]
    prec = st["pools"][pool]
    if prec["tier"] != "ENTERPRISE":
        return None
    revoked = [(c["_serial"], c["_revokedAt"], _REASON_CODE.get(c["revocationDetails"]["revocationState"], 0))
               for c in st["certs"].values() if c.get("issuerCertificateAuthority") == ca["name"] and c.get("revocationDetails")]
    n = ca.get("_crl_seq", 0) + 1
    ca["_crl_seq"] = n
    now = int(time.time())
    der = build_crl(describe_cert_name_der(_ca_cert_der(ca)), ca["_priv"], ca["_alg"], _ski(base64.b64decode(ca["_spki"])), n, revoked, now, now + 7 * 86400)
    crl_name = _crl_name(ca["name"])
    old = st["crls"].get(crl_name)
    crl = {"name": crl_name, "sequenceNumber": str(n), "revokedCertificates": [
        {"certificate": c["name"], "hexSerialNumber": "%x" % c["_serial"], "revocationReason": c["revocationDetails"]["revocationState"]}
        for c in st["certs"].values() if c.get("issuerCertificateAuthority") == ca["name"] and c.get("revocationDetails")],
        "pemCrl": _pem("X509 CRL", der), "accessUrl": ca["accessUrls"]["crlAccessUrls"][0], "state": "SUCCEEDED",
        "createTime": (old or {}).get("createTime") or _iso(), "updateTime": _iso(), "revisionId": uuid.uuid4().hex[:16], "labels": (old or {}).get("labels", {})}
    st["crls"][crl_name] = crl
    return crl


def _revoke(st, cert, data):
    reason = data.get("reason") or "REVOCATION_REASON_UNSPECIFIED"
    if reason not in REASONS:
        raise _Err(400, "INVALID_ARGUMENT", "Invalid revocation reason '%s'." % reason)
    ca = st["cas"][cert["issuerCertificateAuthority"]]
    pool = st["pools"][ca["name"].rsplit("/certificateAuthorities/", 1)[0]]
    if pool["tier"] != "ENTERPRISE":
        raise _Err(400, "FAILED_PRECONDITION", "Certificates cannot be revoked in a DEVOPS tier CA pool.")
    if not cert.get("revocationDetails"):
        cert["revocationDetails"] = {"revocationState": reason, "revocationTime": _iso()}
        cert["_revokedAt"] = int(time.time())
        cert["updateTime"] = _iso()
        _regen_crl(st, ca)
    return cert


def _ca_verb(st, ca, verb, data, project, loc, pool):
    ev = ca["state"]
    if verb == "enable":
        if ev not in ("STAGED", "DISABLED"):
            raise _Err(400, "FAILED_PRECONDITION", "Certificate authority is %s; only STAGED or DISABLED CAs can be enabled." % ev)
        if ca["type"] == "SUBORDINATE" and not ca.get("_chain_der"):
            raise _Err(400, "FAILED_PRECONDITION", "Subordinate CA has no signed certificate: fetch its CSR and call :activate first.")
        ca["state"] = "ENABLED"
    elif verb == "disable":
        if ev != "ENABLED":
            raise _Err(400, "FAILED_PRECONDITION", "Only ENABLED certificate authorities can be disabled.")
        ca["state"] = "DISABLED"
    elif verb == "undelete":
        if ev != "DELETED":
            raise _Err(400, "FAILED_PRECONDITION", "Only DELETED certificate authorities can be undeleted.")
        ca["state"] = "DISABLED"
        ca.pop("deleteTime", None)
        ca.pop("expireTime", None)
    elif verb == "activate":
        if ca["type"] != "SUBORDINATE" or ev != "AWAITING_USER_ACTIVATION":
            raise _Err(400, "FAILED_PRECONDITION", "Only a subordinate certificate authority awaiting activation can be activated.")
        chain_pem = ((data.get("subordinateConfig") or {}).get("pemIssuerChain") or {}).get("pemCertificates") or []
        der = _pem_chain(data.get("pemCaCertificate") or "")
        if len(der) != 1:
            raise _Err(400, "INVALID_ARGUMENT", "pemCaCertificate must hold exactly one PEM certificate.")
        d = describe_cert(der[0])
        if d["spki"] != base64.b64decode(ca["_spki"]):
            raise _Err(400, "INVALID_ARGUMENT", "pemCaCertificate does not match this certificate authority's public key.")
        issuers = [_pem_chain(p)[0] for p in chain_pem]
        if issuers:
            idesc = describe_cert(issuers[0])
            if not verify_sig(idesc["spki"], d["sigalg_oid"], d["tbs"], d["sig"]):
                raise _Err(400, "INVALID_ARGUMENT", "pemCaCertificate is not signed by the first certificate of pemIssuerChain.")
        ca["_chain_der"] = [base64.b64encode(x).decode() for x in der + issuers]
        ca["pemCaCertificates"] = [_pem("CERTIFICATE", x) for x in der + issuers]
        life = max(1, d["notAfter"] - d["notBefore"])
        ca["caCertificateDescriptions"] = [_describe(x, life)[0] for x in der + issuers]
        ca["state"] = "STAGED"
    ca["updateTime"] = _iso()
    return ca


def _delete_ca(ca, q):
    if ca["state"] not in ("DISABLED", "STAGED"):
        raise _Err(400, "FAILED_PRECONDITION", "Only DISABLED or STAGED certificate authorities can be deleted.")
    ca["state"] = "DELETED"
    ca["deleteTime"] = _iso()
    ca["expireTime"] = _iso(time.time() + 30 * 86400)
    ca["updateTime"] = _iso()
    return ca


def dispatch(bag, method, path, query, data, base="http://localhost"):
    """-> router response dict, or None when the path is not ours"""
    st = _state(bag)
    p = path.split("?", 1)[0]
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in (query or {}).items()}
    mo = _OP.match(p)
    if mo:
        op = st["ops"].get(p[len("/v1/"):])
        return _resp(200, op) if op and method == "GET" else None
    m = _RES.match(p)
    if not m:
        return None
    project, loc, top, tid, sub, sid, crls, crlid, verb = m.groups()
    parent = "projects/%s/locations/%s" % (project, loc)
    try:
        if top == "certificateTemplates":
            return _templates(st, method, parent, tid, verb, q, data)
        if sub is None:
            return _pools(st, method, parent, project, loc, tid, verb, q, data, base)
        pool = "%s/caPools/%s" % (parent, tid)
        if pool not in st["pools"]:
            raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % pool)
        if sub == "certificateAuthorities":
            return _cas(st, method, project, loc, tid, sid, crls, crlid, verb, q, data, base)
        return _certs(st, method, project, loc, tid, sid, verb, q, data, base)
    except _Err as e:
        return _error(e.status, e.code, e.msg)


def _updmask(obj, data, q, allowed):
    mask = [x for x in str(q.get("updateMask") or "").split(",") if x]
    fields = mask or [k for k in data if k in allowed]
    for f in fields:
        top = f.split(".")[0]
        if top not in allowed:
            raise _Err(400, "INVALID_ARGUMENT", "Field '%s' is not updatable (updatable: %s)." % (f, ", ".join(sorted(allowed))))
        if top in data:
            obj[top] = data[top]
        elif mask:
            obj.pop(top, None)
    if "updateTime" in obj:
        obj["updateTime"] = _iso()
    return obj


def _pools(st, method, parent, project, loc, pid, verb, q, data, base):
    if pid is None:
        if method == "POST":
            pool = _create_pool(st, project, loc, q.get("caPoolId", ""), data)
            return _resp(200, _lro(st, project, loc, pool["name"], pool, "create"))
        if method == "GET":
            rows = [p for n, p in sorted(st["pools"].items()) if n.startswith(parent + "/caPools/")]
            return _resp(200, _page(rows, q, "caPools"))
        return None
    name = "%s/caPools/%s" % (parent, pid)
    pool = st["pools"].get(name)
    if pool is None:
        raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % name)
    if verb == "fetchCaCerts" and method in ("POST", "GET"):
        certs = []
        for n, ca in sorted(st["cas"].items()):
            if n.startswith(name + "/certificateAuthorities/") and ca["state"] in ("ENABLED", "DISABLED", "STAGED") and ca.get("pemCaCertificates"):
                certs.append({"certificates": ca["pemCaCertificates"]})
        return _resp(200, {"caCerts": certs})
    if verb:
        return None
    if method == "GET":
        return _resp(200, pool)
    if method == "PATCH":
        _updmask(pool, data, q, {"issuancePolicy", "publishingOptions", "labels"})
        return _resp(200, _lro(st, project, loc, name, pool, "update"))
    if method == "DELETE":
        if any(n.startswith(name + "/certificateAuthorities/") and c["state"] != "DELETED" for n, c in st["cas"].items()):
            raise _Err(400, "FAILED_PRECONDITION", "CA pool %s still has certificate authorities; delete them first." % name)
        del st["pools"][name]
        return _resp(200, _lro(st, project, loc, name, {}, "delete"))
    return None


def _cas(st, method, project, loc, pool, cid, crls, crlid, verb, q, data, base):
    pname = "projects/%s/locations/%s/caPools/%s" % (project, loc, pool)
    if cid is None:
        if method == "POST":
            ca = _create_ca(st, project, loc, pool, q.get("certificateAuthorityId", ""), data, base)
            return _resp(200, _lro(st, project, loc, ca["name"], _public_ca(ca), "create"))
        if method == "GET":
            rows = [_public_ca(c) for n, c in sorted(st["cas"].items()) if n.startswith(pname + "/certificateAuthorities/")]
            return _resp(200, _page(rows, q, "certificateAuthorities"))
        return None
    name = pname + "/certificateAuthorities/" + cid
    ca = st["cas"].get(name)
    if ca is None:
        raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % name)
    if crls:
        rows = [c for n, c in sorted(st["crls"].items()) if n.startswith(name + "/certificateRevocationLists/")]
        if crlid is None:
            return _resp(200, _page(rows, q, "certificateRevocationLists")) if method == "GET" else None
        crl = st["crls"].get(name + "/certificateRevocationLists/" + crlid)
        if crl is None:
            raise _Err(404, "NOT_FOUND", "Resource '%s/certificateRevocationLists/%s' was not found" % (name, crlid))
        if method == "GET":
            return _resp(200, crl)
        if method == "PATCH":
            _updmask(crl, data, q, {"labels"})
            return _resp(200, _lro(st, project, loc, crl["name"], crl, "update"))
        return None
    if verb == "fetch" and method in ("GET", "POST"):
        if ca["type"] != "SUBORDINATE":
            raise _Err(400, "FAILED_PRECONDITION", "Only subordinate certificate authorities have a CSR.")
        return _resp(200, {"pemCsr": _csr_for_subordinate(ca)})
    if verb in ("enable", "disable", "undelete", "activate") and method == "POST":
        _ca_verb(st, ca, verb, data, project, loc, pool)
        if verb == "enable":
            _regen_crl(st, ca)
        return _resp(200, _lro(st, project, loc, name, _public_ca(ca), verb))
    if verb:
        return None
    if method == "GET":
        return _resp(200, _public_ca(ca))
    if method == "PATCH":
        _updmask(ca, data, q, {"labels"})
        return _resp(200, _lro(st, project, loc, name, _public_ca(ca), "update"))
    if method == "DELETE":
        _delete_ca(ca, q)
        return _resp(200, _lro(st, project, loc, name, _public_ca(ca), "delete"))
    return None


def _certs(st, method, project, loc, pool, cid, verb, q, data, base):
    pname = "projects/%s/locations/%s/caPools/%s" % (project, loc, pool)
    if cid is None:
        if method == "POST":
            return _resp(200, _public_cert(_issue(st, project, loc, pool, q.get("certificateId", ""), data, q, base)))
        if method == "GET":
            if st["pools"][pname]["tier"] != "ENTERPRISE":
                raise _Err(400, "FAILED_PRECONDITION", "Certificates cannot be listed in a DEVOPS tier CA pool.")
            rows = [_public_cert(c) for n, c in sorted(st["certs"].items()) if n.startswith(pname + "/certificates/")]
            return _resp(200, _page(rows, q, "certificates"))
        return None
    name = pname + "/certificates/" + cid
    cert = st["certs"].get(name)
    if cert is None:
        raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % name)
    if st["pools"][pname]["tier"] != "ENTERPRISE" and method != "POST":
        raise _Err(400, "FAILED_PRECONDITION", "Certificates cannot be read from a DEVOPS tier CA pool.")
    if verb == "revoke" and method == "POST":
        return _resp(200, _public_cert(_revoke(st, cert, data)))
    if verb:
        return None
    if method == "GET":
        return _resp(200, _public_cert(cert))
    if method == "PATCH":
        _updmask(cert, data, q, {"labels"})
        return _resp(200, _public_cert(cert))
    return None


def _templates(st, method, parent, tid, verb, q, data):
    if tid is None:
        if method == "POST":
            tpl_id = q.get("certificateTemplateId", "")
            if not _ID_RE.match(tpl_id):
                raise _Err(400, "INVALID_ARGUMENT", "certificateTemplateId must be 1-63 characters of letters, digits, underscore or hyphen.")
            name = "%s/certificateTemplates/%s" % (parent, tpl_id)
            if name in st["templates"]:
                raise _Err(409, "ALREADY_EXISTS", "Resource '%s' already exists" % name)
            t = {"name": name, "predefinedValues": data.get("predefinedValues") or {}, "identityConstraints": data.get("identityConstraints") or {},
                 "passthroughExtensions": data.get("passthroughExtensions") or {}, "description": data.get("description", ""),
                 "createTime": _iso(), "updateTime": _iso(), "labels": data.get("labels") or {}}
            st["templates"][name] = t
            return _resp(200, {"name": parent + "/operations/privateca-" + uuid.uuid4().hex[:12], "done": True, "response": dict(t, **{"@type": "type.googleapis.com/google.cloud.security.privateca.v1.CertificateTemplate"})})
        if method == "GET":
            return _resp(200, _page([t for n, t in sorted(st["templates"].items()) if n.startswith(parent + "/certificateTemplates/")], q, "certificateTemplates"))
        return None
    name = "%s/certificateTemplates/%s" % (parent, tid)
    t = st["templates"].get(name)
    if t is None:
        raise _Err(404, "NOT_FOUND", "Resource '%s' was not found" % name)
    if verb:
        return None
    if method == "GET":
        return _resp(200, t)
    if method == "PATCH":
        _updmask(t, data, q, {"predefinedValues", "identityConstraints", "passthroughExtensions", "description", "labels"})
        return _resp(200, {"name": parent + "/operations/privateca-" + uuid.uuid4().hex[:12], "done": True, "response": dict(t, **{"@type": "type.googleapis.com/google.cloud.security.privateca.v1.CertificateTemplate"})})
    if method == "DELETE":
        del st["templates"][name]
        return _resp(200, {"name": parent + "/operations/privateca-" + uuid.uuid4().hex[:12], "done": True, "response": {"@type": "type.googleapis.com/google.protobuf.Empty"}})
    return None


def ca_public_files(bag, project, pool, cid):
    """(ca certificate PEM, CRL DER or None) for the published URLs `/_privateca/{project}/{pool}/{ca}/ca.crt|crl.crl`"""
    st = _state(bag)
    for n, ca in st["cas"].items():
        if n.endswith("/caPools/%s/certificateAuthorities/%s" % (pool, cid)) and n.startswith("projects/%s/" % project):
            crl = st["crls"].get(_crl_name(n))
            return ca["pemCaCertificates"][0] if ca.get("pemCaCertificates") else None, (_unpem(crl["pemCrl"]) if crl else None)
    return None, None
