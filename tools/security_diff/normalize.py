"""Normalize volatile values so Vyomi and real-cloud results compare on meaning, not on ids/timestamps."""
from __future__ import annotations

import re

_ARN_ACCT = re.compile(r"(arn:[a-z\-]*:[a-z0-9\-]*:[a-z0-9\-]*:)(\d{12})(:)")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_HEX32 = re.compile(r"\b[0-9a-f]{32}\b")
_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?\b")
_SECRET_SUFFIX = re.compile(r"(:secret:[^\s\"']+?)-[A-Za-z0-9]{6}\b")
_ACCT12 = re.compile(r"\b\d{12}\b")
_REGION = re.compile(r"\b(us|eu|ap|sa|ca|me|af)-(north|south|east|west|central|northeast|southeast|northwest|southwest)-\d\b")
_TIME_KEY = re.compile(r"(Date|Time|At|Timestamp|Epoch)$")
_VOLATILE_KEYS = {"RequestId", "requestId", "NextToken", "Marker", "SubscribedAt", "ETag"}


def norm_str(s: str, regions: bool = True) -> str:
    s = _ARN_ACCT.sub(r"\1<ACCT>\3", s)
    s = _SECRET_SUFFIX.sub(r"\1-<SFX>", s)
    s = _UUID.sub("<UUID>", s)
    s = _HEX32.sub("<ID32>", s)
    s = _ISO.sub("<TS>", s)
    s = _ACCT12.sub("<ACCT>", s)
    if regions:
        s = _REGION.sub("<REGION>", s)
    return s


def normalize(obj, bindings: dict = None, key: str = ""):
    """bindings: {captured-value: name} so ids captured during the run become stable placeholders."""
    bindings = bindings or {}
    if isinstance(obj, dict):
        return {k: normalize(v, bindings, k) for k, v in obj.items() if k not in ("ResponseMetadata",)}
    if isinstance(obj, list):
        return [normalize(v, bindings, key) for v in obj]
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, (int, float)):
        return "<TS>" if _TIME_KEY.search(key) else obj
    s = str(obj)
    if key in _VOLATILE_KEYS:
        return "<VOLATILE>"
    for val in sorted(bindings, key=len, reverse=True):
        if val and val in s:
            s = s.replace(val, "<%s>" % bindings[val])
    if _TIME_KEY.search(key) and re.fullmatch(r"[\d.]+", s):
        return "<TS>"
    return norm_str(s)


def shape(obj):
    """Structure only: key sets and value types (lists collapse to the first element's shape)."""
    if isinstance(obj, dict):
        return {k: shape(v) for k, v in obj.items() if k != "ResponseMetadata"}
    if isinstance(obj, list):
        return [shape(obj[0])] if obj else []
    if isinstance(obj, bool):
        return "bool"
    if isinstance(obj, (int, float)):
        return "number"
    return "string" if obj is not None else "null"
