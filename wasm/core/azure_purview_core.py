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
  /catalog/api/atlas/v2/entity[/bulk|/guid/{g}|/uniqueAttribute/type/{t}]   entities (scanned assets + user entities, Process), create/update/delete
  /catalog/api/atlas/v2/relationship[/guid/{g}]     Atlas relationships (dataset_process_inputs, process_dataset_outputs)
  /catalog/api/atlas/v2/lineage/{guid}[,/uniqueAttribute/type/{t}]   lineage graph (direction INPUT|OUTPUT|BOTH, depth)
  /insights/{summary|assets|classifications|scans|glossary|sources}   Vyomi-defined rollups of real scan state (no public Microsoft REST exists)
  /policystore/metadataPolicies[/{id}], /policystore/collections/{c}/metadataPolicy   collection metadata (role) policies, stored not enforced
ARM sub-resources of an account: privateEndpointConnections (via core/azure_netsvc_core) and privateLinkResources.

Detections are Vyomi rules (regex + validator + context hotwords) labelled grade C: they are NOT Microsoft's classification engine and
will not match its results exactly. Honest limits: Azure Storage / ADLS Gen2 sources scan blob text; AzureSqlDatabase / AzurePostgreSql
sources scan the tables of a simulator SQL store (schema, columns, up to `vyomiSampleRows` sampled rows per table) and classify a COLUMN when
the matching share of its non-null values reaches the threshold (system rules and custom rules: minimumPercentageMatch, default 60; custom
columnPatterns match the column name). Other kinds register but their runs fail. The Blob store is one namespace so every container is
scanned unless the scan lists properties.vyomiContainers; blob files are classified as text (Parquet/Avro/Office skipped). Runs finish
synchronously (no Queued/Running). Lineage is the stored Atlas relationship graph (nothing is harvested from Data Factory or Synapse),
insights are computed from the scan state, collection metadata policies are stored and never enforced, no managed-vnet
integration runtimes.

Access policies (Vyomi model, grade C: Microsoft publishes no public REST for data policies): ``/policystore/dataPolicies[/{id}]`` holds data-owner policies
(kind ``data-owner``, roles ``Read``/``Modify``, Storage / ADLS Gen2 sources) and DevOps policies (kind ``devops``, SQL sources only, roles
``SQL Performance Monitor`` / ``SQL Security Auditor``). Effect is always Permit (Purview policies only GRANT, on top of Azure RBAC; there is no Deny).
ENFORCEMENT: Blob data plane only, via ``blob_access_denied`` (core/azure_blob_core.py calls it). It applies when the request carries an Entra
bearer token AND the storage account is registered as a Purview source with ``properties.dataUseGovernance = Enabled`` (Data use management). The
request is then allowed when a Permit policy covers the principal (oid / UPN / a ``groups`` claim) + the action (GET/HEAD = Read, other = Modify) + the
resource path, or when Azure RBAC data actions already grant it; otherwise 403 ``AuthorizationPermissionMismatch``. SharedKey / SAS / anonymous requests
bypass it, exactly as in real Azure. DOCUMENTED LIMIT: Azure SQL / PostgreSQL DevOps and data-owner policies are STORED and validated but NOT enforced,
because the simulator SQL data plane has no Entra principal on connections; the policy view says ``vyomiEnforcement: stored-only`` there. publicNetworkAccess=Disabled blocks the data plane except through an approved private endpoint (x-vyomi-private-endpoint).
System classification names follow the MICROSOFT.* convention but are not verified against a real account.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from urllib.parse import unquote

from core import azure_netaccess as _na

ACCT_T = "Microsoft.Purview/accounts"
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,61}[A-Za-z0-9]$")
SYS_RULESETS = ("AzureStorage", "AdlsGen2", "AzureSqlDatabase", "AzurePostgreSql")
SQL_KINDS = ("AzureSqlDatabase", "AzurePostgreSql")
SCANNABLE = ("AzureStorage", "AdlsGen2") + SQL_KINDS
DEFAULT_MIN_PCT = 60            # Purview's default minimum percentage match for a column classification
SAMPLE_ROWS = 1000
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


def _verhoeff(d):
    c = 0
    for i, ch in enumerate(reversed(d)):
        c = _VD[c][_VP[i % 8][int(ch)]]
    return c == 0


_VD = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
       [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1], [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
       [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_VP = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
       [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1], [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def _aadhaar(t, m):
    d = re.sub(r"[ -]", "", m.group(0))
    return len(d) == 12 and d[0] not in "01" and _verhoeff(d)


def _pan(t, m):
    return m.group(0)[3] in "ABCFGHLJPT"


def _nino(t, m):
    return m.group(0)[:2].upper() not in ("BG", "GB", "NK", "KN", "TN", "NT", "ZZ")


def _aba(t, m):
    d = [int(c) for c in m.group(0)]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0 and _ctx(t, m.start(), ("routing", "aba", "rtn", "transit"), 40)


def _swift(t, m):
    return _ctx(t, m.start(), ("swift", "bic"), 40)


def _passport(t, m):
    return _ctx(t, m.start(), ("passport",), 40)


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
    # added in wave 2 (names follow the MICROSOFT.* convention, unverified like the rest)
    "MICROSOFT.GOVERNMENT.INDIA.AADHAAR": ("India Unique Identification (Aadhaar)", re.compile(r"(?<![\d-])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d-])"), _aadhaar),
    "MICROSOFT.GOVERNMENT.INDIA.PERMANENT_ACCOUNT_NUMBER": ("India Permanent Account Number (PAN)", re.compile(r"(?<![A-Za-z0-9])[A-Z]{5}\d{4}[A-Z](?![A-Za-z0-9])"), _pan),
    "MICROSOFT.GOVERNMENT.UK.NATIONAL_INSURANCE_NUMBER": ("U.K. National Insurance Number (NINO)", re.compile(r"(?<![A-Za-z0-9])[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z] ?\d{2} ?\d{2} ?\d{2} ?[A-D](?![A-Za-z0-9])"), _nino),
    "MICROSOFT.GOVERNMENT.US.INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER": ("U.S. Individual Taxpayer Identification Number (ITIN)", re.compile(r"(?<![\d-])9\d{2}-(?:5\d|6[0-5]|7\d|8[0-8]|9[0-2]|9[4-9])-\d{4}(?![\d-])"), None),
    "MICROSOFT.GOVERNMENT.US.PASSPORT_NUMBER": ("U.S. Passport Number", re.compile(r"(?<![\d-])\d{9}(?![\d-])"), _passport),
    "MICROSOFT.FINANCIAL.US.ABA_ROUTING_NUMBER": ("ABA Routing Number", re.compile(r"(?<![\d-])\d{9}(?![\d-])"), _aba),
    "MICROSOFT.FINANCIAL.SWIFT_CODE": ("SWIFT Code", re.compile(r"(?<![A-Za-z0-9])[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?(?![A-Za-z0-9])"), _swift),
    "MICROSOFT.SECURITY.AZURE_SQL_CONNECTION_STRING": ("Azure SQL Connection String", re.compile(r"(?i)(?:Server|Data Source)\s*=\s*[^;\n]+;(?:[^;\n]*;)*?\s*(?:Password|Pwd)\s*=\s*[^;\s'\"]{3,}"), None),
}
_OWNING = {"MICROSOFT.FINANCIAL.CREDIT_CARD_NUMBER", "MICROSOFT.GOVERNMENT.US.SOCIAL_SECURITY_NUMBER", "MICROSOFT.FINANCIAL.INTERNATIONAL_BANKING_ACCOUNT_NUMBER",
           "MICROSOFT.PERSONAL.IPADDRESS", "MICROSOFT.SECURITY.AZURE_STORAGE_ACCOUNT_KEY",
           "MICROSOFT.GOVERNMENT.INDIA.AADHAAR", "MICROSOFT.GOVERNMENT.US.INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER", "MICROSOFT.GOVERNMENT.UK.NATIONAL_INSURANCE_NUMBER"}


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


def _column_rule(rule):
    """A classificationrule -> (data matcher|None, [column-name regex], minimum percentage). SQL column scans: a data pattern needs
    `minimumPercentageMatch` percent of the sampled values to match; a column pattern is matched against the column name; with both,
    both must hold (documented Purview behaviour, unverified)."""
    props = rule.get("properties") or {}
    cols = [re.compile(cp.get("pattern") or "", re.I) for cp in props.get("columnPatterns") or [] if cp.get("pattern")]
    data = _custom_matcher(rule) if props.get("dataPatterns") else None
    pct = props.get("minimumPercentageMatch")
    return data, cols, float(DEFAULT_MIN_PCT if pct is None else pct)


def _validate_rule(body):
    p = body.get("properties") or {}
    if str(body.get("kind") or "Custom") != "Custom":
        return "Only kind 'Custom' classification rules can be created."
    if not p.get("classificationName"):
        return "properties.classificationName is required."
    if p.get("classificationAction") not in (None, "Keep", "Delete"):
        return "properties.classificationAction must be Keep or Delete."
    pats = p.get("dataPatterns") or []
    cpats = p.get("columnPatterns") or []
    if not pats and not cpats:
        return "properties.dataPatterns (or columnPatterns) needs at least one Regex or Dictionary pattern."
    for cp in cpats:
        try:
            re.compile(cp.get("pattern") or "")
        except re.error as e:
            return "Invalid column pattern regular expression: %s" % e
        if not cp.get("pattern"):
            return "A column pattern needs 'pattern'."
    mp = p.get("minimumPercentageMatch")
    if mp is not None and not (isinstance(mp, (int, float)) and not isinstance(mp, bool) and 0 <= mp <= 100):
        return "properties.minimumPercentageMatch must be a number between 0 and 100."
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
                     r"(accounts|checknameavailability)(?:/([^/]+))?(?:/([^/]+))?(?:/([^/]+))?$", re.I)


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
            "terms": {}, "relationships": {}, "policies": {}, "root": name}


# private link sub-resources of an account (groupId -> private DNS zone); the same table lives in core/azure_netsvc_core.PRIVATE_LINK
PRIVATE_LINK_RESOURCES = {"account": "privatelink.purview.azure.com", "portal": "privatelink.purviewstudio.azure.com", "blob": "privatelink.blob.core.windows.net",
                          "queue": "privatelink.queue.core.windows.net", "namespace": "privatelink.servicebus.windows.net"}


def _arm_sub(state, method, sub, rg, name, sub2, sub3, body):
    rec = _find(state, name)
    if rec is None or rec["_sub"].lower() != sub.lower() or rec["_rg"].lower() != str(rg).lower():
        return _err(404, "ResourceNotFound", "The Resource 'Microsoft.Purview/accounts/%s' under resource group '%s' was not found." % (name, rg))
    kind = sub2.lower()
    if kind == "privatelinkresources":
        if method != "GET":
            return _err(405, "MethodNotAllowed", "Use GET.")
        items = [{"id": "%s/privateLinkResources/%s" % (rec["id"], g), "name": g, "type": "Microsoft.Purview/accounts/privateLinkResources",
                  "properties": {"groupId": g, "requiredMembers": [g], "requiredZoneNames": [z]}} for g, z in PRIVATE_LINK_RESOURCES.items()]
        if sub3:
            hit = next((i for i in items if i["name"].lower() == sub3.lower()), None)
            return _ok(hit) if hit else _err(404, "ResourceNotFound", "The private link resource '%s' was not found." % sub3)
        return _ok({"value": items})
    if kind == "privateendpointconnections":
        from core import azure_netsvc_core as _ns
        chain = ["accounts", name, "privateEndpointConnections"] + ([sub3] if sub3 else [])
        r = _ns.pec_request(state, method, rec["_sub"], rec["_rg"], chain, body)
        if r is not None:
            return r
    return _err(404, "NotFound", "Unsupported Purview account sub-resource '%s'." % sub2)


def handle_arm(state, method, path, query=None, body=None, base=""):
    """-> ARM response dict, or None when `path` is not a Purview path."""
    p = str(path).split("?", 1)[0].rstrip("/")
    m = _ARM_RE.match(p)
    if not m:
        return None
    method = (method or "GET").upper()
    body = body if isinstance(body, dict) else {}
    sub, rg, coll, name, sub2, sub3 = m.group(1), m.group(2), m.group(3).lower(), m.group(4), m.group(5), m.group(6)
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
        return _arm_sub(state, method, sub, rg, name, sub2, sub3, body)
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
            from core import azure_netsvc_core as _ns
            for k in [k for k in state if isinstance(k, str) and k.startswith(_key(rec["_sub"], rec["_rg"], name) + "/privateendpointconnections/")]:
                _ns.on_delete(state, state.pop(k))               # the connected private endpoint shows Disconnected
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
            _drop_rels(dp, g)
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
        if rs and rt == "System" and rs not in SYS_RULESETS:
            return "The system scan ruleset '%s' does not exist (use %s)." % (rs, ", ".join(SYS_RULESETS))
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
    excluded, custom, exts, crules, min_pct = set(), [], list(TEXT_EXT), [], DEFAULT_MIN_PCT
    if pr.get("scanRulesetType") == "Custom" and pr.get("scanRulesetName") in dp["rulesets"]:
        rp = dp["rulesets"][pr["scanRulesetName"]].get("properties") or {}
        excluded = set(rp.get("excludedSystemClassifications") or [])
        if isinstance(rp.get("minimumPercentageMatch"), (int, float)):
            min_pct = float(rp["minimumPercentageMatch"])
        for rn in rp.get("includedCustomClassificationRuleNames") or []:
            rule = dp["rules"].get(rn)
            if rule and (rule.get("properties") or {}).get("ruleStatus", "Enabled") != "Disabled":
                custom.append((rule["properties"]["classificationName"], _custom_matcher(rule) if rule["properties"].get("dataPatterns") else (lambda t: 0),
                               rule["properties"].get("classificationAction", "Keep")))
                crules.append((rule["properties"]["classificationName"], rule["properties"].get("classificationAction", "Keep"), _column_rule(rule)))
        sr = rp.get("scanningRule") or {}
        e = [("." + x.lstrip(".").lower()) for x in (sr.get("fileExtensions") or []) + (sr.get("customFileExtensions") or [])]
        if e:
            exts = e
    system = {n for n in SYSTEM_RULES if n not in excluded and n.split(".", 1)[1] not in excluded}
    # a custom rule with action Delete removes that classification name from the system results
    deleted = {n for n, _f, a in custom if a == "Delete"}
    return system, [(n, f) for n, f, a in custom if a != "Delete"], tuple(exts), deleted, [(n, c) for n, a, c in crules if a != "Delete"], min_pct


# ───────────────────────────── SQL data source scanning ─────────────────────────────
def _dialect(store):
    try:
        return "sqlite" if store.param_placeholder(1) == "?" else "postgres"
    except Exception:
        return "sqlite"


def _qi(name):
    return '"' + str(name).replace('"', '""') + '"'


def _sql_targets(d, scan, store):
    """-> ([(db_id, host, database)], error message). Resolves a Purview SQL data source to databases of the simulator SQL store."""
    dprops = d.get("properties") or {}
    sprops = scan.get("properties") or {}
    ep = str(sprops.get("serverEndpoint") or dprops.get("serverEndpoint") or "").strip()
    rid = str(dprops.get("resourceId") or "").rstrip("/")
    server = ep.split(".")[0] if ep else (rid.split("/")[-1] if "/servers/" in rid.lower() or "/flexibleservers/" in rid.lower() else str(dprops.get("resourceName") or ""))
    if not server:
        return [], "The data source needs properties.serverEndpoint (or a resourceId ending in the server name)."
    pg = d["kind"] == "AzurePostgreSql"
    host = ep or ("%s.postgres.database.azure.com" % server if pg else "%s.database.windows.net" % server)
    dbname = sprops.get("databaseName") or dprops.get("databaseName")
    override = sprops.get("vyomiInstance") or dprops.get("vyomiInstance")
    if override:
        return ([(override, host, dbname or override)] if store.instance_exists(override) else []), "Simulator SQL instance '%s' was not found." % override
    names = [dbname] if dbname else list((getattr(store, "_azure_sql_servers", {}) or {}).get(server, {}).get("databases") or [])
    out = []
    for n in names:
        for cand in ("azuresql:%s/%s" % (server, n), server if (pg and n in (server, None)) else None):
            if cand and store.instance_exists(cand):
                out.append((cand, host, n))
                break
    if not out and pg and not dbname and store.instance_exists(server):
        out.append((server, host, server))
    if not out:
        return [], "No simulator SQL database matches server '%s'%s." % (server, " database '%s'" % dbname if dbname else "")
    return out, None


def _db_tables(store, db_id, dialect):
    """-> [(schema, table, [(column, type)])] for the user tables of one database."""
    out = []
    if dialect == "sqlite":
        names = [r[0] for r in store.execute_sql(db_id, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")["rows"]]
        for t in names:
            if t.startswith("__"):
                continue                                     # Vyomi-internal bookkeeping tables
            cols = [(r[1], str(r[2] or "")) for r in store.execute_sql(db_id, "PRAGMA table_info(%s)" % _qi(t))["rows"]]
            out.append(("dbo", t, cols))
    else:
        rows = store.execute_sql(db_id, "SELECT table_schema, table_name FROM information_schema.tables WHERE table_type='BASE TABLE' "
                                        "AND table_schema NOT IN ('pg_catalog','information_schema') ORDER BY 1,2")["rows"]
        for sch, t in rows:
            if t.startswith("__"):
                continue
            cols = [(r[0], str(r[1] or "")) for r in store.execute_sql(
                db_id, "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema='%s' AND table_name='%s' ORDER BY ordinal_position"
                % (sch.replace("'", "''"), t.replace("'", "''")))["rows"]]
            out.append((sch, t, cols))
    return out


def classify_column(col, values, system, crules, min_pct):
    """Column classification. `values` = sampled non-null values. -> {classification: {"matchedRows", "sampledRows", "percentage"}}.
    A system rule applies when its matching share of values reaches `min_pct`; a custom rule per its own minimumPercentageMatch."""
    vals = [str(v) for v in values if v is not None and str(v) != ""]
    total = len(vals)
    out = {}
    if not total:
        return out
    hits = {}
    for v in vals:
        for name in scan_text("%s: %s" % (col, v), system):
            hits[name] = hits.get(name, 0) + 1
    for name, n in hits.items():
        pct = 100.0 * n / total
        if pct >= min_pct:
            out[name] = {"matchedRows": n, "sampledRows": total, "percentage": round(pct, 2)}
    for name, (data, cols, cmin) in crules:
        if cols and not any(rx.search(col) for rx in cols):
            continue
        if data is None:
            out[name] = {"matchedRows": total, "sampledRows": total, "percentage": 100.0}
            continue
        n = sum(1 for v in vals if data(v))
        pct = 100.0 * n / total
        if n and pct >= cmin:
            out[name] = {"matchedRows": n, "sampledRows": total, "percentage": round(pct, 2)}
    return out


def _run_sql_scan(dp, ds, scan, run, store):
    d = dp["datasources"][ds]
    if store is None:
        run.update(status="Failed", endTime=_now(), error={"code": "NoStorage", "message": "The simulator SQL store is not available."})
        return run
    targets, err = _sql_targets(d, scan, store)
    if not targets:
        run.update(status="Failed", endTime=_now(), error={"code": "DatabaseNotFound", "message": err})
        return run
    system, _custom, _exts, deleted, crules, min_pct = _effective_rules(dp, scan)
    pr = scan.get("properties") or {}
    try:
        limit = max(1, min(10000, int(pr.get("vyomiSampleRows") or SAMPLE_ROWS)))
    except (TypeError, ValueError):
        limit = SAMPLE_ROWS
    coll = pr["collection"]["referenceName"]
    pg = d["kind"] == "AzurePostgreSql"
    for g in [g for g, a in dp["assets"].items() if a["_ds"] == ds and a["_scan"] == scan["name"]]:
        dp["assets"].pop(g)
    tables = ctables = cols_n = ccols = 0
    now = _now()

    def put(guid, type_name, name, qn, classifications=(), attrs=None, extra=None):
        dp["assets"][guid] = {"guid": guid, "_ds": ds, "_scan": scan["name"], "typeName": type_name, "name": name, "qualifiedName": qn, "collectionId": coll,
                              "size": 0, "scannedAt": now, "scanned": True, "terms": [], "attrs": attrs or {}, **(extra or {}),
                              "classifications": [{"typeName": k, "attributes": v, "entityStatus": "ACTIVE"} for k, v in classifications]}
    try:
        dialect = _dialect(store)
        for db_id, host, dbname in targets:
            scheme = "postgresql" if pg else "mssql"
            pre = "azure_postgresql" if pg else "azure_sql"
            dbq = "%s://%s/%s" % (scheme, host, dbname)
            dbg = str(uuid.uuid5(uuid.NAMESPACE_URL, dbq))
            put(dbg, pre + "_db", dbname, dbq, attrs={"server": host})
            for sch, t, cols in _db_tables(store, db_id, dialect):
                tq = "%s/%s/%s" % (dbq, sch, t)
                tg = str(uuid.uuid5(uuid.NAMESPACE_URL, tq))
                data = store.execute_sql(db_id, "SELECT * FROM %s LIMIT %d" % (_qi(t) if dialect == "sqlite" else "%s.%s" % (_qi(sch), _qi(t)), limit))["rows"]
                tclass, colguids = {}, []
                for i, (cname, ctype) in enumerate(cols):
                    found = {k: v for k, v in classify_column(cname, [r[i] for r in data if i < len(r) and not isinstance(r[i], (bytes, bytearray, memoryview))], system, crules, min_pct).items()
                             if k not in deleted}
                    cg = str(uuid.uuid5(uuid.NAMESPACE_URL, "%s#%s" % (tq, cname)))
                    colguids.append(cg)
                    put(cg, pre + "_column", cname, "%s#%s" % (tq, cname), sorted(found.items()), {"data_type": ctype}, {"_table": tg})
                    cols_n += 1
                    if found:
                        ccols += 1
                    for k, v in found.items():
                        if k not in tclass or v["percentage"] > tclass[k]["percentage"]:
                            tclass[k] = v
                put(tg, pre + "_table", t, tq, sorted(tclass.items()), {"schema": sch, "rowsSampled": len(data), "columnCount": len(cols)}, {"_columns": colguids})
                tables += 1
                if tclass:
                    ctables += 1
    except Exception as e:
        run.update(status="Failed", endTime=_now(), error={"code": "ScanError", "message": "The SQL scan failed: %s" % e})
        return run
    run["assets"] = {"classified": ctables, "discovered": tables, "skipped": 0, "columnsDiscovered": cols_n, "columnsClassified": ccols}
    run.update(status="Succeeded", endTime=_now(), scanRulesetVersion=1, scanRulesetType=pr.get("scanRulesetType"))
    return run


def _run_scan(dp, ds, scan, run_id, blob_store, sql_store=None):
    d = dp["datasources"][ds]
    run = {"scanResultId": run_id, "startTime": _now(), "queuedTime": _now(), "pipelineStartTime": _now(), "status": "Running",
           "scanLevelType": "Full", "runType": "Manual", "dataSourceType": d["kind"], "assets": {"classified": 0, "discovered": 0}, "diagnostics": {"notifications": []}}
    if d["kind"] not in SCANNABLE:
        run.update(status="Failed", endTime=_now(), error={"code": "UnsupportedDataSource", "message":
                   "Vyomi scans Azure Storage, ADLS Gen2, Azure SQL Database and Azure PostgreSQL data sources only; '%s' is registered but not scannable." % d["kind"]})
        return run
    if d["kind"] in SQL_KINDS:
        return _run_sql_scan(dp, ds, scan, run, sql_store)
    if blob_store is None:
        run.update(status="Failed", endTime=_now(), error={"code": "NoStorage", "message": "The simulator Blob store is not available."})
        return run
    system, custom, exts, deleted, _crules, _min = _effective_rules(dp, scan)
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


def _runs(dp, method, ds, scan, rest, qs, payload, blob_store, sql_store=None):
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
        run = _run_scan(dp, ds, dp["scans"][ds + "/" + scan], rid, blob_store, sql_store)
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
_ASSET_LABELS = {"azure_datalake_gen2_path": "Azure Data Lake Storage Gen2", "azure_blob_path": "Azure Blob Storage", "azure_sql_db": "Azure SQL Database",
                 "azure_sql_table": "Azure SQL Table", "azure_sql_column": "Azure SQL Column", "azure_postgresql_db": "Azure Database for PostgreSQL",
                 "azure_postgresql_table": "Azure PostgreSQL Table", "azure_postgresql_column": "Azure PostgreSQL Column", "Process": "Process"}


def _asset_hit(dp, a):
    names = [dp["terms"][t]["name"] for t in a["terms"] if t in dp["terms"]]
    return {"@search.score": 1.0, "id": a["guid"], "name": a["name"], "qualifiedName": a["qualifiedName"], "entityType": a["typeName"],
            "assetType": [_ASSET_LABELS.get(a["typeName"], a["typeName"])], "collectionId": a["collectionId"],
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


ENTITY_TYPES = ("DataSet", "Process", "azure_blob_path", "azure_datalake_gen2_path", "azure_sql_db", "azure_sql_table", "azure_sql_column",
                "azure_postgresql_db", "azure_postgresql_table", "azure_postgresql_column", "adf_copy_activity", "adf_data_flow_activity",
                "adf_execute_ssis_package_activity", "azure_synapse_pipeline_activity", "databricks_notebook", "spark_application")
PROCESS_TYPES = ("Process", "adf_copy_activity", "adf_data_flow_activity", "adf_execute_ssis_package_activity", "azure_synapse_pipeline_activity",
                 "databricks_notebook", "spark_application")
REL_TYPES = {"dataset_process_inputs": ("dataset", "process"), "process_dataset_outputs": ("process", "dataset")}


def _is_proc(a):
    return a["typeName"] in PROCESS_TYPES


def _ref_of(a):
    return {"guid": a["guid"], "typeName": a["typeName"], "uniqueAttributes": {"qualifiedName": a["qualifiedName"]}}


def _by_unique(dp, type_name, qn):
    return next((a for a in dp["assets"].values() if a["typeName"] == type_name and a["qualifiedName"] == qn), None)


def _resolve(dp, ref, temp=None):
    """An Atlas object id ({guid} or {typeName, uniqueAttributes}) -> asset record or None."""
    if not isinstance(ref, dict):
        return None
    g = ref.get("guid")
    if g is not None:
        return dp["assets"].get((temp or {}).get(g, g))
    ua = (ref.get("uniqueAttributes") or {}).get("qualifiedName")
    return _by_unique(dp, ref.get("typeName"), ua) if ua else None


def _hdr(a):
    return {"guid": a["guid"], "typeName": a["typeName"], "status": "ACTIVE", "displayText": a["name"], "attributes": {"qualifiedName": a["qualifiedName"], "name": a["name"]}}


def _entity(dp, guid):
    a = dp["assets"].get(guid)
    if a is None:
        return None
    attrs = {"name": a["name"], "qualifiedName": a["qualifiedName"], "size": a["size"], **(a.get("attrs") or {})}
    rel = {}
    rels = list(dp["relationships"].values())
    if _is_proc(a):
        attrs["inputs"] = [_ref_of(dp["assets"][r["end1"]["guid"]]) for r in rels if r["typeName"] == "dataset_process_inputs" and r["end2"]["guid"] == guid and r["end1"]["guid"] in dp["assets"]]
        attrs["outputs"] = [_ref_of(dp["assets"][r["end2"]["guid"]]) for r in rels if r["typeName"] == "process_dataset_outputs" and r["end1"]["guid"] == guid and r["end2"]["guid"] in dp["assets"]]
        rel = {"inputs": [{**_hdr(dp["assets"][x["guid"]]), "relationshipType": "dataset_process_inputs"} for x in attrs["inputs"]],
               "outputs": [{**_hdr(dp["assets"][x["guid"]]), "relationshipType": "process_dataset_outputs"} for x in attrs["outputs"]]}
    else:
        rel["inputToProcesses"] = [{**_hdr(dp["assets"][r["end2"]["guid"]]), "relationshipType": "dataset_process_inputs"} for r in rels
                                   if r["typeName"] == "dataset_process_inputs" and r["end1"]["guid"] == guid and r["end2"]["guid"] in dp["assets"]]
        rel["outputFromProcesses"] = [{**_hdr(dp["assets"][r["end1"]["guid"]]), "relationshipType": "process_dataset_outputs"} for r in rels
                                      if r["typeName"] == "process_dataset_outputs" and r["end2"]["guid"] == guid and r["end1"]["guid"] in dp["assets"]]
    if a.get("_columns"):
        rel["columns"] = [_hdr(dp["assets"][c]) for c in a["_columns"] if c in dp["assets"]]
    if a.get("_table") and a["_table"] in dp["assets"]:
        rel["table"] = _hdr(dp["assets"][a["_table"]])
    return {"referredEntities": {}, "entity": {"guid": guid, "typeName": a["typeName"], "status": "ACTIVE", "createTime": a["scannedAt"],
            "attributes": attrs, "relationshipAttributes": rel,
            "classifications": a["classifications"], "meanings": [{"termGuid": t, "displayText": dp["terms"][t]["name"]} for t in a["terms"] if t in dp["terms"]],
            "collectionId": a["collectionId"]}}


def _rel_rec(dp, type_name, e1, e2, derived=None):
    for r in dp["relationships"].values():
        if r["typeName"] == type_name and r["end1"]["guid"] == e1["guid"] and r["end2"]["guid"] == e2["guid"]:
            return r
    g = str(uuid.uuid4())
    dp["relationships"][g] = {"guid": g, "typeName": type_name, "status": "ACTIVE", "label": "r:" + type_name, "createTime": _now(), "updateTime": _now(),
                              "end1": {"guid": e1["guid"], "typeName": e1["typeName"], "uniqueAttributes": {"qualifiedName": e1["qualifiedName"]}},
                              "end2": {"guid": e2["guid"], "typeName": e2["typeName"], "uniqueAttributes": {"qualifiedName": e2["qualifiedName"]}}, "_derived": derived}
    return dp["relationships"][g]


def _rel_view(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _drop_rels(dp, guid, derived_only=False):
    for g in [g for g, r in dp["relationships"].items() if (r["_derived"] == guid) or (not derived_only and guid in (r["end1"]["guid"], r["end2"]["guid"]))]:
        dp["relationships"].pop(g)


def _upsert_entities(dp, entities):
    """Atlas createOrUpdate over several entities (negative guids are placeholders), all or nothing. -> (response dict, error response|None)."""
    keep_a = {g: dict(a) for g, a in dp["assets"].items()}
    keep_r = {g: dict(r) for g, r in dp["relationships"].items()}
    out, err = _upsert_entities_unchecked(dp, entities)
    if err is not None:
        dp["assets"].clear()
        dp["assets"].update(keep_a)
        dp["relationships"].clear()
        dp["relationships"].update(keep_r)
    return out, err


def _upsert_entities_unchecked(dp, entities):
    temp, staged = {}, []
    for e in entities:
        if not isinstance(e, dict) or not e.get("typeName"):
            return None, _derr(400, "BadRequest", "Every entity needs a typeName.")
        if e["typeName"] not in ENTITY_TYPES:
            return None, _derr(404, "NotFound", "ATLAS-404-00-005: Given typename %s was invalid. Supported: %s." % (e["typeName"], ", ".join(ENTITY_TYPES)))
        at = e.get("attributes") or {}
        qn, name = at.get("qualifiedName"), at.get("name")
        if not qn or not isinstance(qn, str):
            return None, _derr(400, "BadRequest", "ATLAS-400-00-0B7: attributes.qualifiedName is required (it is the unique attribute).")
        cur = _by_unique(dp, e["typeName"], qn)
        if e.get("guid") and not str(e["guid"]).startswith("-") and e["guid"] in dp["assets"]:
            cur = dp["assets"][e["guid"]]
        g = cur["guid"] if cur else str(uuid.uuid4())
        if e.get("guid") is not None:
            temp[str(e["guid"])] = g
        staged.append((e, at, cur, g))
    if len({g for *_x, g in staged}) != len(staged):
        return None, _derr(400, "BadRequest", "Two entities in one request resolve to the same entity.")
    created, updated = [], []
    for e, at, cur, g in staged:                       # first pass: the records exist so inputs/outputs can reference one another
        coll = e.get("collectionId") or (cur or {}).get("collectionId") or dp["root"]
        if coll not in _all_collections(dp):
            return None, _derr(400, "BadRequest", "The collection '%s' does not exist." % coll)
    for e, at, cur, g in staged:
        rec = cur or {"guid": g, "_ds": "", "_scan": "", "terms": [], "classifications": [], "scannedAt": _now(), "scanned": False, "size": 0, "_user": True}
        rec.update(typeName=e["typeName"], name=at.get("name") or at["qualifiedName"].rsplit("/", 1)[-1], qualifiedName=at["qualifiedName"],
                   collectionId=e.get("collectionId") or rec.get("collectionId") or dp["root"])
        extra = {k: v for k, v in at.items() if k not in ("name", "qualifiedName", "inputs", "outputs")}
        rec["attrs"] = {**(rec.get("attrs") or {}), **extra}
        if e.get("classifications") and rec.get("_user"):
            rec["classifications"] = [{"typeName": c["typeName"], "attributes": c.get("attributes") or {}, "entityStatus": "ACTIVE"} for c in e["classifications"] if c.get("typeName")]
        dp["assets"][g] = rec
        (updated if cur else created).append(g)
    for e, at, cur, g in staged:                       # second pass: process lineage edges
        rec = dp["assets"][g]
        if e["typeName"] in PROCESS_TYPES and ("inputs" in at or "outputs" in at):
            ins = [_resolve(dp, x, temp) for x in at.get("inputs") or []]
            outs = [_resolve(dp, x, temp) for x in at.get("outputs") or []]
            if any(x is None for x in ins + outs):
                return None, _derr(404, "NotFound", "ATLAS-404-00-00A: an input or output of process '%s' does not exist." % rec["qualifiedName"])
            if any(_is_proc(x) for x in ins + outs):
                return None, _derr(400, "BadRequest", "A process's inputs and outputs must be datasets, not processes.")
            _drop_rels(dp, g, derived_only=True)
            for x in ins:
                _rel_rec(dp, "dataset_process_inputs", x, rec, derived=g)
            for x in outs:
                _rel_rec(dp, "process_dataset_outputs", rec, x, derived=g)
    mut = {}
    if created:
        mut["CREATE"] = [_hdr(dp["assets"][g]) for g in created]
    if updated:
        mut["UPDATE"] = [_hdr(dp["assets"][g]) for g in updated]
    return {"mutatedEntities": mut, "guidAssignments": {k: v for k, v in temp.items() if str(k).startswith("-")}}, None


def _delete_entities(dp, guids):
    gone = []
    for g in guids:
        a = dp["assets"].get(g)
        if a is None:
            continue
        _drop_rels(dp, g)
        for t in dp["terms"].values():
            if g in t["_assigned"]:
                t["_assigned"].remove(g)
        dp["assets"].pop(g)
        gone.append(_hdr(a))
    return {"mutatedEntities": {"DELETE": gone} if gone else {}, "guidAssignments": {}}


def _qlist(q, key):
    v = (q or {}).get(key)
    if v is None:
        return []
    return [x for x in (v if isinstance(v, (list, tuple)) else str(v).split(",")) if x]


def _entities(dp, method, parts, q, payload):
    if not parts:
        if method != "POST":
            return _derr(405, "MethodNotAllowed", "Use POST to create or update an entity.")
        e = payload.get("entity")
        if not isinstance(e, dict):
            return _derr(400, "BadRequest", "The body needs an 'entity' object.")
        out, err = _upsert_entities(dp, [e] + [x for x in (payload.get("referredEntities") or {}).values() if isinstance(x, dict)])
        return err or _resp(_ok(out))
    if parts[0] == "bulk":
        if method == "POST":
            out, err = _upsert_entities(dp, [x for x in payload.get("entities") or [] if True])
            return err or _resp(_ok(out))
        guids = _qlist(q, "guid")
        if method == "GET":
            found = [_entity(dp, g)["entity"] for g in guids if g in dp["assets"]]
            return _resp(_ok({"entities": found, "referredEntities": {}}))
        if method == "DELETE":
            return _resp(_ok(_delete_entities(dp, guids)))
    if parts[0] == "guid" and len(parts) == 2:
        if method == "GET":
            e = _entity(dp, parts[1])
            return _resp(_ok(e)) if e else _derr(404, "NotFound", "ATLAS-404-00-007: Given instance guid %s is invalid/not found." % parts[1])
        if method == "DELETE":
            if parts[1] not in dp["assets"]:
                return _derr(404, "NotFound", "ATLAS-404-00-007: Given instance guid %s is invalid/not found." % parts[1])
            return _resp(_ok(_delete_entities(dp, [parts[1]])))
    if parts[0] == "uniqueAttribute" and len(parts) == 3 and parts[1] == "type" and method == "GET":
        qn = (q or {}).get("attr:qualifiedName") or (q or {}).get("attr_qualifiedName")
        a = _by_unique(dp, parts[2], qn) if qn else None
        e = _entity(dp, a["guid"]) if a else None
        return _resp(_ok(e)) if e else _derr(404, "NotFound", "ATLAS-404-00-00B: Instance %s with unique attribute {qualifiedName=%s} does not exist." % (parts[2], qn))
    return _derr(404, "NotFound", "Unsupported entity operation.")


def _relationships(dp, method, parts, payload):
    if not parts:
        if method != "POST":
            return _derr(405, "MethodNotAllowed", "Use POST to create a relationship.")
        t = payload.get("typeName")
        if t not in REL_TYPES:
            return _derr(404, "NotFound", "ATLAS-404-00-005: relationship type '%s' was not found. Supported: %s." % (t, ", ".join(REL_TYPES)))
        e1, e2 = _resolve(dp, payload.get("end1")), _resolve(dp, payload.get("end2"))
        if e1 is None or e2 is None:
            return _derr(404, "NotFound", "ATLAS-404-00-00A: an end of the relationship does not exist.")
        k1, k2 = REL_TYPES[t]
        if _is_proc(e1) != (k1 == "process") or _is_proc(e2) != (k2 == "process"):
            return _derr(400, "BadRequest", "ATLAS-400-00-0B9: '%s' relates a %s (end1) to a %s (end2)." % (t, k1, k2))
        return _resp(_ok(_rel_view(_rel_rec(dp, t, e1, e2))))
    if parts[0] == "guid" and len(parts) == 2:
        r = dp["relationships"].get(parts[1])
        if r is None:
            return _derr(404, "NotFound", "ATLAS-404-00-00C: relationship guid %s was not found." % parts[1])
        if method == "GET":
            return _resp(_ok({"relationship": _rel_view(r), "referredEntities": {}}))
        if method == "DELETE":
            dp["relationships"].pop(parts[1])
            return _resp(_ok(None, 204))
    return _derr(404, "NotFound", "Unsupported relationship operation.")


def _lineage_info(dp, base, direction, depth):
    edges = [(r["end1"]["guid"], r["end2"]["guid"], r["guid"]) for r in dp["relationships"].values()
             if r["end1"]["guid"] in dp["assets"] and r["end2"]["guid"] in dp["assets"]]
    seen_nodes, seen_rel = {base}, {}
    for want in ("INPUT", "OUTPUT"):
        if direction not in (want, "BOTH"):
            continue
        frontier = [(base, 0)]
        while frontier:
            node, cost = frontier.pop()
            for f, t, rg in edges:
                nxt = f if want == "INPUT" and t == node else t if want == "OUTPUT" and f == node else None
                if nxt is None:
                    continue
                c = cost + (0 if _is_proc(dp["assets"][nxt]) else 1)       # a hop = one dataset step (the process between two datasets is free)
                if c > depth:
                    continue
                if _is_proc(dp["assets"][nxt]) and c + 1 > depth and any((t2 if want == "INPUT" else f2) == nxt for f2, t2, _g in edges):
                    continue                                              # a process whose datasets lie beyond the depth is not drawn
                seen_rel[rg] = (f, t)
                if nxt not in seen_nodes:
                    seen_nodes.add(nxt)
                    frontier.append((nxt, c))
    gmap = {}
    for g in seen_nodes:
        a = dp["assets"][g]
        gmap[g] = {"typeName": a["typeName"], "guid": g, "status": "ACTIVE", "displayText": a["name"], "classificationNames": [c["typeName"] for c in a["classifications"]],
                   "meaningNames": [dp["terms"][t]["name"] for t in a["terms"] if t in dp["terms"]], "meanings": [], "isIncomplete": False, "labels": [],
                   "attributes": {"qualifiedName": a["qualifiedName"], "name": a["name"]}}
    return {"baseEntityGuid": base, "lineageDirection": direction, "lineageDepth": depth, "lineageWidth": 6, "childrenCount": -1, "guidEntityMap": gmap,
            "relations": [{"fromEntityId": f, "toEntityId": t, "relationshipId": rg} for rg, (f, t) in sorted(seen_rel.items())], "widthCounts": {}}


def _lineage(dp, method, parts, q):
    if method != "GET":
        return _derr(405, "MethodNotAllowed", "Use GET for lineage.")
    if parts and parts[0] == "uniqueAttribute" and len(parts) == 3 and parts[1] == "type":
        qn = (q or {}).get("attr:qualifiedName") or (q or {}).get("attr_qualifiedName")
        a = _by_unique(dp, parts[2], qn) if qn else None
        guid = a["guid"] if a else None
    else:
        guid = parts[0] if len(parts) == 1 else None
    if guid not in dp["assets"]:
        return _derr(404, "NotFound", "ATLAS-404-00-007: Given instance guid %s is invalid/not found." % guid)
    direction = str((q or {}).get("direction") or "BOTH").upper()
    if direction not in ("INPUT", "OUTPUT", "BOTH"):
        return _derr(400, "BadRequest", "direction must be INPUT, OUTPUT or BOTH.")
    try:
        depth = int((q or {}).get("depth") if (q or {}).get("depth") is not None else 3)
    except (TypeError, ValueError):
        return _derr(400, "BadRequest", "depth must be an integer.")
    return _resp(_ok(_lineage_info(dp, guid, direction, max(0, depth))))


# insights: rollups of the real catalog state (Microsoft documents no public REST for Data Estate Insights; the shapes are Vyomi's)
def _insights(dp, report):
    assets = list(dp["assets"].values())
    cls = {}
    for a in assets:
        for c in a["classifications"]:
            e = cls.setdefault(c["typeName"], {"classification": c["typeName"], "assets": 0, "occurrences": 0})
            e["assets"] += 1
            e["occurrences"] += int((c.get("attributes") or {}).get("count") or (c.get("attributes") or {}).get("matchedRows") or 1)
    runs = list(dp["runs"].values())
    by = lambda keyf, items: {k: sum(1 for i in items if keyf(i) == k) for k in sorted({keyf(i) for i in items})}
    scanned = [a for a in assets if not a.get("_user")]
    out = {
        "assets": {"total": len(assets), "scanned": len(scanned), "userEntities": len(assets) - len(scanned), "byType": by(lambda a: a["typeName"], assets),
                   "byCollection": by(lambda a: a["collectionId"], assets), "classified": sum(1 for a in assets if a["classifications"]),
                   "unclassified": sum(1 for a in scanned if not a["classifications"] and a["scanned"]), "notScanned": sum(1 for a in scanned if not a["scanned"])},
        "classifications": sorted(cls.values(), key=lambda e: (-e["assets"], e["classification"])),
        "scans": {"dataSources": len(dp["datasources"]), "scans": len(dp["scans"]), "runs": len(runs), "byStatus": by(lambda r: r["status"], runs),
                  "lastRunAt": max([r["startTime"] for r in runs], default=None)},
        "glossary": {"terms": len(dp["terms"]), "byStatus": by(lambda t: t["status"], list(dp["terms"].values())),
                     "termsWithAssets": sum(1 for t in dp["terms"].values() if t["_assigned"]), "termsWithoutAssets": sum(1 for t in dp["terms"].values() if not t["_assigned"]),
                     "assetsWithTerms": sum(1 for a in assets if a["terms"])},
        "sources": [{"name": n, "kind": d["kind"], "collection": d["properties"]["collection"]["referenceName"],
                     "scans": sum(1 for k in dp["scans"] if k.split("/", 1)[0] == n), "assets": sum(1 for a in assets if a["_ds"] == n),
                     "classifiedAssets": sum(1 for a in assets if a["_ds"] == n and a["classifications"])} for n, d in sorted(dp["datasources"].items())],
        "lineage": {"relationships": len(dp["relationships"]), "processes": sum(1 for a in assets if _is_proc(a))},
    }
    if report == "summary":
        return {k: out[k] for k in ("assets", "scans", "glossary", "lineage")} | {"topClassifications": out["classifications"][:5]}
    return out.get(report)


# metadata policies (collection role assignments). Stored and validated, never enforced against the simulator.
ROLE_NAMES = ("collection-administrator", "data-source-administrator", "data-curator", "data-reader")


def _default_policy(dp, coll):
    pid = str(uuid.uuid5(uuid.NAMESPACE_URL, "policy/%s/%s" % (dp["root"], coll)))
    rules = [{"kind": "attributerule", "id": "purviewmetadatarole_builtin_%s:%s" % (r, coll), "name": "purviewmetadatarole_builtin_%s:%s" % (r, coll),
              "dnfCondition": [[{"attributeName": "derived.purview.role", "attributeValueIncludes": "purviewmetadatarole_builtin_%s" % r}]]} for r in ROLE_NAMES]
    return {"name": "policy_%s" % coll, "id": pid, "version": 0, "properties": {"description": "", "decisionRules": [], "attributeRules": rules,
            "collection": {"type": "CollectionReference", "referenceName": coll}}}


def _policies(dp, method, parts, payload):
    allc = _all_collections(dp)
    for c in allc:
        if not any((p["properties"].get("collection") or {}).get("referenceName") == c for p in dp["policies"].values()):
            d = _default_policy(dp, c)
            dp["policies"][d["id"]] = d
    if parts[:1] == ["collections"] and len(parts) == 3 and parts[2] == "metadataPolicy":
        pol = next((p for p in dp["policies"].values() if (p["properties"].get("collection") or {}).get("referenceName") == parts[1]), None)
        return _resp(_ok(pol)) if pol else _derr(404, "NotFound", "Collection '%s' was not found." % parts[1])
    if parts[:1] == ["dataPolicies"]:
        return _data_policies(dp, method, parts[1:], payload)
    if parts[:1] != ["metadataPolicies"]:
        return _derr(404, "NotFound", "Unsupported policy store operation (metadata policies and Vyomi data/DevOps policies only).")
    if len(parts) == 1:
        if method != "GET":
            return _derr(405, "MethodNotAllowed", "Use GET to list metadata policies.")
        vals = sorted(dp["policies"].values(), key=lambda p: p["name"])
        return _resp(_ok({"values": vals, "count": len(vals)}))
    pid = parts[1]
    cur = dp["policies"].get(pid)
    if method == "GET":
        return _resp(_ok(cur)) if cur else _derr(404, "NotFound", "Metadata policy '%s' was not found." % pid)
    if method == "PUT":
        if cur is None:
            return _derr(404, "NotFound", "Metadata policy '%s' was not found (policies are created with their collection)." % pid)
        pr = payload.get("properties") or {}
        coll = (pr.get("collection") or {}).get("referenceName")
        if coll != cur["properties"]["collection"]["referenceName"]:
            return _derr(400, "BadRequest", "A metadata policy can not be moved to another collection.")
        for r in pr.get("decisionRules") or []:
            if r.get("kind") != "decisionrule" or r.get("effect") not in ("Permit", "Deny"):
                return _derr(400, "BadRequest", "decisionRules[] need kind 'decisionrule' and effect Permit or Deny.")
            if not isinstance(r.get("dnfCondition"), list):
                return _derr(400, "BadRequest", "decisionRules[].dnfCondition must be a list of condition lists.")
        if int(payload.get("version", cur["version"])) != cur["version"]:
            return _derr(409, "Conflict", "The policy version is stale (current %d)." % cur["version"])
        cur["properties"] = {"description": pr.get("description", ""), "decisionRules": pr.get("decisionRules") or [],
                             "attributeRules": pr.get("attributeRules") or cur["properties"]["attributeRules"], "collection": cur["properties"]["collection"]}
        cur["version"] += 1
        return _resp(_ok(cur))
    return _derr(405, "MethodNotAllowed", "Unsupported method %s." % method)


DATA_KINDS = {"data-owner": ("Read", "Modify"), "devops": ("SQL Performance Monitor", "SQL Security Auditor")}
STORAGE_KINDS = ("AzureStorage", "AdlsGen2")


def _policy_enforcement(dp, pol):
    ds = dp["datasources"].get(pol["properties"].get("dataSource"))
    if ds is None:
        return "no-data-source"
    if str((ds["properties"] or {}).get("dataUseGovernance", "Disabled")) != "Enabled":
        return "data-use-management-disabled"
    return "enforced-blob" if ds["kind"] in STORAGE_KINDS else "stored-only"


def _data_policies(dp, method, parts, payload):
    """/policystore/dataPolicies[/{id}] (Vyomi model of Purview data-owner and DevOps policies)."""
    store = dp.setdefault("dataPolicies", {})
    view = lambda pol: dict(pol, properties=dict(pol["properties"], vyomiEnforcement=_policy_enforcement(dp, pol)))
    if not parts:
        if method != "GET":
            return _derr(405, "MethodNotAllowed", "Use GET to list data policies.")
        vals = [view(v) for _, v in sorted(store.items())]
        return _resp(_ok({"values": vals, "count": len(vals)}))
    pid = parts[0]
    cur = store.get(pid)
    if method == "GET":
        return _resp(_ok(view(cur))) if cur else _derr(404, "NotFound", "Data policy '%s' was not found." % pid)
    if method == "DELETE":
        if cur is None:
            return _derr(404, "NotFound", "Data policy '%s' was not found." % pid)
        store.pop(pid)
        return _resp(_ok(None, 204))
    if method != "PUT":
        return _derr(405, "MethodNotAllowed", "Unsupported method %s." % method)
    pr = dict(payload.get("properties") or {})
    kind = payload.get("kind") or (cur or {}).get("kind")
    if kind not in DATA_KINDS:
        return _derr(400, "BadRequest", "kind must be 'data-owner' or 'devops'.")
    if str(pr.get("effect") or "Permit") != "Permit":
        return _derr(400, "BadRequest", "Purview access policies only support effect Permit (there is no Deny policy).")
    ds = dp["datasources"].get(pr.get("dataSource"))
    if ds is None:
        return _derr(400, "BadRequest", "properties.dataSource must name a registered data source.")
    if kind == "devops" and ds["kind"] not in SQL_KINDS and ds["kind"] != "AzureSqlDatabase":
        return _derr(400, "BadRequest", "DevOps policies apply to SQL data sources only (not %s)." % ds["kind"])
    if kind == "data-owner" and ds["kind"] not in STORAGE_KINDS + SQL_KINDS:
        return _derr(400, "BadRequest", "Data owner policies are not supported on a %s data source." % ds["kind"])
    bad = [r for r in pr.get("roles") or [] if r not in DATA_KINDS[kind]]
    if not pr.get("roles") or bad:
        return _derr(400, "BadRequest", "roles must be a non-empty list from %s." % ", ".join(DATA_KINDS[kind]))
    pr["principals"] = [x if isinstance(x, dict) else {"id": str(x)} for x in pr.get("principals") or []]
    if not pr["principals"] or any(not x.get("id") for x in pr["principals"]):
        return _derr(400, "BadRequest", "principals must list at least one {id} (Entra object id, UPN or group id).")
    pr["resourceScope"] = [str(x) for x in pr.get("resourceScope") or []]
    pr["effect"] = "Permit"
    pol = {"id": "dataPolicies/%s" % pid, "name": pid, "kind": kind, "version": ((cur or {}).get("version") or 0) + 1, "properties": pr}
    store[pid] = pol
    return _resp(_ok(view(pol), 200 if cur else 201))


def _scope_covers(scope, path):
    sc, pt = scope.lower().rstrip("/"), path.lower().rstrip("/")
    return pt == sc or pt.startswith(sc + "/")


def blob_access_denied(arm_state, acct, headers, method, container=None):
    """Enforcement hook for the Blob data plane. -> None (not governed / permitted) or (status, code, message)."""
    auth = str((headers or {}).get("authorization") or (headers or {}).get("Authorization") or "")
    if not auth.lower().startswith("bearer "):
        return None                                   # SharedKey / SAS / anonymous bypass Purview policies, like real Azure
    acct_l = str(acct or "").lower()
    governed = []
    for rec in _accounts(arm_state):
        dp = rec.get("_dp") or {}
        for ds in (dp.get("datasources") or {}).values():
            pr = ds.get("properties") or {}
            rid = str(pr.get("resourceId") or "").rstrip("/")
            nm = rid.split("/")[-1].lower() or str(pr.get("resourceName") or "").lower() or str(pr.get("endpoint") or "").split("//")[-1].split(".")[0].lower()
            if ds.get("kind") in STORAGE_KINDS and nm == acct_l and str(pr.get("dataUseGovernance")) == "Enabled":
                governed.append((dp, ds["name"], rid))
    if not governed:
        return None
    try:
        from core import azure_entra_tokens_core as _tok
        dec = _tok.decode(auth.split(None, 1)[1])
    except Exception:
        dec = None
    if not dec:
        return 401, "InvalidAuthenticationInfo", "Server failed to authenticate the request. The bearer token could not be parsed."
    claims = dec[1]
    ids = {str(claims.get(k, "")).lower() for k in ("oid", "upn", "preferred_username", "appid", "azp", "sub")} | {str(g).lower() for g in claims.get("groups") or []}
    ids.discard("")
    need = "Read" if (method or "GET").upper() in ("GET", "HEAD", "OPTIONS") else "Modify"
    for dp, dsname, rid in governed:
        path = "%s/blobServices/default/containers/%s" % (rid, container) if container else rid
        for pol in (dp.get("dataPolicies") or {}).values():
            pr = pol["properties"]
            grants = need in pr["roles"] or (need == "Read" and "Modify" in pr["roles"])     # Modify implies Read
            if pol["kind"] != "data-owner" or pr.get("dataSource") != dsname or not grants:
                continue
            if any(str(x["id"]).lower() in ids for x in pr["principals"]) and (not pr["resourceScope"] or any(_scope_covers(sc, path) for sc in pr["resourceScope"])):
                return None
    try:
        from core import azure_iam_core as _iam
        action = "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/" + ("read" if need == "Read" else "write")
        for _dp, _n, rid in governed:
            if _iam.arm_check_access(arm_state, None, str(claims.get("oid") or ""), action, rid or "/").get("accessDecision") == "Allowed":
                return None
    except Exception:
        pass
    return 403, "AuthorizationPermissionMismatch", "This request is not authorized to perform this operation using this permission. No Azure RBAC data role and no Microsoft Purview access policy grants the caller access to this storage account."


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


def dispatch(arm_state, blob_store, method, path, query=None, headers=None, body=b"", sql_store=None):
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
    dp.setdefault("relationships", {})
    dp.setdefault("policies", {})
    ctx = _na.caller_context(headers, query)
    denied = _na.check_service(arm_state, rec["id"], "cognitive", {"publicNetworkAccess": (rec.get("properties") or {}).get("publicNetworkAccess")}, ctx)
    if denied:
        return _derr(denied[0], denied[1], denied[2].replace("this resource", "this Purview account"))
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
                    return _runs(dp, method, parts[1], parts[3], parts[5:], q, pl, blob_store, sql_store)
        if head == "scanrulesets":
            return _rulesets(dp, method, parts[1] if len(parts) > 1 else None, payload if isinstance(payload, dict) else {})
        if head == "systemscanrulesets":
            sys_rs = [{**_sys_ruleset(), "name": n, "kind": n} for n in SYS_RULESETS]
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
                if parts[4] == "entity":
                    return _entities(dp, method, parts[5:], q, payload if isinstance(payload, dict) else {})
                if parts[4] == "relationship":
                    return _relationships(dp, method, parts[5:], payload if isinstance(payload, dict) else {})
                if parts[4] == "lineage":
                    return _lineage(dp, method, parts[5:], q)
        if head == "insights" and len(parts) == 2:
            rep_ = _insights(dp, parts[1])
            return _resp(_ok(rep_)) if rep_ is not None else _derr(404, "NotFound", "Unknown insights report '%s' (summary, assets, classifications, scans, glossary, sources, lineage)." % parts[1])
        if head == "policystore":
            return _policies(dp, method, parts[1:], payload if isinstance(payload, dict) else {})
    except Exception as e:                               # a malformed client body must answer 400, not crash the relay
        return _derr(400, "BadRequest", "Invalid request: %s" % e)
    return _derr(404, "NotFound", "Unsupported Purview operation %s %s." % (method, p))
