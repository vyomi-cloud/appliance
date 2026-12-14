# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""GCP Sensitive Data Protection (Cloud DLP API v2) - substrate-independent (stdlib only; Pyodide-loadable).

Native wire (dlp.googleapis.com v2; `google-cloud-dlp` points at the relay):
  POST   /v2/projects/{p}[/locations/{l}]/content:inspect | content:deidentify | content:reidentify
  GET    /v2[/projects/{p}][/locations/{l}]/infoTypes
  CRUD   /v2/projects/{p}[/locations/{l}]/inspectTemplates[/{id}]        (create body {inspectTemplate, templateId})
  CRUD   /v2/projects/{p}[/locations/{l}]/deidentifyTemplates[/{id}]
  CRUD   /v2/projects/{p}[/locations/{l}]/jobTriggers[/{id}]  + POST .../jobTriggers/{id}:activate
  POST/GET/DELETE /v2/projects/{p}[/locations/{l}]/dlpJobs[/{id}]  + :cancel, :finish; list ?filter=state=DONE
  GET    .../dlpJobs/{id}/vyomiFindings     (Vyomi extension: the findings of a job as JSON; saveFindings to BigQuery also works)
  POST   .../jobTriggers/{id}:hybridInspect | .../dlpJobs/{id}:hybridInspect | .../dlpJobs/{id}:finish           (hybrid inspection)
  CRUD   /v2/projects/{p}/locations/{l}/discoveryConfigs[/{id}];  GET/DELETE .../{tableDataProfiles|columnDataProfiles|fileStoreDataProfiles}[/{id}]

State lives in `store.ext["dlp"]` (the Monitoring store: persists with the space). The detection engine is a real
local engine: regex + validators (Luhn, IBAN mod-97, SSN area/group/serial rules, IPv4 octets) + hotword context
that moves a finding's likelihood. Inspection of Cloud Storage reads the simulator's GCS objects through the GCS core.

Wave 2 additions: dlpJobs over BigQuery tables (storageConfig.bigQueryOptions, read from the BigQuery core on the same store; saveFindings
writes a flat Vyomi table), date shift / fixed-size bucketing / bucketing / time part transformations, KMS-wrapped crypto keys (the wrapped key is
unwrapped through the GCP KMS core), risk analysis jobs (riskJob: k-anonymity and l-diversity over a BigQuery table), discovery configs that
generate table / column / Cloud Storage bucket data profiles (synchronously, when a RUNNING config is created or updated), and hybrid inspection
(job triggers / jobs with storageConfig.hybridOptions + :hybridInspect + :finish).

Built-in infoTypes: the default set (no infoTypes in the request) is twelve validated detectors plus IPv6; ~35 more deterministic ones (checksum /
format validated: DATE, TIME, DOMAIN_NAME, JSON_WEB_TOKEN, US_* IDs, UK NI / NHS, Canada SIN, India Aadhaar / PAN / GSTIN, France NIR, ...) are
detected when named. ML / dictionary-backed infoTypes (PERSON_NAME, STREET_ADDRESS, DATE_OF_BIRTH, MEDICAL_TERM, ...) and country rule sets not built here
are refused with an explicit INVALID_ARGUMENT naming the reason (never silently ignored); a truly unknown name keeps the real "Invalid built-in info
type name" error. cryptoDeterministicConfig is AES-SIV (RFC 5297, `cryptography` package; Nano without that package returns 501 UNIMPLEMENTED); its
output format (base64 of tag+ciphertext, SURROGATE(len):text) follows the documentation and is not verified against a real call.

Honest limits (nothing here claims Google's ML detectors): no name / address / date-of-birth / medical detectors
(they need Google's models), no hotwordRule/exclusionRule rule sets, no Datastore storage source, no scheduled firing of job triggers or discovery
configs (a trigger runs when `:activate` is called; profiles are generated when a RUNNING config is created or updated), jobs finish synchronously
(DONE on create; hybrid jobs stay ACTIVE until `:finish`). FPE is a Feistel construction over the chosen
alphabet (reversible, format-preserving) and is NOT NIST FF1 / Google ciphertext compatible. Risk analysis supports kAnonymityConfig and
lDiversityConfig only (bucket boundaries, l = distinct sensitive values per class: unverified against Google); numerical / categorical stats,
k-map and delta-presence are refused. Data profiles are Vyomi heuristics: a column's predicted infoType needs >= 50% of non-null values to match,
sensitivity comes from the infoType, visibility is always RESOURCE_VISIBILITY_RESTRICTED, no org / folder profiles, no project data profile.
Bucket label formats ("10-20", "-10", "89+") follow the documentation text and are unverified against a real call.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import uuid
from datetime import datetime, timezone

_LOCK = threading.RLock()
PATH_RE = re.compile(r"^/v2/(projects/[^/]+/)?(locations/[^/]+/)?"
                     r"(content:(inspect|deidentify|reidentify)|inspectTemplates|deidentifyTemplates|jobTriggers|dlpJobs|infoTypes|discoveryConfigs|"
                     r"tableDataProfiles|columnDataProfiles|fileStoreDataProfiles)([/:?]|$)")

LIKELIHOODS = ["VERY_UNLIKELY", "UNLIKELY", "POSSIBLE", "LIKELY", "VERY_LIKELY"]
_LK = {n: i + 1 for i, n in enumerate(LIKELIHOODS)}


class Resp:
    media_type = "application/json"

    def __init__(self, status, obj):
        self.status, self.headers = status, {}
        self.body = json.dumps(obj).encode()


class _E(Exception):
    def __init__(self, status, gstatus, msg):
        self.status, self.gstatus, self.message = status, gstatus, msg


def _bad(msg):
    return _E(400, "INVALID_ARGUMENT", msg)


def _err(e):
    return Resp(e.status, {"error": {"code": e.status, "message": e.message, "status": e.gstatus}})


def _iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _body(body):
    if not body:
        return {}
    try:
        p = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
    except Exception:
        raise _bad("Invalid JSON payload received.")
    return p if isinstance(p, dict) else {}


# ───────────────────────────── detectors ─────────────────────────────
def _luhn(digits):
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        s += d
        alt = not alt
    return s % 10 == 0


def _card_issuer(d):
    n = len(d)
    if d[0] == "4" and n in (13, 16, 19):
        return True
    if n == 16 and (51 <= int(d[:2]) <= 55 or 2221 <= int(d[:4]) <= 2720):
        return True
    if n == 15 and d[:2] in ("34", "37"):
        return True
    if n in (16, 19) and (d[:4] == "6011" or d[:2] == "65" or 644 <= int(d[:3]) <= 649):
        return True
    if n in (16, 17, 18, 19) and 3528 <= int(d[:4]) <= 3589:
        return True
    if n == 14 and (d[:2] in ("36", "38", "39") or 300 <= int(d[:3]) <= 305):
        return True
    return False


def _iban_ok(s):
    s = s.replace(" ", "").upper()
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$", s):
        return False
    r = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in r)) % 97 == 1


def _ctx(text, start, words, before=60, after=20):
    w = text[max(0, start - before):start + after].lower()
    return any(k in w for k in words)


# each detector: (name, compiled regex, fn(text, match) -> likelihood name | None)
def _d_email(t, m):
    return "VERY_LIKELY"


def _d_card(t, m):
    d = re.sub(r"[ -]", "", m.group(0))
    if not 13 <= len(d) <= 19 or not _luhn(d) or len(set(d)) == 1:
        return None
    return "VERY_LIKELY" if _card_issuer(d) else "POSSIBLE"


def _d_phone(t, m):
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if not 10 <= len(digits) <= 13:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return None
    formatted = bool(re.search(r"[()+\-. ]", s))
    hot = _ctx(t, m.start(), ("phone", "tel", "mobile", "call", "cell", "contact", "fax"))
    if hot:
        return "VERY_LIKELY" if formatted else "LIKELY"
    return "LIKELY" if formatted else "UNLIKELY"


def _d_ssn(t, m):
    a, g, s = m.group(1), m.group(2), m.group(3)
    if a in ("000", "666") or a[0] == "9" or g == "00" or s == "0000":
        return None
    return "VERY_LIKELY" if _ctx(t, m.start(), ("ssn", "social security", "social sec", "ss#")) else "POSSIBLE"


def _d_ssn_plain(t, m):
    a, g, s = m.group(0)[:3], m.group(0)[3:5], m.group(0)[5:]
    if a in ("000", "666") or a[0] == "9" or g == "00" or s == "0000":
        return None
    return "LIKELY" if _ctx(t, m.start(), ("ssn", "social security", "social sec", "ss#")) else None


def _d_ip(t, m):
    return "LIKELY" if all(int(x) <= 255 for x in m.group(0).split(".")) else None


def _d_iban(t, m):
    return "VERY_LIKELY" if _iban_ok(m.group(0)) else None


def _d_aws(t, m):
    near = t[m.end():m.end() + 120]
    return "VERY_LIKELY" if re.search(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])", near) else "LIKELY"


def _always(lk):
    return lambda t, m: lk


_DETECTORS = [
    ("EMAIL_ADDRESS", re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9][A-Za-z0-9._%+\-]*@[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}\b"), _d_email),
    ("CREDIT_CARD_NUMBER", re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])"), _d_card),
    ("US_SOCIAL_SECURITY_NUMBER", re.compile(r"(?<![\d-])(\d{3})-(\d{2})-(\d{4})(?![\d-])"), _d_ssn),
    ("US_SOCIAL_SECURITY_NUMBER", re.compile(r"(?<!\d)\d{9}(?!\d)"), _d_ssn_plain),
    ("PHONE_NUMBER", re.compile(r"(?<![\w.\-])(?:\+\d{1,3}[ .\-]?)?(?:\(\d{3}\)[ .\-]?|\d{3}[ .\-]?)\d{3}[ .\-]?\d{4}(?![\w\-])"), _d_phone),
    ("GCP_CREDENTIALS", re.compile(r"\{[^{}]*\"type\"\s*:\s*\"service_account\"[^{}]*\}"), _always("VERY_LIKELY")),
    ("GCP_API_KEY", re.compile(r"(?<![A-Za-z0-9_\-])AIza[0-9A-Za-z_\-]{35}(?![A-Za-z0-9_\-])"), _always("VERY_LIKELY")),
    ("AWS_CREDENTIALS", re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"), _d_aws),
    ("AUTH_TOKEN", re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), _always("LIKELY")),
    ("ENCRYPTION_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), _always("VERY_LIKELY")),
    ("IP_ADDRESS", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), _d_ip),
    ("IBAN_CODE", re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?(?![A-Za-z0-9])"), _d_iban),
    ("MAC_ADDRESS", re.compile(r"(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-])"), _always("LIKELY")),
]
INFO_TYPES = {
    "EMAIL_ADDRESS": "Email address", "CREDIT_CARD_NUMBER": "Credit card number (Luhn-validated, issuer prefix)",
    "US_SOCIAL_SECURITY_NUMBER": "US Social Security number", "PHONE_NUMBER": "Phone number",
    "GCP_CREDENTIALS": "Google Cloud service account credentials", "GCP_API_KEY": "Google Cloud API key",
    "AWS_CREDENTIALS": "Amazon Web Services access key", "AUTH_TOKEN": "JSON Web Token / auth token",
    "ENCRYPTION_KEY": "PEM private key", "IP_ADDRESS": "IPv4 address", "IBAN_CODE": "International Bank Account Number (mod-97)",
    "MAC_ADDRESS": "MAC address",
}
# ── deterministic built-in infoTypes beyond the default set (checksum / format validated, hotword context moves likelihood) ──
def _digits(s):
    return re.sub(r"\D", "", s)


def _verhoeff(num):
    d = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
         [5, 9, 8, 7, 6, 0, 4, 3, 2, 1], [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
    p = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
         [4, 2, 8, 6, 5, 7, 3, 9, 0, 1], [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]
    c = 0
    for i, ch in enumerate(reversed(num)):
        c = d[c][p[i % 8][int(ch)]]
    return c == 0


def _aba_ok(s):
    if len(s) != 9 or not s.isdigit():
        return False
    d = [int(x) for x in s]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0 and (0 <= int(s[:2]) <= 12 or 21 <= int(s[:2]) <= 32 or 61 <= int(s[:2]) <= 72 or s[:2] == "80")


def _vin_ok(v):
    tr = {**{str(i): i for i in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
    w = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]
    if len(v) != 17 or any(c not in tr for c in v):
        return False
    t = sum(tr[c] * w[i] for i, c in enumerate(v)) % 11
    return v[8] == ("X" if t == 10 else str(t))


def _valid_date(y, m, d):
    try:
        datetime(int(y), int(m), int(d))
        return True
    except ValueError:
        return False


_HOT = {
    "swift": ("swift", "bic", "bank identifier"), "imei": ("imei", "device id", "hardware id"), "ein": ("ein", "employer identification", "tax id", "fein"),
    "routing": ("routing", "aba", "micr", "rtn"), "npi": ("npi", "provider", "national provider"), "nhs": ("nhs", "health service"),
    "sin": ("sin", "social insurance"), "bsn": ("bsn", "burgerservice", "burger service"), "passport": ("passport",), "iccid": ("iccid", "sim card", "sim "),
    "id": ("id", "number", "no.", "identification"),
}


def _hot(t, m, key, hit="VERY_LIKELY", miss="UNLIKELY"):
    return hit if _ctx(t, m.start(), _HOT[key], 40, 12) else miss


def _x_ip6(t, m):
    s = m.group(0)
    if "::" not in s and s.count(":") != 7:
        return None
    try:
        import ipaddress
        ipaddress.IPv6Address(s)
    except ValueError:
        return None
    return "LIKELY"


_TLDS = {"com", "org", "net", "edu", "gov", "mil", "int", "io", "co", "ai", "app", "dev", "cloud", "info", "biz", "us", "uk", "de", "fr", "in", "jp", "cn", "au", "ca", "ru", "br", "nl", "es", "it", "se", "ch"}


def _x_domain(t, m):
    s = m.group(0).lower()
    tld = s.rsplit(".", 1)[1]
    if tld in _TLDS:
        return "LIKELY"
    return None


def _x_swift(t, m):
    s = m.group(0)
    if not re.match(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$", s):
        return None
    return _hot(t, m, "swift")


def _x_iccid(t, m):
    d = m.group(0)
    return ("VERY_LIKELY" if _ctx(t, m.start(), _HOT["iccid"], 40, 12) else "LIKELY") if _luhn(d) and len(d) in (19, 20) else None


def _x_imei(t, m):
    d = _digits(m.group(0))
    return _hot(t, m, "imei") if len(d) == 15 and _luhn(d) else None


_EIN_PREFIX = {f"{i:02d}" for i in list(range(1, 7)) + list(range(10, 17)) + list(range(20, 28)) + list(range(30, 49)) + list(range(50, 69)) + list(range(71, 78)) + list(range(80, 89)) + list(range(90, 100))}


def _x_ein(t, m):
    return (_hot(t, m, "ein", "VERY_LIKELY", "POSSIBLE")) if m.group(0)[:2] in _EIN_PREFIX else None


def _x_aba(t, m):
    return _hot(t, m, "routing") if _aba_ok(m.group(0)) else None


def _x_dea(t, m):
    s = m.group(0).upper()
    d = [int(x) for x in s[2:]]
    return "VERY_LIKELY" if (d[0] + d[2] + d[4] + 2 * (d[1] + d[3] + d[5])) % 10 == d[6] else None


def _x_npi(t, m):
    d = m.group(0)
    return _hot(t, m, "npi") if d[0] in "12" and _luhn("80840" + d) else None


def _x_vin(t, m):
    return "VERY_LIKELY" if _vin_ok(m.group(0).upper()) else None


_NI_BAD = {"BG", "GB", "NK", "KN", "TN", "NT", "ZZ"}


def _x_ni(t, m):
    s = re.sub(r"\s", "", m.group(0)).upper()
    return None if s[:2] in _NI_BAD else "VERY_LIKELY"


def _x_nhs(t, m):
    d = _digits(m.group(0))
    if len(d) != 10:
        return None
    chk = 11 - sum(int(d[i]) * (10 - i) for i in range(9)) % 11
    chk = 0 if chk == 11 else chk
    return _hot(t, m, "nhs") if chk != 10 and chk == int(d[9]) else None


def _x_sin(t, m):
    d = _digits(m.group(0))
    return _hot(t, m, "sin", "VERY_LIKELY", "POSSIBLE") if len(d) == 9 and _luhn(d) else None


def _x_aadhaar(t, m):
    d = _digits(m.group(0))
    return "VERY_LIKELY" if len(d) == 12 and d[0] in "23456789" and _verhoeff(d) else None


def _x_nir(t, m):
    d = _digits(m.group(0))
    return "VERY_LIKELY" if len(d) == 15 and 97 - int(d[:13]) % 97 == int(d[13:]) else None


def _x_bsn(t, m):
    d = _digits(m.group(0))
    if len(d) != 9 or d == "0" * 9:
        return None
    return _hot(t, m, "bsn") if (sum(int(d[i]) * (9 - i) for i in range(8)) - int(d[8])) % 11 == 0 else None


def _x_se(t, m):
    d = _digits(m.group(0))
    if len(d) != 10 or not _luhn(d) or not _valid_date("19" + d[:2], d[2:4], d[4:6]) and not _valid_date("20" + d[:2], d[2:4], d[4:6]):
        return None
    return "LIKELY"


def _x_es_nif(t, m):
    s = m.group(0).upper()
    return "VERY_LIKELY" if "TRWAGMYFPDXBNJZSQVHLCKE"[int(s[:8]) % 23] == s[8] else None


def _x_date_iso(t, m):
    return "LIKELY" if _valid_date(m.group(1), m.group(2), m.group(3)) else None


def _x_date_us(t, m):
    return "LIKELY" if _valid_date(m.group(3), m.group(1), m.group(2)) else None


_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _x_date_text(t, m):
    mo = _MONTHS.index(m.group(1)[:3].lower()) + 1
    return "LIKELY" if _valid_date(m.group(3), mo, m.group(2)) else None


def _x_mac_local(t, m):
    return "LIKELY" if int(m.group(0)[1], 16) & 2 else None


_GST_STATES = {f"{i:02d}" for i in range(1, 39)} | {"97", "99"}


def _x_gst(t, m):
    s = m.group(0)
    if s[:2] not in _GST_STATES:
        return None
    a = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    f, tot = 2, 0
    for ch in reversed(s[:14]):
        p = f * a.index(ch)
        tot += p // 36 + p % 36
        f = 1 if f == 2 else 2
    return "VERY_LIKELY" if a[(36 - tot % 36) % 36] == s[14] else None


def _x_us_passport(t, m):
    return _hot(t, m, "passport") if _ctx(t, m.start(), _HOT["passport"], 40, 12) else None


_X = [
    ("IP_ADDRESS", "IPv4 or IPv6 address", re.compile(r"(?<![\w:.])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:.])"), _x_ip6),
    ("DOMAIN_NAME", "Domain name (known TLDs)", re.compile(r"(?<![\w@.\-/])(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}(?![\w@\-])(?!\.[A-Za-z0-9])"), _x_domain),
    ("JSON_WEB_TOKEN", "JSON Web Token", re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), _always("VERY_LIKELY")),
    ("BASIC_AUTH_HEADER", "HTTP Basic authentication header", re.compile(r"(?i)\bAuthorization:\s*Basic\s+[A-Za-z0-9+/]{8,}={0,2}"), _always("VERY_LIKELY")),
    ("STORAGE_SIGNED_URL", "Cloud Storage / S3 signed URL", re.compile(r"https?://[^\s\"'<>]+[?&](?:X-Goog-Signature|X-Amz-Signature)=[0-9A-Fa-f]{16,}[^\s\"'<>]*"), _always("VERY_LIKELY")),
    ("SSL_CERTIFICATE", "PEM X.509 certificate", re.compile(r"-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----"), _always("VERY_LIKELY")),
    ("SWIFT_CODE", "SWIFT/BIC code (needs context)", re.compile(r"(?<![A-Za-z0-9])[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?(?![A-Za-z0-9])"), _x_swift),
    ("ICCID_NUMBER", "SIM card ICCID (Luhn)", re.compile(r"(?<!\d)89\d{17,18}(?!\d)"), _x_iccid),
    ("IMEI_HARDWARE_ID", "IMEI (Luhn, needs context)", re.compile(r"(?<![\d-])\d{2}[ -]?\d{6}[ -]?\d{6}[ -]?\d(?![\d-])"), _x_imei),
    ("CREDIT_CARD_TRACK_NUMBER", "Credit card magnetic stripe track data", re.compile(r"%B\d{13,19}\^[^\^\n]{2,26}\^\d{4}[^\n?]*\?|;\d{13,19}=\d{4}[0-9=]*\?"), _always("VERY_LIKELY")),
    ("MAC_ADDRESS_LOCAL", "Locally administered MAC address", re.compile(r"(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-])"), _x_mac_local),
    ("US_EMPLOYER_IDENTIFICATION_NUMBER", "US EIN (valid prefixes)", re.compile(r"(?<![\d-])\d{2}-\d{7}(?![\d-])"), _x_ein),
    ("US_INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER", "US ITIN", re.compile(r"(?<![\d-])9\d{2}-(?:5\d|6[0-5]|7\d|8[0-8]|9[0-2]|9[4-9])-\d{4}(?![\d-])"), _always("VERY_LIKELY")),
    ("US_BANK_ROUTING_MICR", "US ABA routing number (checksum, needs context)", re.compile(r"(?<!\d)\d{9}(?!\d)"), _x_aba),
    ("US_DEA_NUMBER", "US DEA registration number (checksum)", re.compile(r"(?<![A-Za-z0-9])[ABCDEFGHJKLMNPRSTUXabcdefghjklmnprstux][A-Za-z]\d{7}(?!\d)"), _x_dea),
    ("US_NATIONAL_PROVIDER_IDENTIFIER", "US NPI (Luhn with 80840 prefix, needs context)", re.compile(r"(?<!\d)[12]\d{9}(?!\d)"), _x_npi),
    ("US_VEHICLE_IDENTIFICATION_NUMBER", "US VIN (check digit)", re.compile(r"(?<![A-Za-z0-9])[A-HJ-NPR-Za-hj-npr-z0-9]{17}(?![A-Za-z0-9])"), _x_vin),
    ("US_PASSPORT", "US passport number (needs context)", re.compile(r"(?<![A-Za-z0-9])[A-Z]?\d{8,9}(?![A-Za-z0-9])"), _x_us_passport),
    ("UK_NATIONAL_INSURANCE_NUMBER", "UK National Insurance number", re.compile(r"(?<![A-Za-z0-9])[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z] ?\d{2} ?\d{2} ?\d{2} ?[A-D](?![A-Za-z0-9])"), _x_ni),
    ("UK_NATIONAL_HEALTH_SERVICE_NUMBER", "UK NHS number (mod 11, needs context)", re.compile(r"(?<![\d-])\d{3}[ -]?\d{3}[ -]?\d{4}(?![\d-])"), _x_nhs),
    ("CANADA_SOCIAL_INSURANCE_NUMBER", "Canada SIN (Luhn)", re.compile(r"(?<![\d-])\d{3}[- ]\d{3}[- ]\d{3}(?![\d-])"), _x_sin),
    ("INDIA_AADHAAR_INDIVIDUAL", "India Aadhaar (Verhoeff)", re.compile(r"(?<![\d-])[2-9]\d{3} ?\d{4} ?\d{4}(?![\d-])"), _x_aadhaar),
    ("INDIA_PAN_INDIVIDUAL", "India PAN (individual)", re.compile(r"(?<![A-Za-z0-9])[A-Z]{3}P[A-Z]\d{4}[A-Z](?![A-Za-z0-9])"), _always("LIKELY")),
    ("INDIA_GST_INDIVIDUAL", "India GSTIN (check character)", re.compile(r"(?<![A-Za-z0-9])\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z](?![A-Za-z0-9])"), _x_gst),
    ("FRANCE_NIR", "France NIR / INSEE number (key 97)", re.compile(r"(?<!\d)[12] ?\d{2} ?(?:0[1-9]|1[0-2]) ?\d{2} ?\d{3} ?\d{3} ?\d{2}(?!\d)"), _x_nir),
    ("NETHERLANDS_BSN_NUMBER", "Netherlands BSN (11-proof, needs context)", re.compile(r"(?<![\d-])\d{9}(?![\d-])"), _x_bsn),
    ("SWEDEN_NATIONAL_ID_NUMBER", "Sweden personnummer (Luhn, valid date)", re.compile(r"(?<!\d)\d{6}[-+]?\d{4}(?!\d)"), _x_se),
    ("SPAIN_NIF_NUMBER", "Spain NIF/DNI (check letter)", re.compile(r"(?<![A-Za-z0-9])\d{8}[A-Za-z](?![A-Za-z0-9])"), _x_es_nif),
    ("DATE", "Date (ISO, US numeric, or month name)", re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])"), _x_date_iso),
    ("DATE", "Date (ISO, US numeric, or month name)", re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})(?![\d/])"), _x_date_us),
    ("DATE", "Date (ISO, US numeric, or month name)", re.compile(r"(?i)\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b"), _x_date_text),
    ("TIME", "Time of day (HH:MM[:SS])", re.compile(r"(?<![\d:.])(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?![\d:.])"), _always("LIKELY")),
]
# the default set (no infoTypes in the request) stays the twelve above plus IPv6; everything in _X is detected only when asked for by name
DEFAULT_INFO_TYPES = frozenset(INFO_TYPES)
for _n, _d, _rx, _fn in _X:
    INFO_TYPES.setdefault(_n, _d)
    _DETECTORS.append((_n, _rx, _fn))
# IP_ADDRESS (IPv6) belongs to the default set (same infoType as IPv4); the default scan simply runs its detectors
# Real built-in infoTypes Vyomi cannot detect: they are backed by Google's ML models / curated dictionaries, or by country rule sets not built here.
UNSUPPORTED_ML_INFO_TYPES = frozenset({
    "PERSON_NAME", "FIRST_NAME", "LAST_NAME", "FEMALE_NAME", "MALE_NAME", "STREET_ADDRESS", "LOCATION", "LOCATION_COORDINATES", "ORGANIZATION_NAME",
    "DATE_OF_BIRTH", "AGE", "GENDER", "ETHNIC_GROUP", "MARITAL_STATUS", "MEDICAL_TERM", "MEDICAL_RECORD_NUMBER", "PASSWORD", "GENERIC_ID", "FINANCIAL_ID",
    "OAUTH_CLIENT_SECRET", "AZURE_AUTH_TOKEN", "HTTP_COOKIE", "XSRF_TOKEN", "STORAGE_SIGNED_POLICY_DOCUMENT", "WEAK_PASSWORD_HASH", "VAT_NUMBER",
    "SENSITIVE_PERSONAL_INFORMATION", "EMPLOYEE_ID", "VEHICLE_IDENTIFICATION_NUMBER", "ICD9_CODE", "ICD10_CODE", "FDA_CODE", "SPOKEN_LANGUAGE"})
_COUNTRY_PREFIX = re.compile(r"^(?:US|UK|CANADA|CANADIAN|GERMANY|FRANCE|SPAIN|ITALY|INDIA|JAPAN|CHINA|KOREA|AUSTRALIA|BRAZIL|MEXICO|NETHERLANDS|SWEDEN|NORWAY|DENMARK|FINLAND|POLAND|PORTUGAL|IRELAND|BELGIUM|AUSTRIA|SWITZERLAND|ARGENTINA|CHILE|COLOMBIA|PERU|TURKEY|ISRAEL|INDONESIA|SINGAPORE|THAILAND|NEW_ZEALAND|SOUTH_AFRICA|SCOTLAND|PARAGUAY|URUGUAY|VENEZUELA)_[A-Z0-9_]+$")


def unsupported_info_type(name):
    """True for a name that is (or has the shape of) a real built-in infoType Vyomi does not detect."""
    return name in UNSUPPORTED_ML_INFO_TYPES or bool(_COUNTRY_PREFIX.match(name))


_PRIORITY_OVER_PHONE = {"CREDIT_CARD_NUMBER", "US_SOCIAL_SECURITY_NUMBER", "IBAN_CODE", "AWS_CREDENTIALS", "GCP_API_KEY", "IP_ADDRESS", "AUTH_TOKEN"}


def _merge_config(a, b):
    """b (explicit request config) wins over a (template config)."""
    out = dict(a or {})
    for k, v in (b or {}).items():
        if k in ("infoTypes", "customInfoTypes") and v:
            out[k] = v
        elif k == "limits" and isinstance(v, dict):
            out[k] = {**(out.get(k) or {}), **v}
        elif v not in (None, [], {}, ""):
            out[k] = v
    return out


def _scan(text, cfg):
    """-> [{infoType, likelihood, start, end}] (character offsets) for one string, per an InspectConfig."""
    wanted = [x.get("name") for x in (cfg.get("infoTypes") or []) if isinstance(x, dict)]
    for n in wanted:
        if n not in INFO_TYPES and not any((c.get("infoType") or {}).get("name") == n for c in cfg.get("customInfoTypes") or []):
            if unsupported_info_type(n):
                raise _bad("Built-in info type \"%s\" is a real Sensitive Data Protection infoType that Vyomi does not detect (it needs Google's ML models or a country rule set Vyomi does not carry); "
                           "use a custom regex or dictionary infoType instead." % n)
            raise _bad("Invalid built-in info type name \"%s\"." % n)
    use_builtin = set(wanted) if wanted else (set(DEFAULT_INFO_TYPES) if not cfg.get("customInfoTypes") else set())
    if not wanted and cfg.get("customInfoTypes"):
        use_builtin = set(DEFAULT_INFO_TYPES) if cfg.get("includeBuiltin", False) else set()
    found = []
    for name, rx, fn in _DETECTORS:
        if name not in use_builtin:
            continue
        for m in rx.finditer(text):
            lk = fn(text, m)
            if lk:
                found.append({"infoType": name, "likelihood": lk, "start": m.start(), "end": m.end()})
    # phone numbers never report inside a span another detector already owns
    owned = [(f["start"], f["end"]) for f in found if f["infoType"] in _PRIORITY_OVER_PHONE]
    found = [f for f in found if f["infoType"] != "PHONE_NUMBER" or not any(f["start"] < e and s < f["end"] for s, e in owned)]
    # the same text claimed twice by SSN patterns: keep the stronger
    seen = {}
    for f in found:
        k = (f["infoType"], f["start"], f["end"])
        if k not in seen or _LK[f["likelihood"]] > _LK[seen[k]["likelihood"]]:
            seen[k] = f
    found = list(seen.values())
    for c in cfg.get("customInfoTypes") or []:
        nm = (c.get("infoType") or {}).get("name")
        if not nm:
            raise _bad("customInfoTypes[].infoType.name is required.")
        lk = c.get("likelihood") or "VERY_LIKELY"
        if "regex" in c:
            try:
                rx = re.compile((c["regex"] or {}).get("pattern") or "")
            except re.error as e:
                raise _bad("Invalid custom regex: %s" % e)
            grp = (c["regex"].get("groupIndexes") or [0])[0]
            for m in rx.finditer(text):
                found.append({"infoType": nm, "likelihood": lk, "start": m.start(grp), "end": m.end(grp)})
        elif "dictionary" in c:
            words = ((c["dictionary"] or {}).get("wordList") or {}).get("words") or []
            for w in words:
                for m in re.finditer(r"(?<!\w)%s(?!\w)" % re.escape(w), text, re.I):
                    found.append({"infoType": nm, "likelihood": lk, "start": m.start(), "end": m.end()})
        else:
            raise _bad("customInfoTypes[%s] needs `regex` or `dictionary` (Vyomi does not support storedType / surrogateType here)." % nm)
    for f in found:
        f["likelihood"] = f["likelihood"] if f["likelihood"] in _LK else "VERY_LIKELY"
    found.sort(key=lambda f: (f["start"], -f["end"]))
    return found


def _min_lk(cfg):
    m = cfg.get("minLikelihood") or "POSSIBLE"
    if m == "LIKELIHOOD_UNSPECIFIED":
        m = "POSSIBLE"
    if m not in _LK:
        raise _bad("Invalid value at 'inspect_config.min_likelihood': %s" % m)
    return _LK[m]


def _findings_for_item(item, cfg, quote_flag=None):
    """-> list of public Finding dicts for an `item` ({value} | {table})."""
    mn = _min_lk(cfg)
    quote = bool(cfg.get("includeQuote")) if quote_flag is None else quote_flag
    cap = int((cfg.get("limits") or {}).get("maxFindingsPerRequest") or 0)
    per_type = {(x.get("infoType") or {}).get("name"): int(x.get("maxFindings") or 0)
                for x in (cfg.get("limits") or {}).get("maxFindingsPerInfoType") or []}
    out, counts = [], {}
    now = _iso()

    def emit(text, f, loc_extra):
        if _LK[f["likelihood"]] < mn:
            return
        nm = f["infoType"]
        if per_type.get(nm) and counts.get(nm, 0) >= per_type[nm]:
            return
        if cap and len(out) >= cap:
            return
        counts[nm] = counts.get(nm, 0) + 1
        loc = {"byteRange": {"start": str(len(text[:f["start"]].encode())), "end": str(len(text[:f["end"]].encode()))},
               "codepointRange": {"start": str(f["start"]), "end": str(f["end"])}}
        loc.update(loc_extra)
        fd = {"infoType": {"name": nm}, "likelihood": f["likelihood"], "location": loc, "createTime": now,
              "findingId": uuid.uuid4().hex[:16]}
        if quote:
            fd["quote"] = text[f["start"]:f["end"]]
        out.append(fd)

    if "table" in item:
        t = item["table"] or {}
        heads = [(h or {}).get("name", "") for h in t.get("headers") or []]
        for ri, row in enumerate(t.get("rows") or []):
            for ci, cell in enumerate(row.get("values") or []):
                val = (cell or {}).get("stringValue")
                if val is None:
                    val = str((cell or {}).get("integerValue", "")) if "integerValue" in (cell or {}) else ""
                for f in _scan(val, cfg):
                    emit(val, f, {"contentLocations": [{"recordLocation": {
                        "fieldId": {"name": heads[ci] if ci < len(heads) else ""},
                        "tableLocation": {"rowIndex": str(ri)}}}]})
    else:
        text = item.get("value", "")
        if not isinstance(text, str):
            raise _bad("item.value must be a string.")
        for f in _scan(text, cfg):
            emit(text, f, {})
    return out


# ───────────────────────────── de-identification ─────────────────────────────
_MASKS_SKIP = {"NUMERIC": "0123456789", "ALPHA_UPPER_CASE": "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ALPHA_LOWER_CASE": "abcdefghijklmnopqrstuvwxyz",
               "PUNCTUATION": "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~", "WHITESPACE": " \t\n\r\x0b\x0c"}
_ALPHABETS = {"NUMERIC": "0123456789", "HEXADECIMAL": "0123456789ABCDEF", "UPPER_CASE_ALPHA_NUMERIC": "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
              "ALPHA_NUMERIC": "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"}


def _key_bytes(ck, ctx, sizes=(16, 24, 32), transient_len=16):
    ck = ck or {}
    if "unwrapped" in ck:
        try:
            k = base64.b64decode((ck["unwrapped"] or {}).get("key") or "")
        except Exception:
            raise _bad("cryptoKey.unwrapped.key is not valid base64.")
        if len(k) not in sizes:
            raise _bad("cryptoKey.unwrapped.key must be %s bytes." % ", ".join(map(str, sizes)))
        return k
    if "transient" in ck:
        nm = (ck["transient"] or {}).get("name") or "transient"
        return ctx.setdefault("transient%d" % transient_len, {}).setdefault(nm, (uuid.uuid4().bytes * 4)[:transient_len])
    if "kmsWrapped" in ck:
        kw = ck["kmsWrapped"] or {}
        if not kw.get("cryptoKeyName") or not kw.get("wrappedKey"):
            raise _bad("cryptoKey.kmsWrapped needs wrappedKey and cryptoKeyName.")
        kms = ctx.get("_kms")
        if kms is None:
            raise _E(400, "FAILED_PRECONDITION", "Cloud KMS is not attached to this project.")
        try:
            k = kms(kw["cryptoKeyName"], kw["wrappedKey"])
        except _E:
            raise
        except Exception as e:
            raise _E(400, "INVALID_ARGUMENT", "Failed to unwrap cryptoKey.kmsWrapped with %s: %s" % (kw["cryptoKeyName"], e))
        if len(k) not in sizes:
            raise _bad("The unwrapped KMS key must be %s bytes (got %d)." % (", ".join(map(str, sizes)), len(k)))
        return k
    raise _bad("A cryptoKey (unwrapped or transient) is required.")


def _siv(cfg, ctx, enc, data):
    """cryptoDeterministicConfig: AES-SIV (RFC 5297) with the request's cryptoKey (32, 48 or 64 bytes), `context.name` as associated data.
    Encrypt -> base64 of SIV tag + ciphertext; decrypt takes that base64 text back to the original. Needs the `cryptography` package."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESSIV
    except Exception:  # noqa: BLE001
        raise _E(501, "UNIMPLEMENTED", "cryptoDeterministicConfig (AES-SIV) needs the `cryptography` package, which this runtime (Nano / Pyodide) does not provide; "
                                       "use cryptoReplaceFfxFpeConfig or cryptoHashConfig, or run the offline appliance.")
    key = _key_bytes(cfg.get("cryptoKey"), ctx, sizes=(32, 48, 64), transient_len=32)
    ad = [(cfg.get("context") or {}).get("name", "").encode()] if (cfg.get("context") or {}).get("name") else None
    try:
        if enc:
            return base64.b64encode(AESSIV(key).encrypt(data, ad)).decode()
        return AESSIV(key).decrypt(base64.b64decode(data, validate=True), ad)
    except Exception:  # noqa: BLE001
        raise _bad("AES-SIV decryption failed: the value was not produced by this key and context.")


def _radix_alpha(cfg):
    if cfg.get("commonAlphabet"):
        if cfg["commonAlphabet"] not in _ALPHABETS:
            raise _bad("Unsupported commonAlphabet %s." % cfg["commonAlphabet"])
        return _ALPHABETS[cfg["commonAlphabet"]]
    if cfg.get("customAlphabet"):
        a = cfg["customAlphabet"]
        if len(set(a)) != len(a) or len(a) < 2:
            raise _bad("customAlphabet must hold 2 or more distinct characters.")
        return a
    if cfg.get("radix"):
        r = int(cfg["radix"])
        if not 2 <= r <= len(_ALPHABETS["ALPHA_NUMERIC"]):
            raise _bad("radix must be between 2 and 62.")
        return _ALPHABETS["ALPHA_NUMERIC"][:r]
    raise _bad("cryptoReplaceFfxFpeConfig needs commonAlphabet, customAlphabet or radix.")


def _num(s, alpha):
    n = 0
    for ch in s:
        n = n * len(alpha) + alpha.index(ch)
    return n


def _str(n, width, alpha):
    out = []
    for _ in range(width):
        n, r = divmod(n, len(alpha))
        out.append(alpha[r])
    return "".join(reversed(out))


def _fpe(key, text, alpha, enc, tweak=b""):
    if len(text) < 2:
        raise _bad("Format-preserving encryption needs at least 2 characters.")
    if any(c not in alpha for c in text):
        raise _bad("The value holds a character outside the FPE alphabet.")
    R, u = len(alpha), len(text) // 2
    A, B = text[:u], text[u:]

    def f(i, half, width):
        d = hmac.new(key, tweak + b"|%d|%d|" % (i, len(text)) + half.encode(), hashlib.sha256).digest()
        return int.from_bytes(d, "big") % (R ** width)
    rounds = 10
    if enc:
        for i in range(rounds):
            A, B = B, _str((_num(A, alpha) + f(i, B, len(A))) % (R ** len(A)), len(A), alpha)
    else:
        for i in reversed(range(rounds)):
            A, B = _str((_num(B, alpha) - f(i, A, len(B))) % (R ** len(B)), len(B), alpha), A
    return A + B


def _mask(cfg, v):
    ch = (cfg.get("maskingCharacter") or "*")[:1]
    n = int(cfg.get("numberToMask") or 0)
    skip = set()
    for c in cfg.get("charactersToIgnore") or []:
        if c.get("charactersToSkip"):
            skip |= set(c["charactersToSkip"])
        if c.get("commonCharactersToIgnore"):
            skip |= set(_MASKS_SKIP.get(c["commonCharactersToIgnore"], ""))
    idx = [i for i, c in enumerate(v) if c not in skip]
    if cfg.get("reverseOrder"):
        idx = list(reversed(idx))
    pick = set(idx if n <= 0 else idx[:n])
    return "".join(ch if i in pick else c for i, c in enumerate(v))


def _primitive(prim, value, itype, ctx):
    """-> (new_value, transformation_kind)."""
    if "replaceConfig" in prim:
        nv = (prim["replaceConfig"] or {}).get("newValue") or {}
        for k, x in nv.items():
            if k.endswith("Value"):
                return str(x), "replaceConfig"
        raise _bad("replaceConfig.newValue is empty.")
    if "replaceWithInfoTypeConfig" in prim:
        return "[%s]" % itype, "replaceWithInfoTypeConfig"
    if "redactConfig" in prim:
        return "", "redactConfig"
    if "characterMaskConfig" in prim:
        return _mask(prim["characterMaskConfig"] or {}, value), "characterMaskConfig"
    if "cryptoHashConfig" in prim:
        k = _key_bytes((prim["cryptoHashConfig"] or {}).get("cryptoKey"), ctx)
        return hmac.new(k, value.encode(), hashlib.sha256).hexdigest().upper(), "cryptoHashConfig"
    if "cryptoReplaceFfxFpeConfig" in prim:
        c = prim["cryptoReplaceFfxFpeConfig"] or {}
        k = _key_bytes(c.get("cryptoKey"), ctx)
        alpha = _radix_alpha(c)
        ct = _fpe(k, value, alpha, True, (c.get("context") or {}).get("name", "").encode())
        s = (c.get("surrogateInfoType") or {}).get("name")
        return ("%s(%d):%s" % (s, len(ct), ct)) if s else ct, "cryptoReplaceFfxFpeConfig"
    if "cryptoDeterministicConfig" in prim:
        c = prim["cryptoDeterministicConfig"] or {}
        ct = _siv(c, ctx, True, value.encode())
        s = (c.get("surrogateInfoType") or {}).get("name")
        return ("%s(%d):%s" % (s, len(ct), ct)) if s else ct, "cryptoDeterministicConfig"
    for k in _TYPED:
        if k in prim:
            cell = {"stringValue": value}
            _typed(prim, cell, None, ctx)
            if "stringValue" in cell:
                return cell["stringValue"], k
            return str(next(iter(cell.values()))), k
    raise _bad("primitiveTransformation must set one transformation.")


_TYPED = ("dateShiftConfig", "fixedSizeBucketingConfig", "bucketingConfig", "timePartConfig")
_VKINDS = ("integerValue", "floatValue", "stringValue", "booleanValue", "timestampValue", "dateValue", "timeValue")


def _cell_kind(cell):
    for k in _VKINDS:
        if k in cell:
            return k
    return None


def _cell_date(cell):
    """A Value -> datetime, or None. dateValue {year,month,day}, timestampValue RFC 3339, stringValue ISO date (Vyomi)."""
    from datetime import date as _d
    k = _cell_kind(cell)
    try:
        if k == "dateValue":
            d = cell["dateValue"]
            return datetime(int(d["year"]), int(d["month"]), int(d["day"]), tzinfo=timezone.utc)
        if k == "timestampValue":
            return datetime.fromisoformat(str(cell["timestampValue"]).replace("Z", "+00:00"))
        if k == "stringValue":
            m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}):(\d{2}))?", str(cell["stringValue"]))
            if m:
                return datetime(*[int(x or 0) for x in m.groups()], tzinfo=timezone.utc)
    except (ValueError, KeyError, TypeError):
        return None
    return None


def _cell_num(v):
    if not isinstance(v, dict):
        return None
    for k in ("integerValue", "floatValue"):
        if k in v:
            try:
                return float(v[k])
            except (TypeError, ValueError):
                return None
    return None


def _fmt(x):
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def _typed(prim, cell, row, ctx):
    """dateShift / bucketing / timePart on one table cell (`row` = {header: cell}), in place."""
    from datetime import timedelta
    if "dateShiftConfig" in prim:
        c = prim["dateShiftConfig"] or {}
        lo, hi = c.get("lowerBoundDays"), c.get("upperBoundDays")
        if lo is None or hi is None:
            raise _bad("dateShiftConfig needs lowerBoundDays and upperBoundDays.")
        lo, hi = int(lo), int(hi)
        if lo > hi or max(abs(lo), abs(hi)) > 365250:
            raise _bad("dateShiftConfig bounds must satisfy lowerBoundDays <= upperBoundDays and stay within 365250 days.")
        if bool(c.get("context")) != bool(c.get("cryptoKey")):
            raise _bad("dateShiftConfig: context and cryptoKey must be set together.")
        dt = _cell_date(cell)
        if dt is None:
            raise _bad("dateShiftConfig applies to date, timestamp or ISO-date string values.")
        span = hi - lo + 1
        if c.get("cryptoKey"):
            cname = (c["context"] or {}).get("name", "")
            ctxv = _cell_str((row or {}).get(cname)) if row is not None else ""
            if row is not None and cname not in row:
                raise _bad("dateShiftConfig.context field '%s' is not a field of the record." % cname)
            h = hmac.new(_key_bytes(c["cryptoKey"], ctx), (cname + "|" + ctxv).encode(), hashlib.sha256).digest()
            shift = lo + int.from_bytes(h[:8], "big") % span
        else:
            shift = lo + uuid.uuid4().int % span
        out = dt + timedelta(days=shift)
        k = _cell_kind(cell)
        if k == "dateValue":
            cell["dateValue"] = {"year": out.year, "month": out.month, "day": out.day}
        elif k == "timestampValue":
            cell["timestampValue"] = out.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            cell["stringValue"] = out.strftime("%Y-%m-%d" if len(str(cell["stringValue"])) <= 10 else "%Y-%m-%dT%H:%M:%S")
        return "dateShiftConfig"
    if "timePartConfig" in prim:
        part = (prim["timePartConfig"] or {}).get("partToExtract")
        dt = _cell_date(cell)
        if dt is None:
            raise _bad("timePartConfig applies to date, timestamp or ISO-date string values.")
        f = {"YEAR": lambda d: d.year, "MONTH": lambda d: d.month, "DAY_OF_MONTH": lambda d: d.day, "DAY_OF_WEEK": lambda d: d.isoweekday(),
             "WEEK_OF_YEAR": lambda d: d.isocalendar()[1], "HOUR_OF_DAY": lambda d: d.hour}.get(part)
        if f is None:
            raise _bad("timePartConfig.partToExtract must be YEAR, MONTH, DAY_OF_MONTH, DAY_OF_WEEK, WEEK_OF_YEAR or HOUR_OF_DAY.")
        for k in _VKINDS:
            cell.pop(k, None)
        cell["integerValue"] = str(f(dt))
        return "timePartConfig"
    if "fixedSizeBucketingConfig" in prim:
        c = prim["fixedSizeBucketingConfig"] or {}
        lo, hi, size = _cell_num(c.get("lowerBound")), _cell_num(c.get("upperBound")), c.get("bucketSize")
        if lo is None or hi is None or size is None or float(size) <= 0 or lo >= hi:
            raise _bad("fixedSizeBucketingConfig needs numeric lowerBound < upperBound and bucketSize > 0.")
        x = _cell_num(cell) if _cell_kind(cell) in ("integerValue", "floatValue") else None
        if x is None and _cell_kind(cell) == "stringValue":
            try:
                x = float(cell["stringValue"])
            except ValueError:
                x = None
        if x is None:
            raise _bad("fixedSizeBucketingConfig applies to numeric values.")
        size = float(size)
        if x < lo:
            label = "-" + _fmt(lo)
        elif x > hi:
            label = _fmt(hi) + "+"
        else:
            b = lo + int((x - lo) // size) * size
            label = "%s-%s" % (_fmt(b), _fmt(min(b + size, hi)))
        for k in _VKINDS:
            cell.pop(k, None)
        cell["stringValue"] = label
        return "fixedSizeBucketingConfig"
    c = prim["bucketingConfig"] or {}
    bs = c.get("buckets") or []
    if not bs:
        raise _bad("bucketingConfig needs at least one bucket.")
    x = _cell_num(cell) if _cell_kind(cell) in ("integerValue", "floatValue") else None
    if x is None:
        raise _bad("bucketingConfig applies to numeric values.")
    spans = sorted((_cell_num(b.get("min")) if b.get("min") else float("-inf"), _cell_num(b.get("max")) if b.get("max") else float("inf")) for b in bs)
    if any(spans[i][1] > spans[i + 1][0] for i in range(len(spans) - 1)):
        raise _bad("bucketingConfig buckets must not overlap.")
    for b in bs:
        mn = _cell_num(b["min"]) if b.get("min") else float("-inf")
        mx = _cell_num(b["max"]) if b.get("max") else float("inf")
        if not b.get("replacementValue"):
            raise _bad("bucketingConfig buckets need replacementValue.")
        if mn <= x < mx:
            for k in _VKINDS:
                cell.pop(k, None)
            cell.update(json.loads(json.dumps(b["replacementValue"])))
            break
    return "bucketingConfig"


def _cell_str(cell):
    k = _cell_kind(cell or {})
    if k is None:
        return ""
    v = cell[k]
    return json.dumps(v, sort_keys=True) if isinstance(v, dict) else str(v)


_TYPES = {"dateShiftConfig": "DATE_SHIFT", "fixedSizeBucketingConfig": "FIXED_SIZE_BUCKETING", "bucketingConfig": "BUCKETING", "timePartConfig": "TIME_PART",
          "replaceConfig": "REPLACE_VALUE", "replaceWithInfoTypeConfig": "REPLACE_WITH_INFO_TYPE", "redactConfig": "REDACT",
          "characterMaskConfig": "CHARACTER_MASK", "cryptoHashConfig": "CRYPTO_HASH", "cryptoReplaceFfxFpeConfig": "CRYPTO_REPLACE_FFX_FPE"}


def _deid_text(text, cfg, deid, ctx, summary):
    finds = _scan(text, cfg)
    mn = _min_lk(cfg)
    finds = [f for f in finds if _LK[f["likelihood"]] >= mn]
    trs = ((deid.get("infoTypeTransformations") or {}).get("transformations")) or []
    out, last, nb = [], 0, 0
    for f in finds:
        if f["start"] < last:
            continue
        tr = next((t for t in trs if not t.get("infoTypes") or any(i.get("name") == f["infoType"] for i in t["infoTypes"])), None)
        if tr is None:
            continue
        orig = text[f["start"]:f["end"]]
        new, kind = _primitive(tr.get("primitiveTransformation") or {}, orig, f["infoType"], ctx)
        out += [text[last:f["start"]], new]
        last = f["end"]
        nb += len(orig.encode())
        s = summary.setdefault((f["infoType"], kind), {"count": 0, "bytes": 0})
        s["count"] += 1
        s["bytes"] += len(orig.encode())
    out.append(text[last:])
    return "".join(out), nb


def _deidentify(p, templates, kms=None):
    item = p.get("item") or {}
    cfg = _merge_config(_tpl_cfg(templates, "inspect", p.get("inspectTemplateName")), p.get("inspectConfig") or {})
    deid = p.get("deidentifyConfig") or _tpl_cfg(templates, "deid", p.get("deidentifyTemplateName"), "deidentifyConfig")
    if not deid:
        raise _bad("deidentifyConfig or deidentifyTemplateName is required.")
    ctx, summary, total = {"_kms": kms}, {}, 0
    if "table" in item:
        t = json.loads(json.dumps(item["table"]))
        heads = [(h or {}).get("name", "") for h in t.get("headers") or []]
        rts = ((deid.get("recordTransformations") or {}).get("fieldTransformations")) or []
        for row in t.get("rows") or []:
            byname = {heads[i]: c for i, c in enumerate(row.get("values") or []) if i < len(heads)}
            original = json.loads(json.dumps(byname))
            for ci, cell in enumerate(row.get("values") or []):
                nm = heads[ci] if ci < len(heads) else ""
                fts = [x for x in rts if any(fl.get("name") == nm for fl in x.get("fields") or [])]
                val = (cell or {}).get("stringValue", "")
                if fts and any(k in fts[0].get("primitiveTransformation", {}) for k in _TYPED):
                    prim = fts[0]["primitiveTransformation"]
                    kind = _typed(prim, cell, original, ctx)
                    s = summary.setdefault((nm, kind), {"count": 0, "bytes": 0})
                    s["count"] += 1
                    s["bytes"] += len(_cell_str(original.get(nm)).encode())
                    total += len(_cell_str(original.get(nm)).encode())
                elif fts and "primitiveTransformation" in fts[0]:
                    new, kind = _primitive(fts[0]["primitiveTransformation"], val, nm, ctx)
                    s = summary.setdefault((nm, kind), {"count": 0, "bytes": 0})
                    s["count"] += 1
                    s["bytes"] += len(val.encode())
                    total += len(val.encode())
                    cell["stringValue"] = new
                elif "infoTypeTransformations" in deid:
                    cell["stringValue"], nb = _deid_text(val, cfg, deid, ctx, summary)
                    total += nb
        out_item = {"table": t}
    else:
        v, total = _deid_text(item.get("value", ""), cfg, deid, ctx, summary)
        out_item = {"value": v}
    ov = {"transformedBytes": str(total), "transformationSummaries": [
        {"infoType": {"name": k[0]}, "transformation": {"type": _TYPES.get(k[1], "TRANSFORMATION_TYPE_UNSPECIFIED"), "info": {}},
         "results": [{"count": str(v["count"]), "code": "SUCCESS"}], "transformedBytes": str(v["bytes"])}
        for k, v in sorted(summary.items())]}
    return {"item": out_item, "overview": ov}


def _reidentify(p, templates, kms=None):
    item = p.get("item") or {}
    cfg = p.get("reidentifyConfig") or _tpl_cfg(templates, "deid", p.get("reidentifyTemplateName"), "deidentifyConfig")
    trs = ((cfg.get("infoTypeTransformations") or {}).get("transformations")) or []
    ctx, count = {"_kms": kms}, 0
    text = item.get("value", "")
    for tr in trs:
        prim_ = tr.get("primitiveTransformation") or {}
        sc = prim_.get("cryptoDeterministicConfig")
        if sc is not None:
            sur = (sc.get("surrogateInfoType") or {}).get("name")
            if not sur:
                raise _bad("cryptoDeterministicConfig re-identification requires surrogateInfoType (the surrogate that marks the encrypted spans).")

            def rep_siv(m, sc=sc):
                nonlocal count
                if len(m.group(2)) != int(m.group(1)):
                    return m.group(0)
                count += 1
                return _siv(sc, ctx, False, m.group(2)).decode("utf-8", "replace")
            text = re.sub(re.escape(sur) + r"\((\d+)\):([A-Za-z0-9+/=]+)", rep_siv, text)
            continue
        c = prim_.get("cryptoReplaceFfxFpeConfig")
        if not c:
            raise _bad("reidentify supports only cryptoReplaceFfxFpeConfig and cryptoDeterministicConfig.")
        k = _key_bytes(c.get("cryptoKey"), ctx)
        alpha = _radix_alpha(c)
        sur = (c.get("surrogateInfoType") or {}).get("name")
        tweak = (c.get("context") or {}).get("name", "").encode()
        if sur:
            def rep(m, k=k, alpha=alpha, tweak=tweak):
                nonlocal count
                n = int(m.group(1))
                ct = m.group(2)
                if len(ct) != n:
                    return m.group(0)
                count += 1
                return _fpe(k, ct, alpha, False, tweak)
            text = re.sub(re.escape(sur) + r"\((\d+)\):(\S+)", rep, text)
        else:
            text = _fpe(k, text, alpha, False, tweak)
            count += 1
    return {"item": {"value": text}, "overview": {"transformedBytes": str(len(item.get("value", "").encode())), "transformationSummaries": []}}


# ───────────────────────────── resources ─────────────────────────────
def _st(store):
    if getattr(store, "ext", None) is None:
        store.ext = {}
    d = store.ext.setdefault("dlp", {})
    for k in ("inspect", "deid", "triggers", "jobs", "findings", "discovery", "tprofiles", "cprofiles", "fprofiles"):
        d.setdefault(k, {})
    return d


def _tpl_cfg(st, kind, name, field="inspectConfig"):
    if not name:
        return {}
    t = st[kind].get(name)
    if not t:
        raise _E(404, "NOT_FOUND", "Template not found: %s" % name)
    return t.get(field) or {}


def _page(items, q, key):
    size = int(q.get("pageSize") or 0) or 100
    off = int(q.get("pageToken") or 0)
    chunk = items[off:off + size]
    out = {key: chunk}
    if off + size < len(items):
        out["nextPageToken"] = str(off + size)
    return out


_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


def _mk_id(given, prefix=""):
    if given:
        if not _ID_RE.match(given):
            raise _bad("The id must match [a-zA-Z\\d-_]+ and be at most 100 characters.")
        return given
    return prefix + uuid.uuid4().hex[:16]


def _template_crud(st, kind, field, collection, parent, method, rest, verb, payload, q):
    store = st[kind]
    if not rest:
        if method == "POST":
            tpl = json.loads(json.dumps(payload.get(field) or {}))
            if not tpl:
                raise _bad("%s is required." % field)
            tid = _mk_id(payload.get("templateId")) if payload.get("templateId") else uuid.uuid4().hex[:20]
            name = "%s/%s/%s" % (parent, collection, tid)
            if name in store:
                raise _E(409, "ALREADY_EXISTS", "Template already exists: %s" % name)
            now = _iso()
            tpl.update(name=name, createTime=now, updateTime=now)
            store[name] = tpl
            return tpl
        if method == "GET":
            items = sorted((t for n, t in store.items() if n.startswith(parent + "/" + collection + "/")), key=lambda t: t["createTime"])
            return _page(items, q, collection)
        raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
    name = "%s/%s/%s" % (parent, collection, rest[0])
    if method == "GET":
        if name not in store:
            raise _E(404, "NOT_FOUND", "Template not found: %s" % name)
        return store[name]
    if method == "PATCH":
        if name not in store:
            raise _E(404, "NOT_FOUND", "Template not found: %s" % name)
        upd = payload.get(field) or {}
        mask = [m.strip() for m in (payload.get("updateMask") or "").split(",") if m.strip()]
        for k in (mask or list(upd)):
            if k in upd:
                store[name][k] = upd[k]
        store[name]["updateTime"] = _iso()
        return store[name]
    if method == "DELETE":
        if store.pop(name, None) is None:
            raise _E(404, "NOT_FOUND", "Template not found: %s" % name)
        return {}
    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)


# ───────────────────────────── Cloud Storage jobs ─────────────────────────────
def _gcs_objects(gcs, spec):
    """cloudStorageOptions -> [(bucket, name, bytes, skipped_reason)]."""
    from urllib.parse import quote
    try:
        from core import gcp_storage_core as g
    except ImportError:   # pragma: no cover
        import gcp_storage_core as g  # type: ignore
    fs = (spec or {}).get("fileSet") or {}
    limit = int((spec or {}).get("bytesLimitPerFile") or 0)
    if gcs is None:
        raise _E(400, "FAILED_PRECONDITION", "Cloud Storage is not attached to this project.")
    if fs.get("url"):
        m = re.match(r"^gs://([^/]+)(?:/(.*))?$", fs["url"])
        if not m:
            raise _bad("fileSet.url must look like gs://bucket/prefix*.")
        bucket, pat = m.group(1), m.group(2) or ""
        prefix = pat.split("*", 1)[0]
        rx = re.compile("^" + ".*".join(re.escape(x) for x in pat.split("*")) + ("$" if "*" in pat else ".*$")) if pat else None
    elif fs.get("regexFileSet"):
        r = fs["regexFileSet"]
        bucket, prefix = r.get("bucketName"), ""
        inc = [re.compile(x) for x in r.get("includeRegex") or []] or [re.compile(".*")]
        exc = [re.compile(x) for x in r.get("excludeRegex") or []]
        rx = None
    else:
        raise _bad("cloudStorageOptions.fileSet needs `url` or `regexFileSet`.")
    if not bucket or not gcs.bucket_exists(bucket):
        raise _E(404, "NOT_FOUND", "Bucket `%s` does not exist." % bucket)
    lst = g.dispatch(gcs, "GET", "/storage/v1/b/%s/o" % bucket, {"prefix": prefix}, {}, b"")
    names = [o["name"] for o in (json.loads(lst.body).get("items") or []) if not o["name"].endswith("/")]
    out = []
    for n in names:
        if fs.get("url"):
            if rx is not None and not rx.match(n):
                continue
        else:
            if not any(i.search(n) for i in inc) or any(e.search(n) for e in exc):
                continue
        r = g.dispatch(gcs, "GET", "/storage/v1/b/%s/o/%s" % (bucket, quote(n, safe="")), {"alt": "media"}, {}, b"")
        if r.status != 200:
            continue
        data = bytes(r.body)
        if limit:
            data = data[:limit]
        out.append((bucket, n, data, "binary" if b"\x00" in data[:4096] else None))
    return out


def _bq():
    try:
        from core import gcp_bigquery_core as b
    except ImportError:   # pragma: no cover
        import gcp_bigquery_core as b  # type: ignore
    return b


def _bq_table(gcs, ref, what="Table"):
    ref = ref or {}
    pid, did, tid = ref.get("projectId"), ref.get("datasetId"), ref.get("tableId")
    if not (pid and did and tid):
        raise _bad("%s reference needs projectId, datasetId and tableId." % what)
    if gcs is None:
        raise _E(400, "FAILED_PRECONDITION", "BigQuery is not attached to this project.")
    try:   # a project NUMBER (or the legacy pseudo-numbers) names the same project as its id
        from core import gcp_project as _gp
        pid = _gp.resolve(pid) or pid
    except Exception:
        pass
    ds = _bq().state(gcs)["datasets"].get("%s:%s" % (pid, did))
    t = (ds or {}).get("tables", {}).get(tid)
    if t is None:
        raise _E(404, "NOT_FOUND", "Not found: Table %s:%s.%s" % (pid, did, tid))
    return ds, t


def _bq_rows(t, opts):
    """Rows selected by BigQueryOptions (rowsLimit / rowsLimitPercent / sampleMethod), field filters applied."""
    rows = t["rows"]
    lim = int(opts.get("rowsLimit") or 0)
    pct = int(opts.get("rowsLimitPercent") or 0)
    if lim and pct:
        raise _bad("Only one of rowsLimit and rowsLimitPercent may be set.")
    if pct:
        if not 1 <= pct <= 100:
            raise _bad("rowsLimitPercent must be between 1 and 100.")
        lim = max(1, len(rows) * pct // 100)
    if lim and lim < len(rows):
        method = opts.get("sampleMethod") or "TOP"
        if method not in ("TOP", "RANDOM_START", "SAMPLE_METHOD_UNSPECIFIED"):
            raise _bad("Invalid sampleMethod %s." % method)
        start = (int(hashlib.sha256(t["id"].encode()).hexdigest(), 16) % (len(rows) - lim + 1)) if method == "RANDOM_START" else 0
        rows = rows[start:start + lim]
        offset = start
    else:
        offset = 0
    inc = {f.get("name") for f in opts.get("includedFields") or []}
    exc = {f.get("name") for f in opts.get("excludedFields") or []}
    cols = [f["name"] for f in t["schema"] if (not inc or f["name"] in inc) and f["name"] not in exc]
    return rows, cols, offset


def _inspect_bq(st, cfg, mn, opts, gcs, findings, stats):
    ref = (opts or {}).get("tableReference") or {}
    ds, t = _bq_table(gcs, ref)
    rows, cols, offset = _bq_rows(t, opts)
    ids = [f.get("name") for f in opts.get("identifyingFields") or []]
    processed = 0
    for ri, row in enumerate(rows):
        for c in cols:
            v = row.get(c)
            if v is None:
                continue
            text = str(v)
            processed += len(text.encode())
            for f in _scan(text, cfg):
                if _LK[f["likelihood"]] < mn:
                    continue
                stats[f["infoType"]] = stats.get(f["infoType"], 0) + 1
                fd = {"infoType": {"name": f["infoType"]}, "likelihood": f["likelihood"],
                      "location": {"byteRange": {"start": str(len(text[:f["start"]].encode())), "end": str(len(text[:f["end"]].encode()))},
                                   "contentLocations": [{"containerName": "%s.%s.%s" % (ref["projectId"], ref["datasetId"], ref["tableId"]),
                                                         "recordLocation": {"recordKey": {"bigQueryKey": {"tableReference": ref, "rowNumber": str(offset + ri)},
                                                                                          **({"idValues": [str(row.get(i)) for i in ids]} if ids else {})},
                                                                            "fieldId": {"name": c}, "tableLocation": {"rowIndex": str(offset + ri)}}}]},
                      "resourceName": "projects/%s/datasets/%s/tables/%s" % (ref["projectId"], ref["datasetId"], ref["tableId"]), "createTime": _iso()}
                if cfg.get("includeQuote"):
                    fd["quote"] = text[f["start"]:f["end"]]
                findings.append(fd)
    return processed, sum(len(str(v).encode()) for r_ in t["rows"] for v in r_.values() if v is not None)


def _save_findings(gcs, actions, name, findings):
    """actions[].saveFindings.outputConfig.table -> a flat Vyomi table (the real output schema is nested; this one is flat)."""
    for a in actions or []:
        sf = (a or {}).get("saveFindings")
        if not sf:
            continue
        ref = ((sf.get("outputConfig") or {}).get("table")) or {}
        if not (ref.get("projectId") and ref.get("datasetId")):
            raise _bad("saveFindings.outputConfig.table needs projectId and datasetId.")
        tid = ref.get("tableId") or "dlp_googleapis_" + datetime.now(timezone.utc).strftime("%Y_%m_%d_%H%M%S")
        schema = [{"name": n, "type": "STRING"} for n in ("job_name", "info_type", "likelihood", "quote", "byte_start", "byte_end", "resource_name", "field_name", "row_index", "create_time")]
        b = _bq()
        ds = _bq().state(gcs)["datasets"].get("%s:%s" % (ref["projectId"], ref["datasetId"]))
        old = ((ds or {}).get("tables", {}).get(tid) or {}).get("rows", [])
        rows = list(old)
        for f in findings:
            cl = ((f.get("location") or {}).get("contentLocations") or [{}])[0].get("recordLocation") or {}
            rows.append({"job_name": name, "info_type": f["infoType"]["name"], "likelihood": f["likelihood"], "quote": f.get("quote"),
                         "byte_start": f["location"]["byteRange"]["start"], "byte_end": f["location"]["byteRange"]["end"], "resource_name": f.get("resourceName"),
                         "field_name": (cl.get("fieldId") or {}).get("name"), "row_index": (cl.get("tableLocation") or {}).get("rowIndex"), "create_time": f["createTime"]})
        b.put_table(gcs, ref["projectId"], ref["datasetId"], tid, schema, rows)


def _hybrid_cfg(ij):
    return ((ij or {}).get("storageConfig") or {}).get("hybridOptions")


def _job_obj(name, job_cfg, state, cfg=None):
    now = _iso()
    return {"name": name, "type": "INSPECT_JOB", "state": state, "inspectDetails": {
        "requestedOptions": {"jobConfig": job_cfg.get("inspectJob") or {}},
        "result": {"processedBytes": "0", "totalEstimatedBytes": "0", "infoTypeStats": []}},
        "createTime": now, "startTime": now}


def _run_job(st, name, job_cfg, gcs, trigger=None):
    ij = job_cfg.get("inspectJob") or {}
    cfg = _merge_config(_tpl_cfg(st, "inspect", ij.get("inspectTemplateName")), ij.get("inspectConfig") or {})
    mn = _min_lk(cfg)
    storage = ij.get("storageConfig") or {}
    kinds = [k for k in ("cloudStorageOptions", "bigQueryOptions", "hybridOptions", "datastoreOptions") if k in storage]
    if len(kinds) != 1:
        raise _bad("storageConfig needs exactly one of cloudStorageOptions, bigQueryOptions or hybridOptions.")
    if kinds[0] == "datastoreOptions":
        raise _bad("Datastore is not supported by Vyomi; use cloudStorageOptions, bigQueryOptions or hybridOptions.")
    if kinds[0] == "hybridOptions":
        job = _job_obj(name, job_cfg, "ACTIVE")
        job["inspectDetails"]["result"]["hybridStats"] = {"processedCount": "0", "abortedCount": "0", "pendingCount": "0"}
        if trigger:
            job["jobTriggerName"] = trigger
        st["jobs"][name] = job
        st["findings"][name] = []
        return job
    stats, findings, processed, total = {}, [], 0, 0
    if kinds[0] == "bigQueryOptions":
        processed, total = _inspect_bq(st, cfg, mn, storage["bigQueryOptions"], gcs, findings, stats)
    else:
        objs = _gcs_objects(gcs, storage["cloudStorageOptions"])
        total = sum(len(o[2]) for o in objs)
        for bucket, oname, data, skip in objs:
            if skip:
                continue
            processed += len(data)
            text = data.decode("utf-8", "replace")
            for f in _scan(text, cfg):
                if _LK[f["likelihood"]] < mn:
                    continue
                stats[f["infoType"]] = stats.get(f["infoType"], 0) + 1
                fd = {"infoType": {"name": f["infoType"]}, "likelihood": f["likelihood"],
                      "location": {"byteRange": {"start": str(len(text[:f["start"]].encode())), "end": str(len(text[:f["end"]].encode()))}},
                      "resourceName": "gs://%s/%s" % (bucket, oname), "createTime": _iso()}
                if cfg.get("includeQuote"):
                    fd["quote"] = text[f["start"]:f["end"]]
                findings.append(fd)
    cap = int((cfg.get("limits") or {}).get("maxFindingsPerRequest") or 0)
    if cap:
        findings = findings[:cap]
    _save_findings(gcs, ij.get("actions"), name, findings)
    job = _job_obj(name, job_cfg, "DONE")
    job["inspectDetails"]["result"] = {"processedBytes": str(processed), "totalEstimatedBytes": str(total),
                                       "infoTypeStats": [{"infoType": {"name": k}, "count": str(v)} for k, v in sorted(stats.items())]}
    job["endTime"] = job["createTime"]
    if trigger:
        job["jobTriggerName"] = trigger
    st["jobs"][name] = job
    st["findings"][name] = findings
    return job


# ───────────────────────────── hybrid inspection ─────────────────────────────
def _hybrid_inspect(st, job_name, payload):
    job = st["jobs"][job_name]
    if job["state"] != "ACTIVE" or not _hybrid_cfg((job["inspectDetails"]["requestedOptions"] or {}).get("jobConfig")) and "hybridStats" not in job["inspectDetails"]["result"]:
        raise _E(400, "FAILED_PRECONDITION", "Job %s is not an active hybrid job." % job_name)
    hybrid = _hybrid_cfg(job["inspectDetails"]["requestedOptions"]["jobConfig"]) or {}
    hi = payload.get("hybridItem") or {}
    item, fd = hi.get("item") or {}, hi.get("findingDetails") or {}
    if not item:
        raise _bad("hybridItem.item is required.")
    labels = {**(hybrid.get("labels") or {}), **(fd.get("labels") or {})}
    for k in hybrid.get("requiredFindingLabelKeys") or []:
        if k not in labels:
            raise _bad("The finding labels must contain the required key '%s'." % k)
    cfg = _merge_config(_tpl_cfg(st, "inspect", ((job["inspectDetails"]["requestedOptions"]["jobConfig"]) or {}).get("inspectTemplateName")),
                        ((job["inspectDetails"]["requestedOptions"]["jobConfig"]) or {}).get("inspectConfig") or {})
    cd = fd.get("containerDetails") or {}
    fs = _findings_for_item(item, cfg)
    for f in fs:
        f["location"]["container"] = cd
        f["labels"] = labels
        f["resourceName"] = cd.get("fullPath") or cd.get("relativePath") or ""
        if fd.get("rowOffset") is not None:
            f["location"]["rowOffset"] = fd["rowOffset"]
    st["findings"][job_name].extend(fs)
    r = job["inspectDetails"]["result"]
    counts = {x["infoType"]["name"]: int(x["count"]) for x in r["infoTypeStats"]}
    for f in fs:
        counts[f["infoType"]["name"]] = counts.get(f["infoType"]["name"], 0) + 1
    r["infoTypeStats"] = [{"infoType": {"name": k}, "count": str(v)} for k, v in sorted(counts.items())]
    r["processedBytes"] = str(int(r["processedBytes"]) + len((item.get("value") or json.dumps(item.get("table") or {})).encode()))
    r["hybridStats"]["processedCount"] = str(int(r["hybridStats"]["processedCount"]) + 1)
    return {}


# ───────────────────────────── risk analysis ─────────────────────────────
_RISK_BUCKETS = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 10), (11, 20), (21, 50), (51, 100), (101, 500), (501, 1000), (1001, 5000), (5001, None)]


def _rv(v):
    if v is None:
        return {}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        return {"floatValue": v}
    return {"stringValue": str(v)}


def _bucket_of(size):
    for i, (lo, hi) in enumerate(_RISK_BUCKETS):
        if size >= lo and (hi is None or size <= hi):
            return i
    return len(_RISK_BUCKETS) - 1


def _run_risk(st, name, job_cfg, gcs):
    rj = job_cfg.get("riskJob") or {}
    pm = rj.get("privacyMetric") or {}
    kinds = [k for k in pm if k.endswith("Config")]
    if len(kinds) != 1:
        raise _bad("riskJob.privacyMetric needs exactly one metric config.")
    kind = kinds[0]
    if kind not in ("kAnonymityConfig", "lDiversityConfig"):
        raise _bad("%s is not supported by Vyomi (supported: kAnonymityConfig, lDiversityConfig)." % kind)
    mc = pm[kind] or {}
    quasi = [(q or {}).get("name") for q in mc.get("quasiIds") or []]
    if not quasi or not all(quasi):
        raise _bad("%s.quasiIds needs at least one field." % kind)
    ds, t = _bq_table(gcs, rj.get("sourceTable"), "sourceTable")
    cols = {f["name"] for f in t["schema"]}
    sens = None
    if kind == "lDiversityConfig":
        sens = (mc.get("sensitiveAttribute") or {}).get("name")
        if not sens:
            raise _bad("lDiversityConfig.sensitiveAttribute is required.")
    for f in quasi + ([sens] if sens else []):
        if f not in cols:
            raise _bad("Field '%s' was not found in table %s." % (f, t["id"]))
    classes = {}
    for row in t["rows"]:
        classes.setdefault(tuple(row.get(q) for q in quasi), []).append(row)
    buckets = {}
    for key, rows in sorted(classes.items(), key=lambda kv: (-len(kv[1]), [str(x) for x in kv[0]])):
        size = len(rows)
        entry = {"quasiIdsValues": [_rv(v) for v in key], "equivalenceClassSize": str(size)}
        if kind == "lDiversityConfig":
            freq = {}
            for r_ in rows:
                freq[r_.get(sens)] = freq.get(r_.get(sens), 0) + 1
            entry["topSensitiveValues"] = [{"value": _rv(v), "count": str(c)} for v, c in sorted(freq.items(), key=lambda kv: (-kv[1], str(kv[0])))[:10]]
            entry["numDistinctSensitiveValues"] = str(len(freq))
            bi = _bucket_of(len(freq))
        else:
            bi = _bucket_of(size)
        b = buckets.setdefault(bi, {"records": 0, "values": [], "classes": 0})
        b["records"] += size
        b["classes"] += 1
        if len(b["values"]) < 100:
            b["values"].append(entry)
    out = []
    for bi in sorted(buckets):
        lo, hi = _RISK_BUCKETS[bi]
        b = buckets[bi]
        lk, hk = ("equivalenceClassSizeLowerBound", "equivalenceClassSizeUpperBound") if kind == "kAnonymityConfig" else ("sensitiveValueFrequencyLowerBound", "sensitiveValueFrequencyUpperBound")
        out.append({lk: str(lo), **({hk: str(hi)} if hi is not None else {}), "bucketSize": str(b["records"]), "bucketValues": b["values"], "bucketValueCount": str(b["classes"])})
    res = {"kAnonymityResult": {"equivalenceClassHistogramBuckets": out}} if kind == "kAnonymityConfig" else {"lDiversityResult": {"sensitiveValueFrequencyHistogramBuckets": out}}
    now = _iso()
    job = {"name": name, "type": "RISK_ANALYSIS_JOB", "state": "DONE", "createTime": now, "startTime": now, "endTime": now,
           "riskDetails": {"requestedPrivacyMetric": pm, "requestedSourceTable": rj["sourceTable"], "requestedOptions": {"jobConfig": rj}, **res}}
    st["jobs"][name] = job
    st["findings"][name] = []
    return job


def _jobs(st, store_gcs, parent, method, rest, verb, payload, q):
    if not rest:
        if method == "POST":
            if not payload.get("inspectJob") and not payload.get("riskJob"):
                raise _bad("inspectJob or riskJob is required.")
            if payload.get("inspectJob") and payload.get("riskJob"):
                raise _bad("Only one of inspectJob and riskJob may be set.")
            jid = _mk_id(payload.get("jobId")) if payload.get("jobId") else ("r-" if payload.get("riskJob") else "i-") + uuid.uuid4().hex[:16]
            name = "%s/dlpJobs/%s" % (parent, jid)
            if name in st["jobs"]:
                raise _E(409, "ALREADY_EXISTS", "Job already exists: %s" % name)
            if payload.get("riskJob"):
                return _run_risk(st, name, payload, store_gcs)
            if payload.get("inspectTemplateName") and not payload.get("inspectJob", {}).get("inspectTemplateName"):
                payload["inspectJob"]["inspectTemplateName"] = payload["inspectTemplateName"]
            return _run_job(st, name, payload, store_gcs)
        if method == "GET":
            flt = q.get("filter") or ""
            items = [j for n, j in st["jobs"].items() if n.startswith(parent + "/dlpJobs/")]
            m = re.search(r"state\s*=\s*(\w+)", flt)
            if m:
                items = [j for j in items if j["state"] == m.group(1)]
            m = re.search(r"trigger_name\s*=\s*([^\s]+)", flt)
            if m:
                items = [j for j in items if j.get("jobTriggerName") == m.group(1).strip('"')]
            m = re.search(r"type\s*=\s*(\w+)", q.get("type") or "") if q.get("type") else None
            if q.get("type"):
                items = [j for j in items if j["type"] == q["type"]]
            return _page(sorted(items, key=lambda j: j["createTime"]), q, "jobs")
        raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
    name = "%s/dlpJobs/%s" % (parent, rest[0])
    if name not in st["jobs"]:
        raise _E(404, "NOT_FOUND", "Job not found: %s" % name)
    job = st["jobs"][name]
    if len(rest) == 2 and rest[1] == "vyomiFindings" and method == "GET":
        return _page(st["findings"].get(name, []), q, "findings")
    if verb == "hybridInspect" and method == "POST":
        return _hybrid_inspect(st, name, payload)
    if verb == "finish" and method == "POST":
        if "hybridStats" not in (job.get("inspectDetails") or {}).get("result", {}):
            raise _E(400, "FAILED_PRECONDITION", "Only hybrid jobs can be finished.")
        if job["state"] == "ACTIVE":
            job["state"] = "DONE"
            job["endTime"] = _iso()
        return {}
    if verb == "cancel" and method == "POST":
        if job["state"] in ("ACTIVE", "RUNNING", "PENDING"):
            job["state"] = "CANCELED"
            job["endTime"] = _iso()
        return {}
    if method == "GET":
        return job
    if method == "DELETE":
        st["jobs"].pop(name)
        st["findings"].pop(name, None)
        return {}
    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)


def _triggers(st, gcs, parent, method, rest, verb, payload, q):
    if not rest:
        if method == "POST":
            jt = json.loads(json.dumps(payload.get("jobTrigger") or {}))
            if not jt.get("inspectJob"):
                raise _bad("jobTrigger.inspectJob is required.")
            if not jt.get("triggers"):
                raise _bad("jobTrigger.triggers must hold at least one trigger (schedule or manual).")
            hy = _hybrid_cfg(jt["inspectJob"])
            if hy is not None and len((jt["inspectJob"].get("storageConfig") or {})) != 1:
                raise _bad("A hybrid job trigger's storageConfig holds only hybridOptions.")
            tid = payload.get("triggerId") or ("t-" + uuid.uuid4().hex[:16])
            if not _ID_RE.match(tid):
                raise _bad("The id must match [a-zA-Z\\d-_]+ and be at most 100 characters.")
            name = "%s/jobTriggers/%s" % (parent, tid)
            if name in st["triggers"]:
                raise _E(409, "ALREADY_EXISTS", "Trigger already exists: %s" % name)
            now = _iso()
            jt.update(name=name, createTime=now, updateTime=now, status=jt.get("status") or "HEALTHY", errors=[])
            st["triggers"][name] = jt
            return jt
        if method == "GET":
            return _page(sorted((t for n, t in st["triggers"].items() if n.startswith(parent + "/jobTriggers/")), key=lambda t: t["createTime"]), q, "jobTriggers")
        raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
    name = "%s/jobTriggers/%s" % (parent, rest[0])
    if name not in st["triggers"]:
        raise _E(404, "NOT_FOUND", "Trigger not found: %s" % name)
    t = st["triggers"][name]
    if verb == "activate" and method == "POST":
        if t.get("status") == "CANCELLED":
            raise _E(400, "FAILED_PRECONDITION", "Trigger is cancelled.")
        jname = "%s/dlpJobs/%s" % (parent, payload.get("jobId") or ("i-" + uuid.uuid4().hex[:16]))
        return _run_job(st, jname, {"inspectJob": t["inspectJob"]}, gcs, trigger=name)
    if verb == "hybridInspect" and method == "POST":
        if _hybrid_cfg(t["inspectJob"]) is None:
            raise _E(400, "FAILED_PRECONDITION", "Trigger %s is not a hybrid job trigger." % name)
        job = next((j for j in st["jobs"].values() if j.get("jobTriggerName") == name and j["state"] == "ACTIVE"), None)
        if job is None:      # a hybrid trigger starts its job on the first hybridInspect
            job = _run_job(st, "%s/dlpJobs/i-%s" % (parent, uuid.uuid4().hex[:16]), {"inspectJob": t["inspectJob"]}, gcs, trigger=name)
        return _hybrid_inspect(st, job["name"], payload)
    if method == "GET":
        return t
    if method == "PATCH":
        upd = payload.get("jobTrigger") or {}
        mask = [m.strip() for m in (payload.get("updateMask") or "").split(",") if m.strip()]
        for k in (mask or list(upd)):
            if k in upd:
                t[k] = upd[k]
        t["updateTime"] = _iso()
        return t
    if method == "DELETE":
        st["triggers"].pop(name)
        return {}
    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)


# ───────────────────────────── discovery configs + data profiles ─────────────────────────────
_SENS = {"GCP_CREDENTIALS": 3, "AWS_CREDENTIALS": 3, "GCP_API_KEY": 3, "US_SOCIAL_SECURITY_NUMBER": 3, "CREDIT_CARD_NUMBER": 3, "EMAIL_ADDRESS": 2,
         "PHONE_NUMBER": 2, "IP_ADDRESS": 2}
_SENS_NAME = {1: "SENSITIVITY_LOW", 2: "SENSITIVITY_MODERATE", 3: "SENSITIVITY_HIGH"}
_RISK_NAME = {1: "RISK_LOW", 2: "RISK_MODERATE", 3: "RISK_HIGH"}
PROFILE_MIN_SHARE = 0.5


def _score(n):
    return {"score": _SENS_NAME[n]}, {"score": _RISK_NAME[n]}


def _pid(res):
    return hashlib.sha256(res.encode()).hexdigest()[:24]


def _classify_values(values, cfg):
    """-> (best infoType | None, prevalence%, {infoType: count}) over a column's non-null values."""
    counts, n = {}, 0
    for v in values:
        if v is None:
            continue
        n += 1
        seen = {f["infoType"] for f in _scan(str(v), cfg)}
        for t in seen:
            counts[t] = counts.get(t, 0) + 1
    if not n or not counts:
        return None, 0, counts, n
    t, c = max(sorted(counts.items()), key=lambda kv: kv[1])
    return (t if c / n >= PROFILE_MIN_SHARE else None), int(round(100 * c / n)), counts, n


def _rx_ok(rx, text):
    return True if not rx else re.fullmatch(rx, text) is not None


def _bq_targets(gcs, target):
    f = (target or {}).get("filter") or {}
    pats = ((f.get("tables") or {}).get("includeRegexes") or {}).get("patterns")
    out = []
    for key, ds in _bq().state(gcs)["datasets"].items():
        for tid in ds["tables"]:
            if pats is None or any((not x.get("projectId") or x["projectId"] == ds["project"]) and _rx_ok(x.get("datasetIdRegex"), ds["id"])
                                   and _rx_ok(x.get("tableIdRegex"), tid) for x in pats):
                out.append((ds, ds["tables"][tid]))
    return out


def _gcs_buckets(gcs, target):
    f = (target or {}).get("filter") or {}
    ref = f.get("cloudStorageResourceReference")
    pats = ((f.get("collection") or {}).get("includeRegexes") or {}).get("patterns")
    names = []
    try:
        from core import gcp_storage_core as g
    except ImportError:   # pragma: no cover
        import gcp_storage_core as g  # type: ignore
    allb = [b["name"] for b in (json.loads(g.dispatch(gcs, "GET", "/storage/v1/b", {"project": "_"}, {}, b"").body).get("items") or [])] if gcs else []
    for b in allb:
        if ref:
            if ref.get("bucketName") == b:
                names.append(b)
        elif pats is None or any(_rx_ok(((x.get("cloudStorageRegex") or {}).get("bucketNameRegex")), b) for x in pats):
            names.append(b)
    return names


def _profile_table(st, gcs, parent, project, ds, t, cfg_name):
    cfg = {"minLikelihood": "POSSIBLE"}
    now = _iso()
    res = "//bigquery.googleapis.com/projects/%s/datasets/%s/tables/%s" % (ds["project"], ds["id"], t["id"])
    tname = "%s/tableDataProfiles/%s" % (parent, _pid(res))
    top, found = 0, {}
    cols = []
    for f in t["schema"]:
        it, prev, counts, n = _classify_values([r.get(f["name"]) for r in t["rows"]], cfg)
        sens = _SENS.get(it, 1) if it else 1
        top = max(top, sens if it else 0)
        if it:
            found[it] = max(found.get(it, 0), prev)
        nulls = sum(1 for r in t["rows"] if r.get(f["name"]) is None)
        vals = [r.get(f["name"]) for r in t["rows"] if r.get(f["name"]) is not None]
        ss, rs = _score(sens)
        cn = "%s/columnDataProfiles/%s" % (parent, _pid(res + "#" + f["name"]))
        cols.append({"name": cn, "tableDataProfile": tname, "tableFullResource": res, "state": "DONE", "profileStatus": {"status": {}, "timestamp": now},
                     "profileLastGenerated": now, "column": f["name"], "datasetProject": ds["project"], "datasetLocation": ds["location"],
                     "datasetId": ds["id"], "tableId": t["id"], "sensitivityScore": ss, "dataRiskLevel": rs, "columnType": "COLUMN_" + {"INTEGER": "INT64", "FLOAT": "FLOAT64"}.get(f["type"], f["type"]),
                     "policyState": "COLUMN_POLICY_STATE_UNSPECIFIED", "estimatedNullPercentage": "NULL_PERCENTAGE_LEVEL_UNSPECIFIED" if not t["rows"] else
                     ("NULL_PERCENTAGE_VERY_LOW" if nulls * 100 // len(t["rows"]) < 5 else "NULL_PERCENTAGE_LOW" if nulls * 100 // len(t["rows"]) < 20 else
                      "NULL_PERCENTAGE_MEDIUM" if nulls * 100 // len(t["rows"]) < 60 else "NULL_PERCENTAGE_HIGH"),
                     "estimatedUniquenessScore": "UNIQUENESS_SCORE_UNSPECIFIED" if not vals else ("UNIQUENESS_SCORE_HIGH" if len(set(map(str, vals))) * 100 // len(vals) >= 95 else
                                                                                                  "UNIQUENESS_SCORE_MEDIUM" if len(set(map(str, vals))) * 100 // len(vals) >= 50 else "UNIQUENESS_SCORE_LOW"),
                     **({"columnInfoType": {"infoType": {"name": it}, "estimatedPrevalence": prev}} if it else {}),
                     "otherMatches": [{"infoType": {"name": k}, "estimatedPrevalence": int(100 * v / max(n, 1))} for k, v in sorted(counts.items()) if k != it]})
    for c in cols:
        st["cprofiles"][c["name"]] = c
    ss, rs = _score(top or 1)
    st["tprofiles"][tname] = {"name": tname, "projectDataProfile": "%s/projectDataProfiles/%s" % ("/".join(parent.split("/")[:2]), project), "datasetProject": ds["project"],
                              "datasetLocation": ds["location"], "datasetId": ds["id"], "tableId": t["id"], "fullResource": res, "profileStatus": {"status": {}, "timestamp": now},
                              "state": "DONE", "sensitivityScore": ss, "dataRiskLevel": rs,
                              "predictedInfoTypes": [{"infoType": {"name": k}, "estimatedPrevalence": v} for k, v in sorted(found.items())], "otherInfoTypes": [],
                              "configSnapshot": {"discoveryConfig": cfg_name}, "lastModifiedTime": str(t.get("lastModifiedTime")), "createTime": str(t.get("creationTime")),
                              "expirationTime": None, "scannedColumnCount": str(len(t["schema"])), "failedColumnCount": "0",
                              "tableSizeBytes": str(len(json.dumps(t["rows"]))), "rowCount": str(len(t["rows"])), "encryptionStatus": "ENCRYPTION_STATUS_UNSPECIFIED",
                              "resourceVisibility": "RESOURCE_VISIBILITY_RESTRICTED", "profileLastGenerated": now, "resourceLabels": dict(t.get("labels") or {}),
                              "datasetLocationLabels": None}
    for k in ("expirationTime", "datasetLocationLabels"):
        st["tprofiles"][tname].pop(k)


def _profile_bucket(st, gcs, parent, project, bucket, cfg_name):
    objs = _gcs_objects(gcs, {"fileSet": {"url": "gs://%s/*" % bucket}})
    now = _iso()
    res = "//storage.googleapis.com/projects/_/buckets/%s" % bucket
    found, top = {}, 0
    for b, n, data, skip in objs:
        if skip:
            continue
        for f in _scan(data.decode("utf-8", "replace"), {"minLikelihood": "POSSIBLE"}):
            found[f["infoType"]] = found.get(f["infoType"], 0) + 1
    for t in found:
        top = max(top, _SENS.get(t, 1))
    ss, rs = _score(top or 1)
    fname = "%s/fileStoreDataProfiles/%s" % (parent, _pid(res))
    st["fprofiles"][fname] = {"name": fname, "dataSourceType": {"dataSource": "google/storage/bucket"}, "projectDataProfile": "%s/projectDataProfiles/%s" % ("/".join(parent.split("/")[:2]), project),
                              "projectId": project, "fileStoreLocation": "global", "dataStorageLocations": ["global"], "locationType": "REGION", "fileStorePath": "gs://" + bucket,
                              "fullResource": res, "configSnapshot": {"discoveryConfig": cfg_name}, "profileStatus": {"status": {}, "timestamp": now}, "state": "DONE",
                              "profileLastGenerated": now, "resourceVisibility": "RESOURCE_VISIBILITY_RESTRICTED", "sensitivityScore": ss, "dataRiskLevel": rs,
                              "createTime": now, "lastModifiedTime": now, "fileClusterSummaries": [], "resourceAttributes": {}, "resourceLabels": {},
                              "fileStoreInfoTypeSummaries": [{"infoType": {"name": k}} for k in sorted(found)],
                              "fileStoreIsEmpty": not objs, "fileCount": str(len(objs))}


def _run_discovery(st, gcs, cfg):
    parent = cfg["name"].rsplit("/discoveryConfigs/", 1)[0]
    project = parent.split("/")[1]
    n = 0
    for tg in cfg.get("targets") or []:
        if "bigQueryTarget" in tg:
            for ds, t in _bq_targets(gcs, tg["bigQueryTarget"]):
                _profile_table(st, gcs, parent, project, ds, t, cfg["name"])
                n += 1
        elif "cloudStorageTarget" in tg:
            for b in _gcs_buckets(gcs, tg["cloudStorageTarget"]):
                _profile_bucket(st, gcs, parent, project, b, cfg["name"])
                n += 1
    cfg["lastRunTime"] = _iso()
    return n


def _discovery(st, gcs, parent, method, rest, verb, payload, q):
    if not parent.startswith("projects/") or "/locations/" not in parent:
        raise _bad("Discovery configs and profiles need a projects/{p}/locations/{l} parent.")
    if not rest:
        if method == "POST":
            c = json.loads(json.dumps(payload.get("discoveryConfig") or {}))
            if not c.get("targets"):
                raise _bad("discoveryConfig.targets must hold at least one target.")
            for tg in c["targets"]:
                if not any(k in tg for k in ("bigQueryTarget", "cloudStorageTarget")):
                    raise _bad("A discovery target must set bigQueryTarget or cloudStorageTarget (Vyomi supports these two).")
            if c.get("status") not in (None, "RUNNING", "PAUSED"):
                raise _bad("discoveryConfig.status must be RUNNING or PAUSED.")
            cid = payload.get("configId") or ("c-" + uuid.uuid4().hex[:12])
            if not _ID_RE.match(cid):
                raise _bad("The id must match [a-zA-Z\\d-_]+ and be at most 100 characters.")
            name = "%s/discoveryConfigs/%s" % (parent, cid)
            if name in st["discovery"]:
                raise _E(409, "ALREADY_EXISTS", "Discovery config already exists: %s" % name)
            now = _iso()
            c.update(name=name, status=c.get("status") or "RUNNING", createTime=now, updateTime=now, errors=[])
            st["discovery"][name] = c
            if c["status"] == "RUNNING":
                _run_discovery(st, gcs, c)
            return c
        if method == "GET":
            return _page(sorted((c for n, c in st["discovery"].items() if n.startswith(parent + "/discoveryConfigs/")), key=lambda c: c["createTime"]), q, "discoveryConfigs")
        raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
    name = "%s/discoveryConfigs/%s" % (parent, rest[0])
    if name not in st["discovery"]:
        raise _E(404, "NOT_FOUND", "Discovery config not found: %s" % name)
    c = st["discovery"][name]
    if method == "GET":
        return c
    if method == "PATCH":
        upd = payload.get("discoveryConfig") or {}
        mask = [m.strip() for m in (payload.get("updateMask") or "").split(",") if m.strip()]
        for k in (mask or list(upd)):
            if k in upd and k not in ("name", "createTime"):
                c[k] = upd[k]
        if c["status"] not in ("RUNNING", "PAUSED"):
            raise _bad("discoveryConfig.status must be RUNNING or PAUSED.")
        c["updateTime"] = _iso()
        if c["status"] == "RUNNING":
            _run_discovery(st, gcs, c)
        return c
    if method == "DELETE":
        st["discovery"].pop(name)
        return {}
    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)


def _profiles(st, coll, parent, method, rest, q):
    store = st[{"tableDataProfiles": "tprofiles", "columnDataProfiles": "cprofiles", "fileStoreDataProfiles": "fprofiles"}[coll]]
    key = {"tableDataProfiles": "tableDataProfiles", "columnDataProfiles": "columnDataProfiles", "fileStoreDataProfiles": "fileStoreDataProfiles"}[coll]
    if not rest:
        if method != "GET":
            raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
        items = [v for n, v in store.items() if n.startswith(parent + "/%s/" % coll)]
        flt = q.get("filter") or ""
        for fld, k in (("table_id", "tableId"), ("dataset_id", "datasetId"), ("column", "column"), ("state", "state")):
            m = re.search(r"\b%s\s*=\s*\"?([^\s\"]+)\"?" % fld, flt)
            if m:
                items = [v for v in items if v.get(k) == m.group(1)]
        m = re.search(r"sensitivity_level\s*=\s*(\w+)", flt)
        if m:
            items = [v for v in items if (v.get("sensitivityScore") or {}).get("score") == m.group(1)]
        order = q.get("orderBy") or ""
        if order.startswith("sensitivity_level"):
            rank = {"SENSITIVITY_HIGH": 3, "SENSITIVITY_MODERATE": 2, "SENSITIVITY_LOW": 1}
            items.sort(key=lambda v: (-rank.get((v.get("sensitivityScore") or {}).get("score"), 0)), reverse=order.endswith("asc") is False and False)
        return _page(items, q, key)
    name = "%s/%s/%s" % (parent, coll, rest[0])
    if name not in store:
        raise _E(404, "NOT_FOUND", "Profile not found: %s" % name)
    if method == "GET":
        return store[name]
    if method == "DELETE":
        v = store.pop(name)
        if coll == "tableDataProfiles":
            for cn in [n for n, c in st["cprofiles"].items() if c["tableDataProfile"] == name]:
                del st["cprofiles"][cn]
        return {}
    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)


def dispatch(store, method, path, query=None, headers=None, body=b"", gcs=None, kms=None):
    query, method = query or {}, method.upper()
    try:
        p = path.split("?", 1)[0].strip("/")
        verb = ""
        if ":" in p.rsplit("/", 1)[-1]:
            p, verb = p.rsplit(":", 1)
        segs = p.split("/")[1:]                 # drop "v2"
        parent = []
        if segs[:1] == ["projects"]:
            parent += segs[:2]
            segs = segs[2:]
        if segs[:1] == ["locations"]:
            parent += segs[:2]
            segs = segs[2:]
        parent_s = "/".join(parent)
        coll, rest = (segs[0] if segs else ""), segs[1:]
        payload = _body(body) if method in ("POST", "PATCH", "PUT") else {}
        with _LOCK:
            st = _st(store)
            if coll == "infoTypes":
                if method != "GET":
                    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
                return Resp(200, {"infoTypes": [{"name": n, "displayName": d, "supportedBy": ["INSPECT"]}
                                                for n, d in sorted(INFO_TYPES.items())]})
            if not parent_s.startswith("projects/"):
                raise _bad("A project parent is required.")
            if coll == "content":
                if verb not in ("inspect", "deidentify", "reidentify"):
                    raise _E(404, "NOT_FOUND", "Unknown method.")
                if method != "POST":
                    raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
                if verb == "inspect":
                    item = payload.get("item") or {}
                    if not item:
                        raise _bad("item is required.")
                    cfg = _merge_config(_tpl_cfg(st, "inspect", payload.get("inspectTemplateName")), payload.get("inspectConfig") or {})
                    return Resp(200, {"result": {"findings": _findings_for_item(item, cfg)}})
                if verb == "deidentify":
                    if not payload.get("item"):
                        raise _bad("item is required.")
                    return Resp(200, _deidentify(payload, st, kms))
                if not payload.get("item"):
                    raise _bad("item is required.")
                return Resp(200, _reidentify(payload, st, kms))
            if coll == "inspectTemplates":
                return Resp(200, _template_crud(st, "inspect", "inspectTemplate", coll, parent_s, method, rest, verb, payload, query))
            if coll == "deidentifyTemplates":
                return Resp(200, _template_crud(st, "deid", "deidentifyTemplate", coll, parent_s, method, rest, verb, payload, query))
            if coll == "jobTriggers":
                return Resp(200, _triggers(st, gcs, parent_s, method, rest, verb, payload, query))
            if coll == "dlpJobs":
                return Resp(200, _jobs(st, gcs, parent_s, method, rest, verb, payload, query))
            if coll == "discoveryConfigs":
                return Resp(200, _discovery(st, gcs, parent_s, method, rest, verb, payload, query))
            if coll in ("tableDataProfiles", "columnDataProfiles", "fileStoreDataProfiles"):
                return Resp(200, _profiles(st, coll, parent_s, method, rest, query))
            raise _E(404, "NOT_FOUND", "Unknown path: %s" % path)
    except _E as e:
        return _err(e)
    except Exception as e:     # a malformed body must answer as an API error, not a 500 stack
        return _err(_bad("Request failed: %s" % e))
