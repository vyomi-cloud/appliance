# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Microsoft Purview (Microsoft.Purview/accounts) - substrate-independent (stdlib only; Pyodide-loadable).

ARM management plane (`handle_arm`, hooked in core/azure_arm_core.py before the generic engine)
  PUT/PATCH/GET/DELETE  .../providers/Microsoft.Purview/accounts/{name}      (endpoints catalog/scan/guardian, managed resource group fields)
  GET                   .../providers/Microsoft.Purview/accounts             (resource group / subscription lists)
  POST                  /subscriptions/{s}/providers/Microsoft.Purview/checkNameAvailability

Data plane (`dispatch`; `{acct}.[catalog|scan|guardian.]purview.azure.com` host, `x-vyomi-purview` header or `/azure-data/purview/{acct}/` prefix)
  /account/collections[/{c}]                        collection tree (root = the account name), CRUD, getCollectionPath, getChildCollectionNames
  /datasources[/{d}]                                register Azure Storage / ADLS Gen2 / Azure SQL ... as references to simulator resources
  /datasources/{d}/scans[/{s}]                      scans (kind + scanRulesetName/Type + collection)
  /datasources/{d}/scans/{s}/runs[/{id}]            PUT starts a run (runs synchronously over the simulator Blob store), GET lists, /:cancel
  /scanrulesets[/{r}], /systemscanrulesets          custom rulesets (excluded system classifications, included custom rules, file extensions)
  /classificationrules[/{r}]                        custom regex / dictionary classification rules
  /catalog/api/atlas/v2/glossary[...]               default glossary, terms CRUD, term -> asset assignment
  /catalog/api/search/query                         keyword + filter search over scanned assets, with their classifications
  /catalog/api/atlas/v2/entity/guid/{guid}          one scanned asset

Detections are Vyomi rules (regex + validator + context hotwords) labelled grade C: they are NOT Microsoft's classification engine and
will not match its results exactly. Honest limits: only Azure Storage / ADLS Gen2 data sources are scannable (other kinds register but
their runs fail with a message), the Blob store is one namespace so every container is scanned unless the scan lists
properties.vyomiContainers, files are classified as text (no per-column percentage thresholds, minimumPercentageMatch is recorded not
applied, Parquet/Avro/Office files are skipped), runs finish synchronously (no Queued/Running), no lineage, insights, data policy, access
policies, private endpoints or managed-vnet integration runtimes. System classification names follow the MICROSOFT.* convention but are
not verified against a real account.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from urllib.parse import unquote

ACCT_T = "Microsoft.Purview/accounts"
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,61}[A-Za-z0-9]$")
SCANNABLE = ("AzureStorage", "AdlsGen2")
TEXT_EXT = (".csv", ".tsv", ".txt", ".json", ".jsonl", ".xml", ".log", ".md", ".yaml", ".yml", ".sql", ".ini", ".conf", ".env", ".html", ".psv")
MAX_BYTES = 5 * 1024 * 1024


def _now():
    return _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def _err(status, code, message):
    return {"status": status, "headers": {}, "body": {"error": {"code": code, "message": message}}}


def _ok(body, status=200):
    return {"status": status, "headers": {}, "body": body}


# ───────────────────────────── detectors (Vyomi rules, grade C) ─────────────────────────────
def _luhn(d):
    s, alt = 0, False
    for ch in reversed(d):
        v = int(ch)
        if alt:
            v *= 2
            if v > 9:
                v -= 9
        s += v
        alt = not alt
    return s % 10 == 0


def _ctx(text, start, words, before=60):
    w = text[max(0, start - before):start + 20].lower()
    return any(k in w for k in words)


def _card(t, m):
    d = re.sub(r"[ -]", "", m.group(0))
    return 13 <= len(d) <= 19 and _luhn(d) and len(set(d)) > 1


def _ssn(t, m):
    a, g, s = m.group(1), m.group(2), m.group(3)
    return not (a in ("000", "666") or a[0] == "9" or g == "00" or s == "0000")


def _ip(t, m):
    return all(int(x) <= 255 for x in m.group(0).split("."))


def _iban(t, m):
    s = m.group(0).replace(" ", "").upper()
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$", s):
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def _secret(t, m):    # Entra client secrets look like Q~... or xxx8Q~...; require the marker plus a hint of context or length
    return True


def _acct_key(t, m):
    return _ctx(t, m.start(), ("accountkey", "account_key", "storage", "key"), 80)


def _phone(t, m):
    digits = re.sub(r"\D", "", m.group(0))
    return len(digits) in (10, 11) and not re.match(r"^\d{4}-\d{2}-\d{2}$", m.group(0)) and (
        bool(re.search(r"[()+\-. ]", m.group(0))) or _ctx(t, m.start(), ("phone", "tel", "mobile", "cell")))


# classification name -> (display, regex, validator)
SYSTEM_RULES = {
    "MICROSOFT.PERSONAL.EMAIL": ("Email Address", re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9][A-Za-z0-9._%+\-]*@[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}\b"), None),
    "MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER": ("Credit Card Number", re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])"), _card),
    "MICROSOFT.GOVERNMENT.US.SOCIAL_SECURITY_NUMBER": ("U.S. Social Security Number (SSN)", re.compile(r"(?<![\d-])(\d{3})-(\d{2})-(\d{4})(?![\d-])"), _ssn),
    "MICROSOFT.SECURITY.AZURE_CLIENT_SECRET": ("Azure Client Secret", re.compile(r"(?<![A-Za-z0-9_~.\-])[A-Za-z0-9_\-]{3}\dQ~[A-Za-z0-9_.~\-]{31,34}(?![A-Za-z0-9_~.\-])"), _secret),
    "MICROSOFT.SECURITY.AZURE_STORAGE_ACCOUNT_KEY": ("Azure Storage Account Key", re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{86}==(?![A-Za-z0-9+/=])"), _acct_key),
    "MICROSOFT.PERSONAL.IPADDRESS": ("IP Address", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), _ip),
    "MICROSOFT.FINANCIAL.INTERNATIONAL_BANKING_ACCOUNT_NUMBER": ("International Banking Account Number (IBAN)", re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?(?![A-Za-z0-9])"), _iban),
    "MICROSOFT.PERSONAL.US.PHONE_NUMBER": ("U.S. Phone Number", re.compile(r"(?<![\w.\-])(?:\+?1[ .\-]?)?(?:\(\d{3}\)[ .\-]?|\d{3}[ .\-]?)\d{3}[ .\-]?\d{4}(?![\w\-])"), _phone),
    "MICROSOFT.SECURITY.PRIVATE_KEY": ("Private Key (PEM)", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), None),
}
_OWNING = {"MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER", "MICROSOFT.GOVERNMENT.US.SOCIAL_SECURITY_NUMBER", "MICROSOFT.FINANCIAL.INTERNATIONAL_BANKING_ACCOUNT_NUMBER",
           "MICROSOFT.PERSONAL.IPADDRESS", "MICROSOFT.SECURITY.AZURE_STORAGE_ACCOUNT_KEY"}


def scan_text(text, system=None, custom=()):
    """-> {classification name: count}. `system` = set of enabled system names (None = all); `custom` = [(name, matcher)]."""
    found = {}
    owned = []
    for name, (_d, rx, fn) in SYSTEM_RULES.items():
        if system is not None and name not in system:
            continue
        for m in rx.finditer(text):
            if fn is not None and not fn(text, m):
                continue
            if name == "MICROSOFT.PERSONAL.US.PHONE_NUMBER" and any(m.start() < e and s < m.end() for s, e in owned):
                continue
            if name in _OWNING:
                owned.append((m.start(), m.end()))
            found[name] = found.get(name, 0) + 1
    for name, fn in custom:
        n = fn(text)
        if n:
            found[name] = found.get(name, 0) + n
    return found


def _custom_matcher(rule):
    """A classificationrule -> fn(text) -> count. Regex patterns and Vyomi dictionary word lists."""
    props = rule.get("properties") or {}
    pats = []
    for dp in props.get("dataPatterns") or []:
        if str(dp.get("kind") or "Regex").lower() == "dictionary":
            words = [w for w in (dp.get("words") or []) if w]
            if words:
                pats.append(re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(w) for w in words), re.I))
        else:
            pats.append(re.compile(dp.get("pattern") or ""))
    return lambda text: sum(len(p.findall(text)) for p in pats)


def _validate_rule(body):
    p = body.get("properties") or {}
    if str(body.get("kind") or "Custom") != "Custom":
        return "Only kind 'Custom' classification rules can be created."
    if not p.get("classificationName"):
        return "properties.classificationName is required."
    if p.get("classificationAction") not in (None, "Keep", "Delete"):
        return "properties.classificationAction must be Keep or Delete."
    pats = p.get("dataPatterns") or []
    if not pats:
        return "properties.dataPatterns needs at least one Regex or Dictionary pattern."
    for dp in pats:
        k = str(dp.get("kind") or "Regex").lower()
        if k == "dictionary":
            if not dp.get("words"):
                return "A Dictionary pattern needs a non-empty 'words' list."
        elif k == "regex":
            try:
                re.compile(dp.get("pattern") or "")
            except re.error as e:
                return "Invalid regular expression: %s" % e
            if not dp.get("pattern"):
                return "A Regex pattern needs 'pattern'."
        else:
            return "dataPatterns[].kind must be Regex or Dictionary."
    return None


# ───────────────────────────── ARM management plane ─────────────────────────────
_ARM_RE = re.compile(r"^/subscriptions/([^/]+)(?:/resourcegroups/([^/]+))?/providers/microsoft\.purview/"
                     r"(accounts|checknameavailability)(?:/([^/]+))?(?:/([^/]+))?$", re.I)


def handles_arm(path):
    return bool(_ARM_RE.match(str(path).split("?", 1)[0].rstrip("/")))


def _key(sub, rg, name):
    return "/subscriptions/%s/resourcegroups/%s/providers/microsoft.purview/accounts/%s" % (sub, rg, name)


def _accounts(state):
    return [r for r in state.values() if isinstance(r, dict) and str(r.get("_type") or "").lower() == ACCT_T.lower()]


def _find(state, name):
    return next((r for r in _accounts(state) if r["name"].lower() == name.lower()), None)


def _view(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


def _rg_exists(state, sub, rg):
    return ("/subscriptions/%s/resourcegroups/%s" % (sub, rg)).lower() in state or not any(
        isinstance(k, str) and k.count("/") == 4 and k.startswith("/subscriptions/") for k in state)


def _endpoints(name, base):
    if base:
        root = base.rstrip("/") + "/azure-data/purview/%s" % name
        return {"catalog": root, "scan": root, "guardian": root}
    return {"catalog": "https://%s.purview.azure.com" % name, "scan": "https://%s.scan.purview.azure.com" % name,
            "guardian": "https://%s.guardian.purview.azure.com" % name}


def _new_dp(name):
    return {"collections": {}, "datasources": {}, "scans": {}, "runs": {}, "rulesets": {}, "rules": {}, "assets": {},
            "glossary": {"guid": str(uuid.uuid4()), "qualifiedName": "Glossary", "name": "Glossary", "shortDescription": "", "longDescription": "",
                         "language": "English", "usage": "", "terms": []},
            "terms": {}, "root": name}


def handle_arm(state, method, path, query=None, body=None, base=""):
    """-> ARM response dict, or None when `path` is not a Purview path."""
    p = str(path).split("?", 1)[0].rstrip("/")
    m = _ARM_RE.match(p)
    if not m:
        return None
    method = (method or "GET").upper()
    body = body if isinstance(body, dict) else {}
    sub, rg, coll, name, sub2 = m.group(1), m.group(2), m.group(3).lower(), m.group(4), m.group(5)
    if coll == "checknameavailability":
        if method != "POST":
            return _err(405, "MethodNotAllowed", "Use POST.")
        n = str(body.get("name") or "")
        if not NAME_RE.match(n):
            return _ok({"nameAvailable": False, "reason": "Invalid", "message": "The name is invalid."})
        taken = _find(state, n) is not None
        return _ok({"nameAvailable": not taken, "reason": "AlreadyExists" if taken else None,
                    "message": "The name '%s' is already in use." % n if taken else None})
    if name is None:
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET to list accounts.")
        items = [r for r in _accounts(state) if r["_sub"].lower() == sub.lower() and (rg is None or r["_rg"].lower() == rg.lower())]
        return _ok({"value": [_view(r) for r in sorted(items, key=lambda x: x["name"].lower())]})
    if rg is None:
        return _err(400, "InvalidResourceId", "A resource group is required.")
    if sub2 is not None:
        return _err(404, "NotFound", "Unsupported Purview account sub-resource '%s'." % sub2)
    rec = _find(state, name)
    if rec is not None and (rec["_sub"].lower() != sub.lower() or rec["_rg"].lower() != rg.lower()):
        if method == "PUT":
            return _err(409, "AccountNameAlreadyExists", "The Purview account name '%s' is already used." % name)
        rec = None
    if method == "GET":
        if rec is None:
            return _err(404, "ResourceNotFound", "The Resource 'Microsoft.Purview/accounts/%s' under resource group '%s' was not found." % (name, rg))
        return _ok(_view(rec))
    if method in ("PUT", "PATCH"):
        if rec is None:
            if method == "PATCH":
                return _err(404, "ResourceNotFound", "The Resource 'Microsoft.Purview/accounts/%s' was not found." % name)
            if not _rg_exists(state, sub, rg):
                return _err(404, "ResourceGroupNotFound", "Resource group '%s' could not be found." % rg)
            if not NAME_RE.match(name) or len(name) < 3 or len(name) > 63:
                return _err(400, "InvalidName", "The account name must be 3-63 characters: letters, digits and hyphens, starting with a letter.")
            if not body.get("location"):
                return _err(400, "BadRequest", "The 'location' property is required.")
            props = body.get("properties") or {}
            mrg = props.get("managedResourceGroupName") or "managed-rg-%s" % name
            rid = "/subscriptions/%s/resourceGroups/%s/providers/Microsoft.Purview/accounts/%s" % (sub, rg, name)
            rec = {"id": rid, "name": name, "type": ACCT_T, "location": body["location"], "tags": dict(body.get("tags") or {}),
                   "sku": {"name": "Standard", "capacity": int((body.get("sku") or {}).get("capacity") or 1)},
                   "identity": body.get("identity") or {"type": "SystemAssigned", "principalId": str(uuid.uuid4()), "tenantId": "00000000-0000-0000-0000-000000000000"},
                   "properties": {
                       "friendlyName": props.get("friendlyName") or name,
                       "endpoints": _endpoints(name, base),
                       "managedResourceGroupName": mrg,
                       "managedResources": {
                           "resourceGroup": "/subscriptions/%s/resourceGroups/%s" % (sub, mrg),
                           "storageAccount": "/subscriptions/%s/resourceGroups/%s/providers/Microsoft.Storage/storageAccounts/scan%s" % (sub, mrg, uuid.uuid4().hex[:8]),
                           "eventHubNamespace": "/subscriptions/%s/resourceGroups/%s/providers/Microsoft.EventHub/namespaces/atlas-%s" % (sub, mrg, uuid.uuid4().hex[:8])},
                       "publicNetworkAccess": props.get("publicNetworkAccess") or "Enabled",
                       "managedResourcesPublicNetworkAccess": props.get("managedResourcesPublicNetworkAccess") or "Enabled",
                       "cloudConnectors": props.get("cloudConnectors") or {},
                       "provisioningState": "Succeeded", "createdAt": _now(), "createdBy": "user@vyomi.local", "createdByObjectId": "11111111-1111-1111-1111-111111111111"},
                   "systemData": {"createdAt": _now(), "lastModifiedAt": _now()},
                   "_type": ACCT_T, "_sub": sub, "_rg": rg, "_dp": _new_dp(name)}
            state[_key(sub, rg, name)] = rec
            return _ok(_view(rec), 201)
        props = body.get("properties") or {}
        if "managedResourceGroupName" in props and props["managedResourceGroupName"] != rec["properties"]["managedResourceGroupName"]:
            return _err(400, "BadRequest", "managedResourceGroupName can not be changed after creation.")
        for k in ("friendlyName", "publicNetworkAccess", "managedResourcesPublicNetworkAccess", "cloudConnectors"):
            if k in props:
                rec["properties"][k] = props[k]
        if isinstance(body.get("tags"), dict):
            rec["tags"] = dict(body["tags"]) if method == "PUT" else {**rec["tags"], **body["tags"]}
        rec["systemData"]["lastModifiedAt"] = _now()
        return _ok(_view(rec))
    if method == "DELETE":
        if rec is not None:
            state.pop(_key(rec["_sub"], rec["_rg"], name), None)
        return _ok({}, 200 if rec is not None else 204)
    return _err(405, "MethodNotAllowed", "Unsupported method %s." % method)


# ───────────────────────────── data plane ─────────────────────────────
def purview_of(path="", headers=None):
    """Purview account name a data-plane request addresses ('' = not a Purview request)."""
    segs = [x for x in str(path or "").split("?", 1)[0].split("/") if x]
    if len(segs) >= 3 and segs[0] == "azure-data" and segs[1] == "purview" and segs[2] != "_":
        return unquote(segs[2]).lower()
    lh = {str(k).lower(): v for k, v in (headers or {}).items()}
    v = str(lh.get("x-vyomi-purview") or "").strip()
    if v:
        return v.lower()
    host = str(lh.get("x-forwarded-host") or lh.get("host") or "").split(":")[0].lower()
    mm = re.match(r"^([a-z0-9-]+)\.(?:(?:catalog|scan|guardian)\.)?purview\.azure\.(?:com|cn|us)$", host)
    return mm.group(1) if mm else ""


def _strip(path):
    p = str(path).split("?", 1)[0]
    mm = re.match(r"^/azure-data/purview/[^/]+", p)
    return (p[mm.end():] if mm else p) or "/"


def _resp(r):
    b = r.get("body")
    return {"status": r["status"], "headers": dict(r.get("headers") or {}, **{"content-type": "application/json"}),
            "body": b"" if b is None or r["status"] == 204 else json.dumps(b).encode()}


def _derr(status, code, msg):
    return _resp(_err(status, code, msg))


def _page(items, q, key="value"):
    return {key: items, "count": len(items)}


def _collection_view(dp, c):
    parent = c.get("parentCollection") or {}
    out = {"name": c["name"], "friendlyName": c.get("friendlyName") or c["name"], "description": c.get("description") or "",
           "collectionProvisioningState": "Succeeded", "systemData": c.get("systemData")}
    if parent.get("referenceName"):
        out["parentCollection"] = {"type": "CollectionReference", "referenceName": parent["referenceName"]}
    return out


def _root_collection(dp):
    return {"name": dp["root"], "friendlyName": dp["root"], "description": "", "systemData": {"createdAt": _now()}}


def _all_collections(dp):
    return {dp["root"]: _root_collection(dp), **dp["collections"]}


def _coll_ref(dp, props):
    ref = ((props or {}).get("collection") or {}).get("referenceName")
    if ref and ref not in _all_collections(dp):
        return None, "The collection '%s' does not exist." % ref
    return ref or dp["root"], None


def _collections(dp, method, parts, payload):
    allc = _all_collections(dp)
    if not parts:
        if method != "GET":
            return _derr(405, "MethodNotAllowed", "Use GET to list collections.")
        return _resp(_ok(_page([_collection_view(dp, c) for c in allc.values()], None)))
    name = parts[0]
    if len(parts) > 1:
        if name not in allc:
            return _derr(404, "NotFound", "Collection '%s' was not found." % name)
        chain, cur = [], name
        while cur:
            chain.append(cur)
            cur = (allc[cur].get("parentCollection") or {}).get("referenceName")
        if parts[1] == "getCollectionPath":
            chain = chain[::-1][:-1][::-1]
            return _resp(_ok({"parentNameChain": chain, "parentFriendlyNameChain": [allc[c].get("friendlyName") or c for c in chain]}))
        if parts[1] == "getChildCollectionNames":
            kids = [c for c, v in allc.items() if (v.get("parentCollection") or {}).get("referenceName") == name]
            return _resp(_ok(_page([{"name": c, "friendlyName": allc[c].get("friendlyName") or c} for c in kids], None)))
        return _derr(404, "NotFound", "Unsupported collection operation '%s'." % parts[1])
    if method == "GET":
        if name not in allc:
            return _derr(404, "NotFound", "Collection '%s' was not found." % name)
        return _resp(_ok(_collection_view(dp, allc[name])))
    if method in ("PUT", "PATCH"):
        if name == dp["root"]:
            return _derr(400, "BadRequest", "The root collection can not be modified.")
        if not re.match(r"^[A-Za-z0-9_\-]{1,36}$", name):
            return _derr(400, "BadRequest", "The collection name must be 1-36 letters, digits, hyphens or underscores.")
        parent = (payload.get("parentCollection") or {}).get("referenceName")
        cur = dp["collections"].get(name)
        if cur is None and parent is None:
            parent = dp["root"]          # real Purview: omitted parent = root
        if parent is None:
            parent = (cur.get("parentCollection") or {}).get("referenceName")
        if parent not in allc:
            return _derr(400, "BadRequest", "The parent collection '%s' does not exist." % parent)
        up = parent
        while up:                        # a collection can not move under itself
            if up == name:
                return _derr(400, "BadRequest", "A collection can not be its own ancestor.")
            up = (allc.get(up, {}).get("parentCollection") or {}).get("referenceName")
        fn = payload.get("friendlyName") or (cur or {}).get("friendlyName") or name
        for oc, ov in allc.items():      # sibling friendly names are unique
            if oc != name and (ov.get("parentCollection") or {}).get("referenceName") == parent and (ov.get("friendlyName") or oc).lower() == fn.lower():
                return _derr(409, "Conflict", "A sibling collection already has the friendly name '%s'." % fn)
        rec = {"name": name, "friendlyName": fn, "description": payload.get("description", (cur or {}).get("description", "")),
               "parentCollection": {"type": "CollectionReference", "referenceName": parent}, "systemData": (cur or {}).get("systemData") or {"createdAt": _now()}}
        dp["collections"][name] = rec
        return _resp(_ok(_collection_view(dp, rec), 200))
    if method == "DELETE":
        if name == dp["root"]:
            return _derr(400, "BadRequest", "The root collection can not be deleted.")
        if name not in dp["collections"]:
            return _resp(_ok(None, 204))
        if any((v.get("parentCollection") or {}).get("referenceName") == name for v in dp["collections"].values()):
            return _derr(409, "Conflict", "The collection '%s' has child collections; delete them first." % name)
        if any(((d.get("properties") or {}).get("collection") or {}).get("referenceName") == name for d in dp["datasources"].values()):
            return _derr(409, "Conflict", "The collection '%s' still has registered data sources." % name)
        del dp["collections"][name]
        return _resp(_ok(None, 204))
    return _derr(405, "MethodNotAllowed", "Unsupported method %s." % method)


def _sys_ruleset():
    return {"name": "AzureStorage", "kind": "AzureStorage", "properties": {"description": "System default scan ruleset for Azure Storage (Vyomi: all system classification rules).",
            "scanningRule": {"fileExtensions": [e.lstrip(".").upper() for e in TEXT_EXT], "customFileExtensions": []}, "excludedSystemClassifications": [],
            "includedCustomClassificationRuleNames": [], "createdAt": _now()}, "scanRulesetType": "System", "version": 1}


def _crud(store, method, name, payload, kind_label, build, validate=None, view=lambda x: x):
    """Generic named-resource CRUD over a dict. -> response dict."""
    if name is None:
        if method != "GET":
            return _derr(405, "MethodNotAllowed", "Use GET to list %s." % kind_label)
        return _resp(_ok({"value": [view(v) for v in store.values()], "count": len(store)}))
    if method == "GET":
        if name not in store:
            return _derr(404, "NotFound", "The %s '%s' was not found." % (kind_label, name))
        return _resp(_ok(view(store[name])))
    if method in ("PUT", "PATCH"):
        if validate:
            bad = validate(payload, store.get(name))
            if bad:
                return _derr(400, "BadRequest", bad)
        new = name not in store
        store[name] = build(name, payload, store.get(name))
        return _resp(_ok(view(store[name]), 201 if new else 200))
    if method == "DELETE":
        if name not in store:
            return _resp(_ok(None, 204))
        return None
    return _derr(405, "MethodNotAllowed", "Unsupported method %s." % method)


def _datasources(dp, method, name, payload):
    def validate(p, cur):
        if not p.get("kind"):
            return "kind is required (for example AzureStorage, AdlsGen2, AzureSqlDatabase)."
        _, e = _coll_ref(dp, p.get("properties"))
        return e

    def build(n, p, cur):
        props = dict(p.get("properties") or {})
        ref, _ = _coll_ref(dp, props)
        props["collection"] = {"type": "CollectionReference", "referenceName": ref}
        props["createdAt"] = (cur or {}).get("properties", {}).get("createdAt") or _now()
        props["lastModifiedAt"] = _now()
        return {"id": "datasources/%s" % n, "name": n, "kind": p["kind"], "properties": props}
    r = _crud(dp["datasources"], method, name, payload, "data source", build, validate)
    if r is None:   # DELETE: also remove its scans, runs and assets
        for sk in [k for k in dp["scans"] if k.split("/", 1)[0] == name]:
            dp["scans"].pop(sk)
        for rk in [k for k in dp["runs"] if k.split("/", 1)[0] == name]:
            dp["runs"].pop(rk)
        for g in [g for g, a in dp["assets"].items() if a["_ds"] == name]:
            dp["assets"].pop(g)
        dp["datasources"].pop(name)
        return _resp(_ok(None, 204))
    return r


def _scans(dp, method, ds, name, payload):
    if ds not in dp["datasources"]:
        return _derr(404, "NotFound", "The data source '%s' was not found." % ds)
    mine = {k.split("/", 1)[1]: v for k, v in dp["scans"].items() if k.split("/", 1)[0] == ds}

    def validate(p, cur):
        if not p.get("kind"):
            return "kind is required (for example AzureStorageMsi, AzureStorageCredential)."
        pr = p.get("properties") or {}
        rs, rt = pr.get("scanRulesetName"), pr.get("scanRulesetType") or "System"
        if rt not in ("System", "Custom"):
            return "scanRulesetType must be System or Custom."
        if rs and rt == "Custom" and rs not in dp["rulesets"]:
            return "The custom scan ruleset '%s' does not exist." % rs
        if rs and rt == "System" and rs not in ("AzureStorage", "AdlsGen2"):
            return "The system scan ruleset '%s' does not exist (use AzureStorage or AdlsGen2)." % rs
        _, e = _coll_ref(dp, pr)
        return e

    def build(n, p, cur):
        props = dict(p.get("properties") or {})
        ref, _ = _coll_ref(dp, props)
        if not (props.get("collection") or {}).get("referenceName"):    # a scan lands in its data source's collection unless it names one
            ref = dp["datasources"][ds]["properties"]["collection"]["referenceName"]
        props["collection"] = {"type": "CollectionReference", "referenceName": ref}
        props.setdefault("scanRulesetType", "System")
        props.setdefault("scanRulesetName", dp["datasources"][ds]["kind"] if dp["datasources"][ds]["kind"] in SCANNABLE else "AzureStorage")
        props["createdAt"] = (cur or {}).get("properties", {}).get("createdAt") or _now()
        return {"id": "datasources/%s/scans/%s" % (ds, n), "name": n, "kind": p["kind"], "scanResults": [], "properties": props}
    r = _crud(mine, method, name, payload, "scan", build, validate)
    if r is None:
        dp["scans"].pop("%s/%s" % (ds, name), None)
        for rk in [k for k in dp["runs"] if k.startswith("%s/%s/" % (ds, name))]:
            dp["runs"].pop(rk)
        return _resp(_ok(None, 204))
    if method in ("PUT", "PATCH") and r["status"] < 300:
        dp["scans"]["%s/%s" % (ds, name)] = mine[name]
    return r


def _effective_rules(dp, scan):
    pr = scan.get("properties") or {}
    excluded, custom, exts = set(), [], list(TEXT_EXT)
    if pr.get("scanRulesetType") == "Custom" and pr.get("scanRulesetName") in dp["rulesets"]:
        rp = dp["rulesets"][pr["scanRulesetName"]].get("properties") or {}
        excluded = set(rp.get("excludedSystemClassifications") or [])
        for rn in rp.get("includedCustomClassificationRuleNames") or []:
            rule = dp["rules"].get(rn)
            if rule and (rule.get("properties") or {}).get("ruleStatus", "Enabled") != "Disabled":
                custom.append((rule["properties"]["classificationName"], _custom_matcher(rule), rule["properties"].get("classificationAction", "Keep")))
        sr = rp.get("scanningRule") or {}
        e = [("." + x.lstrip(".").lower()) for x in (sr.get("fileExtensions") or []) + (sr.get("customFileExtensions") or [])]
        if e:
            exts = e
    system = {n for n in SYSTEM_RULES if n not in excluded and n.split(".", 1)[1] not in excluded}
    # a custom rule with action Delete removes that classification name from the system results
    deleted = {n for n, _f, a in custom if a == "Delete"}
    return system, [(n, f) for n, f, a in custom if a != "Delete"], tuple(exts), deleted


def _run_scan(dp, ds, scan, run_id, blob_store):
    d = dp["datasources"][ds]
    run = {"scanResultId": run_id, "startTime": _now(), "queuedTime": _now(), "pipelineStartTime": _now(), "status": "Running",
           "scanLevelType": "Full", "runType": "Manual", "dataSourceType": d["kind"], "assets": {"classified": 0, "discovered": 0}, "diagnostics": {"notifications": []}}
    if d["kind"] not in SCANNABLE:
        run.update(status="Failed", endTime=_now(), error={"code": "UnsupportedDataSource", "message":
                   "Vyomi scans Azure Storage and ADLS Gen2 data sources only; '%s' is registered but not scannable." % d["kind"]})
        return run
    if blob_store is None:
        run.update(status="Failed", endTime=_now(), error={"code": "NoStorage", "message": "The simulator Blob store is not available."})
        return run
    system, custom, exts, deleted = _effective_rules(dp, scan)
    pr = scan.get("properties") or {}
    want = pr.get("vyomiContainers") or (pr.get("scanScope") or {}).get("containers")
    acct = ((d.get("properties") or {}).get("resourceId") or "").rstrip("/").split("/")[-1] or ((d.get("properties") or {}).get("endpoint") or "").split("//")[-1].split(".")[0] or "storage"
    coll = pr["collection"]["referenceName"]
    for g in [g for g, a in dp["assets"].items() if a["_ds"] == ds and a["_scan"] == scan["name"]]:
        dp["assets"].pop(g)                                  # a re-run replaces what the previous run recorded
    discovered = classified = skipped = 0
    for cname in sorted(blob_store.containers):
        if want and cname not in want:
            continue
        for bname, entry in sorted(blob_store.container_blobs(cname).items()):
            if bname.endswith("/") or entry is None:
                continue
            discovered += 1
            data = entry.get("data") if isinstance(entry, dict) else None
            if data is None:
                try:
                    data = blob_store.fetch_bytes(cname, bname)
                except Exception:
                    data = None
            if isinstance(data, str):
                data = data.encode("utf-8")
            text, found = None, {}
            if bname.lower().endswith(exts) and data is not None and len(data) <= MAX_BYTES:
                text = bytes(data).decode("utf-8", "ignore")
                found = {k: v for k, v in scan_text(text, system, custom).items() if k not in deleted}
            else:
                skipped += 1
            if found:
                classified += 1
            guid = str(uuid.uuid5(uuid.NAMESPACE_URL, "%s/%s/%s/%s/%s" % (dp["root"], ds, acct, cname, bname)))
            dp["assets"][guid] = {
                "guid": guid, "_ds": ds, "_scan": scan["name"], "typeName": "azure_datalake_gen2_path" if d["kind"] == "AdlsGen2" else "azure_blob_path",
                "name": bname.rsplit("/", 1)[-1], "qualifiedName": "https://%s.%s.core.windows.net/%s/%s" % (acct, "dfs" if d["kind"] == "AdlsGen2" else "blob", cname, bname),
                "collectionId": coll, "size": len(data or b""), "scannedAt": _now(), "scanned": text is not None,
                "classifications": [{"typeName": k, "attributes": {"count": v}, "entityStatus": "ACTIVE"} for k, v in sorted(found.items())],
                "terms": []}
    run["assets"] = {"classified": classified, "discovered": discovered, "skipped": skipped}
    run.update(status="Succeeded", endTime=_now(), scanRulesetVersion=1, scanRulesetType=pr.get("scanRulesetType"))
    return run


def _runs(dp, method, ds, scan, rest, qs, payload, blob_store):
    if ds not in dp["datasources"] or ("%s/%s" % (ds, scan)) not in dp["scans"]:
        return _derr(404, "NotFound", "The scan '%s' on data source '%s' was not found." % (scan, ds))
    prefix = "%s/%s/" % (ds, scan)
    if not rest:
        if method != "GET":
            return _derr(405, "MethodNotAllowed", "Use GET to list scan runs.")
        runs = sorted([v for k, v in dp["runs"].items() if k.startswith(prefix)], key=lambda r: r["startTime"], reverse=True)
        return _resp(_ok({"value": runs, "count": len(runs)}))
    rid = rest[0]
    if len(rest) > 1 and rest[1].lstrip(":") == "cancel":
        r = dp["runs"].get(prefix + rid)
        if r is None:
            return _derr(404, "NotFound", "Scan run '%s' was not found." % rid)
        if r["status"] in ("Running", "Queued", "Accepted"):
            r["status"] = "Canceled"
        return _resp(_ok({"scanResultId": rid, "status": r["status"]}, 202))
    if method in ("PUT", "POST"):
        if prefix + rid in dp["runs"]:
            return _derr(409, "Conflict", "A scan run '%s' already exists." % rid)
        if not re.match(r"^[A-Za-z0-9_\-]{1,64}$", rid):
            return _derr(400, "BadRequest", "The run id must be 1-64 letters, digits, hyphens or underscores.")
        run = _run_scan(dp, ds, dp["scans"][ds + "/" + scan], rid, blob_store)
        dp["runs"][prefix + rid] = run
        return _resp(_ok({"scanResultId": rid, "startTime": run["startTime"], "status": "Accepted"}, 202))
    if method == "GET":
        r = dp["runs"].get(prefix + rid)
        return _resp(_ok(r)) if r else _derr(404, "NotFound", "Scan run '%s' was not found." % rid)
    return _derr(405, "MethodNotAllowed", "Unsupported method %s." % method)


# glossary
def _term_view(t):
    return {k: v for k, v in t.items() if not k.startswith("_")}


def _glossary(dp, method, parts, payload):
    g = dp["glossary"]
    gv = lambda: {**{k: v for k, v in g.items() if k != "terms"}, "terms": [{"termGuid": t, "displayText": dp["terms"][t]["name"]} for t in g["terms"] if t in dp["terms"]]}
    if not parts:
        return _resp(_ok([gv()]))
    if parts[0] in ("term", "terms"):
        if len(parts) == 1:
            if method != "POST":
                return _derr(405, "MethodNotAllowed", "Use POST to create a term.")
            name = str(payload.get("name") or "").strip()
            if not name:
                return _derr(400, "BadRequest", "A term needs a 'name'.")
            anchor = (payload.get("anchor") or {}).get("glossaryGuid")
            if anchor and anchor != g["guid"]:
                return _derr(404, "NotFound", "Glossary '%s' was not found." % anchor)
            if any(t["name"].lower() == name.lower() for t in dp["terms"].values()):
                return _derr(409, "Conflict", "A term named '%s' already exists in the glossary." % name)
            guid = str(uuid.uuid4())
            t = {"guid": guid, "qualifiedName": "%s@Glossary" % name, "name": name, "status": payload.get("status") or "Draft",
                 "shortDescription": payload.get("shortDescription") or "", "longDescription": payload.get("longDescription") or "",
                 "abbreviation": payload.get("abbreviation") or "", "anchor": {"glossaryGuid": g["guid"], "relationGuid": str(uuid.uuid4())},
                 "contacts": payload.get("contacts") or {}, "createTime": _now(), "updateTime": _now(), "createdBy": "user@vyomi.local", "_assigned": []}
            dp["terms"][guid] = t
            g["terms"].append(guid)
            return _resp(_ok(_term_view(t)))
        guid = parts[1]
        t = dp["terms"].get(guid)
        if len(parts) == 2:
            if method == "GET":
                return _resp(_ok(_term_view(t))) if t else _derr(404, "NotFound", "Term '%s' was not found." % guid)
            if method in ("PUT", "PATCH"):
                if not t:
                    return _derr(404, "NotFound", "Term '%s' was not found." % guid)
                for k in ("name", "status", "shortDescription", "longDescription", "abbreviation", "contacts"):
                    if k in payload:
                        t[k] = payload[k]
                t["qualifiedName"] = "%s@Glossary" % t["name"]
                t["updateTime"] = _now()
                return _resp(_ok(_term_view(t)))
            if method == "DELETE":
                if not t:
                    return _derr(404, "NotFound", "Term '%s' was not found." % guid)
                dp["terms"].pop(guid)
                g["terms"] = [x for x in g["terms"] if x != guid]
                for a in dp["assets"].values():
                    a["terms"] = [x for x in a["terms"] if x != guid]
                return _resp(_ok(None, 204))
        if parts[2:] == ["assignedEntities"]:
            if not t:
                return _derr(404, "NotFound", "Term '%s' was not found." % guid)
            if method == "GET":
                return _resp(_ok([{"guid": a, "typeName": dp["assets"][a]["typeName"], "displayText": dp["assets"][a]["name"], "relationshipGuid": str(uuid.uuid4())}
                                  for a in t["_assigned"] if a in dp["assets"]]))
            if method == "POST":
                for e in payload if isinstance(payload, list) else []:
                    a = dp["assets"].get((e or {}).get("guid"))
                    if a is None:
                        return _derr(404, "NotFound", "Asset '%s' was not found." % (e or {}).get("guid"))
                    if guid not in a["terms"]:
                        a["terms"].append(guid)
                        t["_assigned"].append(a["guid"])
                return _resp(_ok(None, 204))
            if method == "DELETE":
                for e in payload if isinstance(payload, list) else []:
                    a = dp["assets"].get((e or {}).get("guid"))
                    if a and guid in a["terms"]:
                        a["terms"].remove(guid)
                        t["_assigned"].remove(a["guid"])
                return _resp(_ok(None, 204))
        return _derr(404, "NotFound", "Unsupported term operation.")
    if parts[0] == g["guid"] and parts[1:] == ["terms"]:
        return _resp(_ok([_term_view(dp["terms"][t]) for t in g["terms"] if t in dp["terms"]]))
    if parts[0] == g["guid"] and len(parts) == 1:
        return _resp(_ok(gv()))
    return _derr(404, "NotFound", "Glossary '%s' was not found." % parts[0])


# search
def _asset_hit(dp, a):
    names = [dp["terms"][t]["name"] for t in a["terms"] if t in dp["terms"]]
    return {"@search.score": 1.0, "id": a["guid"], "name": a["name"], "qualifiedName": a["qualifiedName"], "entityType": a["typeName"],
            "assetType": ["Azure Data Lake Storage Gen2" if "gen2" in a["typeName"] else "Azure Blob Storage"], "collectionId": a["collectionId"],
            "classification": [c["typeName"] for c in a["classifications"]], "label": [], "term": [{"name": n, "glossaryName": "Glossary", "guid": t} for n, t in zip(names, a["terms"])],
            "contact": [], "description": None, "updateTime": a["scannedAt"], "createTime": a["scannedAt"], "owner": None}


def _match_filter(f, hit):
    if not isinstance(f, dict) or not f:
        return True
    if "and" in f:
        return all(_match_filter(x, hit) for x in f["and"])
    if "or" in f:
        return any(_match_filter(x, hit) for x in f["or"])
    if "not" in f:
        return not _match_filter(f["not"], hit)
    for k, want in f.items():
        have = hit.get(k)
        if k in ("term", "label", "contact"):
            have = [x.get("name") if isinstance(x, dict) else x for x in (have or [])]
        have = have if isinstance(have, list) else [have]
        if want not in have and str(want) not in [str(x) for x in have]:
            return False
    return True


def _search(dp, payload):
    kw = str(payload.get("keywords") or "").strip()
    limit = int(payload.get("limit") or 50)
    off = int(payload.get("offset") or 0)
    hits = [_asset_hit(dp, a) for a in dp["assets"].values()]
    if kw and kw != "*":
        toks = [t.lower() for t in re.split(r"\s+", kw) if t]
        def blob(h):
            return " ".join([h["name"], h["qualifiedName"], h["entityType"], " ".join(h["classification"]), " ".join(t["name"] for t in h["term"])]).lower()
        hits = [h for h in hits if all(t.strip("*") in blob(h) for t in toks)]
    hits = [h for h in hits if _match_filter(payload.get("filter") or {}, h)]
    hits.sort(key=lambda h: h["qualifiedName"])
    return {"@search.count": len(hits), "value": hits[off:off + limit]}


def _entity(dp, guid):
    a = dp["assets"].get(guid)
    if a is None:
        return None
    return {"referredEntities": {}, "entity": {"guid": guid, "typeName": a["typeName"], "status": "ACTIVE", "createTime": a["scannedAt"],
            "attributes": {"name": a["name"], "qualifiedName": a["qualifiedName"], "size": a["size"]},
            "classifications": a["classifications"], "meanings": [{"termGuid": t, "displayText": dp["terms"][t]["name"]} for t in a["terms"] if t in dp["terms"]],
            "collectionId": a["collectionId"]}}


def _rulesets(dp, method, name, payload):
    def validate(p, cur):
        if not p.get("kind"):
            return "kind is required (for example AzureStorage)."
        pr = p.get("properties") or {}
        for rn in pr.get("includedCustomClassificationRuleNames") or []:
            if rn not in dp["rules"]:
                return "The custom classification rule '%s' does not exist." % rn
        return None

    def build(n, p, cur):
        pr = dict(p.get("properties") or {})
        pr["createdAt"] = (cur or {}).get("properties", {}).get("createdAt") or _now()
        pr["lastModifiedAt"] = _now()
        return {"id": "scanrulesets/%s" % n, "name": n, "kind": p["kind"], "scanRulesetType": "Custom", "version": ((cur or {}).get("version") or 0) + 1, "properties": pr}
    r = _crud(dp["rulesets"], method, name, payload, "scan ruleset", build, validate)
    if r is None:
        if any((s.get("properties") or {}).get("scanRulesetName") == name and (s.get("properties") or {}).get("scanRulesetType") == "Custom" for s in dp["scans"].values()):
            return _derr(409, "Conflict", "The scan ruleset '%s' is used by a scan." % name)
        dp["rulesets"].pop(name)
        return _resp(_ok(None, 204))
    return r


def _rules(dp, method, name, payload):
    def build(n, p, cur):
        pr = dict(p.get("properties") or {})
        pr.setdefault("classificationAction", "Keep")
        pr.setdefault("ruleStatus", "Enabled")
        pr["createdAt"] = (cur or {}).get("properties", {}).get("createdAt") or _now()
        return {"id": "classificationrules/%s" % n, "name": n, "kind": "Custom", "version": ((cur or {}).get("version") or 0) + 1, "properties": pr}
    r = _crud(dp["rules"], method, name, payload, "classification rule", build, lambda p, cur: _validate_rule(p))
    if r is None:
        if any(name in ((rs.get("properties") or {}).get("includedCustomClassificationRuleNames") or []) for rs in dp["rulesets"].values()):
            return _derr(409, "Conflict", "The classification rule '%s' is used by a scan ruleset." % name)
        dp["rules"].pop(name)
        return _resp(_ok(None, 204))
    return r


def dispatch(arm_state, blob_store, method, path, query=None, headers=None, body=b""):
    """Data plane. -> {"status", "headers", "body": bytes}."""
    method = (method or "GET").upper()
    lh = {str(k).lower(): v for k, v in (headers or {}).items()}
    name = purview_of(path, headers)
    rec = _find(arm_state, name) if name else None
    if rec is None:
        return _derr(404, "AccountNotFound", "A Purview account with name '%s' was not found in this subscription." % name)
    if ("x-ms-client-request-id" in lh or "azsdk" in lh.get("user-agent", "").lower()) and "authorization" not in lh:
        return {"status": 401, "headers": {"www-authenticate": 'Bearer authorization="https://login.microsoftonline.com/common", resource="https://purview.azure.net"'}, "body": b""}
    dp = rec.setdefault("_dp", _new_dp(rec["name"]))
    p = _strip(path).rstrip("/") or "/"
    parts = [unquote(s) for s in p.split("/") if s]
    try:
        payload = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body) if body else {}
    except Exception:
        return _derr(400, "BadRequest", "The request body is not valid JSON.")
    q = query or {}
    if not parts:
        return _derr(404, "NotFound", "Not found.")
    head = parts[0].lower()
    try:
        if head == "account" and len(parts) >= 2 and parts[1] == "collections":
            return _collections(dp, method, parts[2:], payload if isinstance(payload, dict) else {})
        if head == "datasources":
            pl = payload if isinstance(payload, dict) else {}
            if len(parts) <= 2:
                return _datasources(dp, method, parts[1] if len(parts) > 1 else None, pl)
            if parts[2] == "scans":
                if len(parts) <= 4:
                    return _scans(dp, method, parts[1], parts[3] if len(parts) > 3 else None, pl)
                if parts[4] == "runs":
                    return _runs(dp, method, parts[1], parts[3], parts[5:], q, pl, blob_store)
        if head == "scanrulesets":
            return _rulesets(dp, method, parts[1] if len(parts) > 1 else None, payload if isinstance(payload, dict) else {})
        if head == "systemscanrulesets":
            sys_rs = [_sys_ruleset(), {**_sys_ruleset(), "name": "AdlsGen2", "kind": "AdlsGen2"}]
            if len(parts) == 1:
                return _resp(_ok({"value": sys_rs, "count": len(sys_rs)}))
            hit = next((r for r in sys_rs if r["name"].lower() == parts[1].lower()), None)
            return _resp(_ok(hit)) if hit else _derr(404, "NotFound", "System scan ruleset '%s' was not found." % parts[1])
        if head == "classificationrules":
            return _rules(dp, method, parts[1] if len(parts) > 1 else None, payload if isinstance(payload, dict) else {})
        if head == "catalog" and len(parts) >= 3 and parts[1] == "api":
            if parts[2] == "search" and len(parts) == 4 and parts[3] == "query":
                if method != "POST":
                    return _derr(405, "MethodNotAllowed", "Use POST to search.")
                return _resp(_ok(_search(dp, payload if isinstance(payload, dict) else {})))
            if parts[2] == "atlas" and len(parts) >= 5 and parts[3] == "v2":
                if parts[4] == "glossary":
                    return _glossary(dp, method, parts[5:], payload)
                if parts[4:6] == ["entity", "guid"] and len(parts) == 7 and method == "GET":
                    e = _entity(dp, parts[6])
                    return _resp(_ok(e)) if e else _derr(404, "NotFound", "Entity '%s' was not found." % parts[6])
    except Exception as e:                               # a malformed client body must answer 400, not crash the relay
        return _derr(400, "BadRequest", "Invalid request: %s" % e)
    return _derr(404, "NotFound", "Unsupported Purview operation %s %s." % (method, p))
