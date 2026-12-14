"""GCP Sensitive Data Protection: deterministic built-in infoTypes (validated samples + checksum-failing negatives), the unchanged default set,
explicit refusal of ML-only infoTypes, and cryptoDeterministicConfig (AES-SIV) de-identify / re-identify.
Run: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 tests/conformance/test_gcp_dlp_infotypes_siv.py"""
import base64
import json
import sys

from core.aws_wire_router import AwsWireRouter

AwsWireRouter.STRICT_GCP_PROJECT = False
r = AwsWireRouter()
PASS = FAIL = 0


def check(ok, name, detail=""):
    global PASS, FAIL
    PASS, FAIL = PASS + (1 if ok else 0), FAIL + (0 if ok else 1)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{' - ' + str(detail)[:400] if detail and not ok else ''}")


def call(method, path, body=None):
    out = r.handle(method, path, {}, {"host": "dlp.googleapis.com"}, json.dumps(body).encode() if body is not None else b"")
    return out["status"], json.loads(out["body"] or b"{}")


P = "/v2/projects/vyomi-p"


def inspect(text, *types, minl="POSSIBLE"):
    st, d = call("POST", P + "/content:inspect", {"item": {"value": text}, "inspectConfig": {"infoTypes": [{"name": t} for t in types], "minLikelihood": minl, "includeQuote": True}})
    return st, [f["infoType"]["name"] + "=" + f["quote"] for f in (d.get("result") or {}).get("findings", [])] if st == 200 else d


# infoType -> (positive text, negative text that must NOT be reported)
CASES = {
    "US_BANK_ROUTING_MICR": ("routing number 021000021", "routing number 021000022"),
    "US_DEA_NUMBER": ("DEA AB1234563", "DEA AB1234564"),
    "US_VEHICLE_IDENTIFICATION_NUMBER": ("VIN 1HGCM82633A004352", "VIN 1HGCM82634A004352"),
    "US_NATIONAL_PROVIDER_IDENTIFIER": ("NPI 1234567893", "NPI 1234567894"),
    "UK_NATIONAL_HEALTH_SERVICE_NUMBER": ("NHS number 943 476 5919", "NHS number 943 476 5918"),
    "CANADA_SOCIAL_INSURANCE_NUMBER": ("SIN 046 454 286", "SIN 046 454 287"),
    "INDIA_AADHAAR_INDIVIDUAL": ("aadhaar 4991 1866 5246", "aadhaar 4991 1866 5247"),
    "FRANCE_NIR": ("NIR 2 55 08 14 168 025 38", "NIR 2 55 08 14 168 025 39"),
    "NETHERLANDS_BSN_NUMBER": ("BSN 111222333", "BSN 111222334"),
    "SWEDEN_NATIONAL_ID_NUMBER": ("personnummer 811218-9876", "personnummer 811218-9877"),
    "SPAIN_NIF_NUMBER": ("NIF 12345678Z", "NIF 12345678A"),
    "IMEI_HARDWARE_ID": ("IMEI 490154203237518", "IMEI 490154203237519"),
    "ICCID_NUMBER": ("SIM 89014103211118510720", "SIM 89014103211118510721"),
    "UK_NATIONAL_INSURANCE_NUMBER": ("NI AB 12 34 56 C", "NI BG 12 34 56 C"),
    "INDIA_GST_INDIVIDUAL": ("GSTIN 27AAPFU0939F1ZV", "GSTIN 27AAPFU0939F1ZW"),
    "US_EMPLOYER_IDENTIFICATION_NUMBER": ("EIN 12-3456789", "EIN 07-3456789"),
    "US_INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER": ("ITIN 912-70-1234", "ITIN 912-69-1234"),
    "INDIA_PAN_INDIVIDUAL": ("PAN ABCPE1234F", "PAN ABCDE1234F"),
    "SWIFT_CODE": ("SWIFT code DEUTDEFF500", "random DEUTDEFF500"),
    "US_PASSPORT": ("passport 123456789", "number 123456789"),
    "DATE": ("on 2026-12-14 and 12/25/2025 and March 3, 2024", "version 2026-13-45"),
    "TIME": ("at 23:59:07", "ratio 25:61"),
    "DOMAIN_NAME": ("see example.com now", "file.nonexistenttld"),
    "JSON_WEB_TOKEN": ("t eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk", "t abc.def.ghi"),
    "BASIC_AUTH_HEADER": ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "Authorization: Bearer abc"),
    "STORAGE_SIGNED_URL": ("https://storage.googleapis.com/b/o?X-Goog-Signature=0123456789abcdef0123", "https://storage.googleapis.com/b/o?alt=media"),
    "SSL_CERTIFICATE": ("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----", "-----BEGIN PUBLIC KEY-----\nMIIB\n-----END PUBLIC KEY-----"),
    "CREDIT_CARD_TRACK_NUMBER": ("%B4111111111111111^DOE/JOHN^29121010000000000000?", "4111111111111111"),
    "MAC_ADDRESS_LOCAL": ("mac 02:42:ac:11:00:02", "mac 00:42:ac:11:00:02"),
}
for it, (pos, neg) in CASES.items():
    st, got = inspect(pos, it)
    check(st == 200 and any(g.startswith(it + "=") for g in got), f"{it}: detected", got)
    st, got = inspect(neg, it)
    check(st == 200 and not any(g.startswith(it + "=") for g in got), f"{it}: checksum / format negative not detected", got)

# IPv6 joins IP_ADDRESS in the default set; IPv4 unchanged
st, got = inspect("hosts 2001:db8::1 and 10.0.0.1 at 12:30:45", "IP_ADDRESS")
check(st == 200 and "IP_ADDRESS=2001:db8::1" in got and "IP_ADDRESS=10.0.0.1" in got and not any("12:30" in g for g in got), "IP_ADDRESS covers IPv6 and IPv4, not a clock time", got)

# default set (no infoTypes) is unchanged: new types are only detected when named
st, d = call("POST", P + "/content:inspect", {"item": {"value": "date 2026-12-14 routing 021000021 domain example.com a@b.io"}})
names = {f["infoType"]["name"] for f in d["result"].get("findings", [])}
check(st == 200 and names == {"EMAIL_ADDRESS"} or names <= {"EMAIL_ADDRESS", "US_SOCIAL_SECURITY_NUMBER"} and "DATE" not in names and "DOMAIN_NAME" not in names, "default set does not pick up the by-name infoTypes", names)
st, d = call("GET", "/v2/infoTypes")
listed = {i["name"] for i in d["infoTypes"]}
check(st == 200 and set(CASES) <= listed and "PERSON_NAME" not in listed, "infoTypes.list advertises exactly what is detectable")

# ML-only / country rule set infoTypes: explicit, honest refusal; unknown names keep the real invalid-name error
for ml in ("PERSON_NAME", "STREET_ADDRESS", "DATE_OF_BIRTH", "MEDICAL_TERM", "GERMANY_TAXPAYER_IDENTIFICATION_NUMBER"):
    st, d = inspect("John Smith lives here", ml)
    check(st == 400 and "does not detect" in json.dumps(d), f"{ml}: refused explicitly as unsupported", d)
st, d = inspect("x", "NOT_A_REAL_TYPE")
check(st == 400 and "Invalid built-in info type name" in json.dumps(d), "a truly unknown infoType keeps the real invalid-name error", d)

# ── AES-SIV (cryptoDeterministicConfig)
KEY = base64.b64encode(bytes(range(32))).decode()


def deid(value, cfg, items=None):
    return call("POST", P + "/content:deidentify", {"item": {"value": value}, "inspectConfig": {"infoTypes": [{"name": "EMAIL_ADDRESS"}]},
                                                      "deidentifyConfig": {"infoTypeTransformations": {"transformations": [{"infoTypes": [{"name": "EMAIL_ADDRESS"}], "primitiveTransformation": {"cryptoDeterministicConfig": cfg}}]}}})


cfg = {"cryptoKey": {"unwrapped": {"key": KEY}}, "surrogateInfoType": {"name": "EMAIL_TOKEN"}, "context": {"name": "tenant-1"}}
st, a = deid("mail alice@example.com and alice@example.com", cfg)
out = a["item"]["value"] if st == 200 else ""
import re
toks = re.findall(r"EMAIL_TOKEN\((\d+)\):([A-Za-z0-9+/=]+)", out)
check(st == 200 and len(toks) == 2 and toks[0] == toks[1] and all(len(t[1]) == int(t[0]) for t in toks), "AES-SIV: deterministic surrogate EMAIL_TOKEN(len):base64, same input same token", a)
st2, b = deid("mail alice@example.com", dict(cfg, context={"name": "tenant-2"}))
check(st2 == 200 and b["item"]["value"] != out.split(" and ")[0], "AES-SIV: a different context gives a different ciphertext")
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
raw = base64.b64decode(toks[0][1])
check(AESSIV(bytes(range(32))).decrypt(raw, [b"tenant-1"]) == b"alice@example.com", "AES-SIV: ciphertext is real RFC 5297 AES-SIV (independent decrypt)")


def reid(text, c):
    return call("POST", P + "/content:reidentify", {"item": {"value": text}, "reidentifyConfig": {"infoTypeTransformations": {"transformations": [{"primitiveTransformation": {"cryptoDeterministicConfig": c}}]}},
                                                      "inspectConfig": {"customInfoTypes": [{"infoType": {"name": "EMAIL_TOKEN"}, "surrogateType": {}}]}})


st, rr = reid(out, cfg)
check(st == 200 and rr["item"]["value"] == "mail alice@example.com and alice@example.com", "AES-SIV: re-identify restores the original text", rr)
st, rr = reid(out, dict(cfg, context={"name": "tenant-2"}))
check(st == 400, "AES-SIV: re-identify with the wrong context is refused", rr)
st, rr = reid(out, dict(cfg, cryptoKey={"unwrapped": {"key": base64.b64encode(bytes(range(1, 33))).decode()}}))
check(st == 400, "AES-SIV: re-identify with the wrong key is refused", rr)
st, rr = reid(out, {k: v for k, v in cfg.items() if k != "surrogateInfoType"})
check(st == 400 and "surrogateInfoType" in json.dumps(rr), "AES-SIV: re-identify without a surrogateInfoType is refused (real requirement)", rr)
st, rr = deid("a@b.io", {"cryptoKey": {"unwrapped": {"key": base64.b64encode(b"k" * 16).decode()}}})
check(st == 400 and "32, 48, 64" in json.dumps(rr), "AES-SIV: a 16-byte key is refused (AES-SIV keys are 32/48/64 bytes)", rr)
st, rr = deid("a@b.io", {"cryptoKey": {"transient": {"name": "t"}}})
check(st == 200 and re.fullmatch(r"[A-Za-z0-9+/=]+", rr["item"]["value"]) is not None, "AES-SIV: a transient key works without surrogate (plain base64)", rr)
# record (table) transformation
st, t = call("POST", P + "/content:deidentify", {"item": {"table": {"headers": [{"name": "email"}], "rows": [{"values": [{"stringValue": "a@b.io"}]}, {"values": [{"stringValue": "a@b.io"}]}]}},
                                                  "deidentifyConfig": {"recordTransformations": {"fieldTransformations": [{"fields": [{"name": "email"}], "primitiveTransformation": {"cryptoDeterministicConfig": {"cryptoKey": {"unwrapped": {"key": KEY}}}}}]}}})
rows = t["item"]["table"]["rows"] if st == 200 else []
check(st == 200 and rows[0]["values"][0]["stringValue"] == rows[1]["values"][0]["stringValue"] != "a@b.io", "AES-SIV: table column is deterministically encrypted", t)

print(f"\nPASS={PASS} FAIL={FAIL}")
sys.exit(1 if FAIL else 0)
