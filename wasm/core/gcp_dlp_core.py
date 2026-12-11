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
  GET    .../dlpJobs/{id}/vyomiFindings     (Vyomi extension: the findings a job's saveFindings action would write to BigQuery)

State lives in `store.ext["dlp"]` (the Monitoring store: persists with the space). The detection engine is a real
local engine: regex + validators (Luhn, IBAN mod-97, SSN area/group/serial rules, IPv4 octets) + hotword context
that moves a finding's likelihood. Inspection of Cloud Storage reads the simulator's GCS objects through the GCS core.

Honest limits (nothing here claims Google's ML detectors): no name / address / date-of-birth / medical detectors
(they need Google's models), no hotwordRule/exclusionRule rule sets, no BigQuery/Datastore/hybrid storage sources,
no scheduled firing of job triggers (a trigger runs when `:activate` is called), jobs finish synchronously (DONE on create),
no KMS-wrapped crypto keys, no date-shift or bucketing transformations. FPE is a Feistel construction over the chosen
alphabet (reversible, format-preserving) and is NOT NIST FF1 / Google ciphertext compatible.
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
                     r"(content:(inspect|deidentify|reidentify)|inspectTemplates|deidentifyTemplates|jobTriggers|dlpJobs|infoTypes)([/:?]|$)")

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
            raise _bad("Invalid built-in info type name \"%s\"." % n)
    use_builtin = set(wanted) if wanted else (set(INFO_TYPES) if not cfg.get("customInfoTypes") else set())
    if not wanted and cfg.get("customInfoTypes"):
        use_builtin = set(INFO_TYPES) if cfg.get("includeBuiltin", False) else set()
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


def _key_bytes(ck, ctx):
    ck = ck or {}
    if "unwrapped" in ck:
        try:
            k = base64.b64decode((ck["unwrapped"] or {}).get("key") or "")
        except Exception:
            raise _bad("cryptoKey.unwrapped.key is not valid base64.")
        if len(k) not in (16, 24, 32):
            raise _bad("cryptoKey.unwrapped.key must be 16, 24 or 32 bytes.")
        return k
    if "transient" in ck:
        nm = (ck["transient"] or {}).get("name") or "transient"
        return ctx.setdefault("transient", {}).setdefault(nm, uuid.uuid4().bytes)
    if "kmsWrapped" in ck:
        raise _bad("cryptoKey.kmsWrapped is not supported by Vyomi; use `unwrapped` or `transient`.")
    raise _bad("A cryptoKey (unwrapped or transient) is required.")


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
    for k in ("dateShiftConfig", "fixedSizeBucketingConfig", "bucketingConfig", "timePartConfig", "cryptoDeterministicConfig"):
        if k in prim:
            raise _bad("%s is not supported by Vyomi's Sensitive Data Protection." % k)
    raise _bad("primitiveTransformation must set one transformation.")


_TYPES = {"replaceConfig": "REPLACE_VALUE", "replaceWithInfoTypeConfig": "REPLACE_WITH_INFO_TYPE", "redactConfig": "REDACT",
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


def _deidentify(p, templates):
    item = p.get("item") or {}
    cfg = _merge_config(_tpl_cfg(templates, "inspect", p.get("inspectTemplateName")), p.get("inspectConfig") or {})
    deid = p.get("deidentifyConfig") or _tpl_cfg(templates, "deid", p.get("deidentifyTemplateName"), "deidentifyConfig")
    if not deid:
        raise _bad("deidentifyConfig or deidentifyTemplateName is required.")
    ctx, summary, total = {}, {}, 0
    if "table" in item:
        t = json.loads(json.dumps(item["table"]))
        heads = [(h or {}).get("name", "") for h in t.get("headers") or []]
        rts = ((deid.get("recordTransformations") or {}).get("fieldTransformations")) or []
        for row in t.get("rows") or []:
            for ci, cell in enumerate(row.get("values") or []):
                nm = heads[ci] if ci < len(heads) else ""
                fts = [x for x in rts if any(fl.get("name") == nm for fl in x.get("fields") or [])]
                val = (cell or {}).get("stringValue", "")
                if fts and "primitiveTransformation" in fts[0]:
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


def _reidentify(p, templates):
    item = p.get("item") or {}
    cfg = p.get("reidentifyConfig") or _tpl_cfg(templates, "deid", p.get("reidentifyTemplateName"), "deidentifyConfig")
    trs = ((cfg.get("infoTypeTransformations") or {}).get("transformations")) or []
    ctx, count = {}, 0
    text = item.get("value", "")
    for tr in trs:
        c = (tr.get("primitiveTransformation") or {}).get("cryptoReplaceFfxFpeConfig")
        if not c:
            raise _bad("reidentify supports only cryptoReplaceFfxFpeConfig.")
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
    for k in ("inspect", "deid", "triggers", "jobs", "findings"):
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


def _run_job(st, name, job_cfg, gcs, trigger=None):
    ij = job_cfg.get("inspectJob") or {}
    cfg = _merge_config(_tpl_cfg(st, "inspect", ij.get("inspectTemplateName")), ij.get("inspectConfig") or {})
    mn = _min_lk(cfg)
    storage = ij.get("storageConfig") or {}
    if "cloudStorageOptions" not in storage:
        raise _bad("Vyomi inspects Cloud Storage (storageConfig.cloudStorageOptions) only; BigQuery, Datastore and hybrid sources are not supported.")
    objs = _gcs_objects(gcs, storage["cloudStorageOptions"])
    stats, findings, processed = {}, [], 0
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
    now = _iso()
    job = {"name": name, "type": "INSPECT_JOB", "state": "DONE", "inspectDetails": {
        "requestedOptions": {"jobConfig": job_cfg.get("inspectJob") or {}},
        "result": {"processedBytes": str(processed), "totalEstimatedBytes": str(sum(len(o[2]) for o in objs)),
                   "infoTypeStats": [{"infoType": {"name": k}, "count": str(v)} for k, v in sorted(stats.items())]}},
        "createTime": now, "startTime": now, "endTime": now}
    if trigger:
        job["jobTriggerName"] = trigger
    st["jobs"][name] = job
    st["findings"][name] = findings
    return job


def _jobs(st, store_gcs, parent, method, rest, verb, payload, q):
    if not rest:
        if method == "POST":
            if not payload.get("inspectJob") and not payload.get("riskJob"):
                raise _bad("inspectJob is required.")
            if payload.get("riskJob"):
                raise _bad("riskJob (risk analysis) is not supported by Vyomi.")
            jid = _mk_id(payload.get("jobId")) if payload.get("jobId") else "i-" + uuid.uuid4().hex[:16]
            name = "%s/dlpJobs/%s" % (parent, jid)
            if name in st["jobs"]:
                raise _E(409, "ALREADY_EXISTS", "Job already exists: %s" % name)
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
            return _page(sorted(items, key=lambda j: j["createTime"]), q, "jobs")
        raise _E(405, "UNIMPLEMENTED", "Method %s not allowed." % method)
    name = "%s/dlpJobs/%s" % (parent, rest[0])
    if name not in st["jobs"]:
        raise _E(404, "NOT_FOUND", "Job not found: %s" % name)
    if len(rest) == 2 and rest[1] == "vyomiFindings" and method == "GET":
        return _page(st["findings"].get(name, []), q, "findings")
    if verb in ("cancel", "finish") and method == "POST":
        return {}
    if method == "GET":
        return st["jobs"][name]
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


def dispatch(store, method, path, query=None, headers=None, body=b"", gcs=None):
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
                    return Resp(200, _deidentify(payload, st))
                if not payload.get("item"):
                    raise _bad("item is required.")
                return Resp(200, _reidentify(payload, st))
            if coll == "inspectTemplates":
                return Resp(200, _template_crud(st, "inspect", "inspectTemplate", coll, parent_s, method, rest, verb, payload, query))
            if coll == "deidentifyTemplates":
                return Resp(200, _template_crud(st, "deid", "deidentifyTemplate", coll, parent_s, method, rest, verb, payload, query))
            if coll == "jobTriggers":
                return Resp(200, _triggers(st, gcs, parent_s, method, rest, verb, payload, query))
            if coll == "dlpJobs":
                return Resp(200, _jobs(st, gcs, parent_s, method, rest, verb, payload, query))
            raise _E(404, "NOT_FOUND", "Unknown path: %s" % path)
    except _E as e:
        return _err(e)
    except Exception as e:     # a malformed body must answer as an API error, not a 500 stack
        return _err(_bad("Request failed: %s" % e))
