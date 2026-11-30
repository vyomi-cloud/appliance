# GENERATED — vendored from core/ by wasm/build_cores.py. DO NOT EDIT.
# Edit the canonical core/ source, then re-run: python3 wasm/build_cores.py
"""Backup and DR Service (backupdr.googleapis.com/v1) on the Compute Engine core — substrate-independent.

Resources (all under projects/{p}/locations/{l}):
  backupVaults                         create/get/list/patch/delete/fetchUsable (minimum enforced retention, effectiveTime lock,
                                       accessRestriction, updateMask/etag/validateOnly/force, pagination + filter/orderBy)
  backupVaults/{v}/dataSources         created when a resource is protected; list/get
  .../dataSources/{ds}/backups         list/get/delete (enforced-retention rule), :restore
  backupPlans                          create/get/list/patch/delete (rules: standardSchedule incl. timeZone + retention days);
                                       backupPlans/{p}/revisions list/get (one immutable revision per create/update)
  backupPlanAssociations               protect a Compute instance / disk / Cloud SQL instance with a plan; :triggerBackup

A Cloud SQL instance (sqladmin.googleapis.com/Instance, resource projects/{p}/instances/{i}) is protected through the Cloud SQL core
(store._sql_store, wired by the router): a backup is a real backupRun (rows included) held in the vault, and restore creates a
real instance of the same engine or rewinds an existing same-engine one.

A backup is REAL: it takes a real Compute Engine snapshot of every disk of the instance (or of the
disk) through core/gcp_compute_instances_core (visible on the Snapshots page, label
vyomi-backupdr). Restore creates new disks from those snapshots (and a new instance for an instance
backup). Plan rules fire from a lazy tick on every call (and from core/schedule_core's PROVIDERS pass
offline), using the shared schedule seam's spec language. State lives in store.ext["backupdr"] of the
Compute store, so it persists with it on both substrates.

Honest limits: no management server / agent-based workloads (SAP HANA, Oracle, SQL Server, file
systems), no vault cross-region replication, no immutability beyond the enforced-retention and effectiveTime rules,
no ransomware/threat analysis; LRO operations complete inline (done=true); missed fires coalesce into one run.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone

try:
    from core import gcp_compute_instances_core as G
    from core import schedule_core as SC
except ImportError:  # pragma: no cover - Pyodide flat layout
    import gcp_compute_instances_core as G  # type: ignore
    import schedule_core as SC  # type: ignore

ID_RE = re.compile(r"^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$")
SQL_TYPE = "sqladmin.googleapis.com/Instance"
RES_TYPES = ("compute.googleapis.com/Instance", "compute.googleapis.com/Disk", SQL_TYPE)
ACCESS_RESTRICTIONS = ("WITHIN_PROJECT", "WITHIN_ORGANIZATION", "UNRESTRICTED", "WITHIN_ORG_BUT_UNRESTRICTED_FOR_BA")
VAULT_MASK = {"description", "labels", "backupMinimumEnforcedRetentionDuration", "annotations", "accessRestriction", "effectiveTime"}
PLAN_MASK = {"description", "labels", "backupRules"}
RECURRENCE = ("HOURLY", "DAILY", "WEEKLY", "MONTHLY", "YEARLY")
_DOW = {"MONDAY": "MON", "TUESDAY": "TUE", "WEDNESDAY": "WED", "THURSDAY": "THU", "FRIDAY": "FRI", "SATURDAY": "SAT", "SUNDAY": "SUN"}
MIN_RETENTION_S = 86400


class Resp:
    media_type = "application/json"

    def __init__(self, status, obj):
        self.status, self.headers = status, {}
        self.body = json.dumps(obj).encode()


class _E(Exception):
    def __init__(self, status, gcp_status, message):
        super().__init__(message)
        self.status, self.gcp_status, self.message = status, gcp_status, message


def _bad(m):
    return _E(400, "INVALID_ARGUMENT", m)


def _pre(m):
    return _E(400, "FAILED_PRECONDITION", m)


def _nf(kind, name):
    return _E(404, "NOT_FOUND", "%s %s not found" % (kind, name))


def _x(store):
    ext = getattr(store, "ext", None)
    if ext is None:
        raise _E(500, "INTERNAL", "backup store unavailable")
    d = ext.setdefault("backupdr", {})
    for k in ("vaults", "plans", "assocs", "datasources", "backups", "tick", "revisions", "sqlbackups"):
        d.setdefault(k, {})
    d.setdefault("seq", 0)
    return d


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _now_iso(now=None):
    return _iso(datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc))


def _parse(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def _uid(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:8] + "-" + hashlib.sha1(("u" + "|".join(parts)).encode()).hexdigest()[:12]


def _seconds(v, field):
    m = re.match(r"^(\d+)s$", str(v or ""))
    if not m:
        raise _bad("Invalid value for field '%s': %r. Must be a duration in seconds such as \"86400s\"." % (field, v))
    return int(m.group(1))


def _camel(f):
    return re.sub(r"_([a-z])", lambda m: m.group(1).upper(), f)


def _mask(q, allowed, what, body):
    """updateMask semantics: named fields only (camelCase or snake_case); no mask = every field present in the body."""
    raw = q.get("updateMask") or ""
    if not raw:
        return {k for k in body if k in allowed}
    fields = {_camel(f.strip()) for f in raw.split(",") if f.strip()}
    bad = sorted(f for f in fields if f not in allowed)
    if bad:
        raise _bad("Invalid updateMask: %s %s cannot be updated (updatable fields: %s)." % (what, ", ".join(bad), ", ".join(sorted(allowed))))
    return fields


def _page(items, q, key, extra=None):
    """pageSize / pageToken over an already ordered list; token is opaque (base64 offset)."""
    import base64
    size = q.get("pageSize")
    try:
        size = int(size) if size not in (None, "") else 100
    except (TypeError, ValueError):
        raise _bad("Invalid pageSize %r." % q.get("pageSize"))
    if size < 0:
        raise _bad("pageSize must not be negative.")
    size = min(size or 100, 1000)
    off = 0
    tok = q.get("pageToken")
    if tok:
        try:
            off = int(base64.urlsafe_b64decode(str(tok).encode()).decode().split(":", 1)[1])
        except Exception:
            raise _bad("Invalid pageToken.")
    out = {key: items[off:off + size]}
    if off + size < len(items):
        out["nextPageToken"] = base64.urlsafe_b64encode(("o:%d" % (off + size)).encode()).decode()
    out.update(extra or {})
    return out


def _filter_order(items, q, label_ok=True):
    """Small subset of AIP-160: `field=value` / `labels.k=v` terms joined by AND, and orderBy `field [desc]`."""
    flt = (q.get("filter") or "").strip()
    if flt:
        for term in re.split(r"\s+AND\s+", flt):
            m = re.match(r'^\s*([A-Za-z_.]+)\s*=\s*"?([^"]*)"?\s*$', term)
            if not m:
                raise _bad("Unsupported filter %r: use field=value terms joined by AND." % flt)
            f, v = m.group(1), m.group(2)
            if f.startswith("labels."):
                items = [i for i in items if (i.get("labels") or {}).get(f[7:]) == v]
            else:
                items = [i for i in items if str(i.get(_camel(f), "")) == v]
    ob = (q.get("orderBy") or "").strip()
    if ob:
        f, _, dr = ob.partition(" ")
        f = _camel(f)
        if f not in ("name", "createTime", "updateTime"):
            raise _bad("orderBy supports name, createTime and updateTime.")
        items = sorted(items, key=lambda i: str(i.get(f, "")), reverse=dr.strip().lower() == "desc")
    return items


def _op(project, loc, verb, target):
    oid = "operation-" + hashlib.sha1((target + verb + _now_iso()).encode()).hexdigest()[:16]
    return {"name": "projects/%s/locations/%s/operations/%s" % (project, loc, oid), "done": True,
            "metadata": {"@type": "type.googleapis.com/google.cloud.backupdr.v1.OperationMetadata", "target": target, "verb": verb,
                         "createTime": _now_iso(), "endTime": _now_iso(), "apiVersion": "v1", "requestedCancellation": False}}


def _wrap(project, loc, verb, target, resp, typ):
    r = dict(resp)
    r["@type"] = "type.googleapis.com/google.cloud.backupdr.v1." + typ
    o = _op(project, loc, verb, target)
    o["response"] = r
    return o


def _clean(rec):
    return {k: v for k, v in rec.items() if not k.startswith("_")}


# ── schedule mapping ─────────────────────────────────────────────────────────
def _validate_rule(rule, vault_min_s):
    rid = rule.get("ruleId") or ""
    if not ID_RE.match(rid):
        raise _bad("Invalid value for field 'backupRules.ruleId': %r." % rid)
    days = rule.get("backupRetentionDays")
    if not isinstance(days, int) or days < 1:
        raise _bad("backupRules[%s].backupRetentionDays must be a positive integer." % rid)
    if days * 86400 < vault_min_s:
        raise _pre("Rule %s retains backups for %d days, below the vault's minimum enforced retention of %d seconds." % (rid, days, vault_min_s))
    sch = rule.get("standardSchedule") or {}
    rec = sch.get("recurrenceType")
    if rec not in RECURRENCE:
        raise _bad("backupRules[%s].standardSchedule.recurrenceType must be one of %s." % (rid, ", ".join(RECURRENCE)))
    if rec == "HOURLY":
        n = sch.get("hourlyFrequency")
        if not isinstance(n, int) or not 1 <= n <= 23:
            raise _bad("HOURLY schedules need hourlyFrequency between 1 and 23.")
    if rec == "WEEKLY":
        dw = sch.get("daysOfWeek") or []
        if not dw or any(d not in _DOW for d in dw):
            raise _bad("WEEKLY schedules need daysOfWeek (MONDAY..SUNDAY).")
    if rec == "MONTHLY" and not (sch.get("daysOfMonth") or sch.get("weekDayOfMonth")):
        raise _bad("MONTHLY schedules need daysOfMonth or weekDayOfMonth.")
    if rec == "YEARLY" and not (sch.get("months") and (sch.get("daysOfMonth") or sch.get("weekDayOfMonth"))):
        raise _bad("YEARLY schedules need months and daysOfMonth or weekDayOfMonth.")
    _tz(sch.get("timeZone"))
    for dm in sch.get("daysOfMonth") or []:
        if not isinstance(dm, int) or not 1 <= dm <= 31:
            raise _bad("backupRules[%s].standardSchedule.daysOfMonth values must be between 1 and 31." % rid)
    bw = sch.get("backupWindow") or {}
    sh, eh = bw.get("startHourOfDay", 0), bw.get("endHourOfDay", 24)
    if not (isinstance(sh, int) and isinstance(eh, int) and 0 <= sh <= 23 and 1 <= eh <= 24 and sh < eh):
        raise _bad("backupWindow needs 0 <= startHourOfDay < endHourOfDay <= 24.")


def _tz(name):
    """IANA time zone (default UTC). Raises _bad for an unknown name."""
    name = name or "UTC"
    if name in ("UTC", "Etc/UTC", "GMT", "Z"):
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        raise _bad("Invalid timeZone %r: use an IANA time zone such as America/Los_Angeles." % name)


def _offset_min(rule, when):
    """UTC offset (minutes) of the rule's time zone at `when` (DST aware)."""
    tz = _tz(rule["standardSchedule"].get("timeZone"))
    return int(datetime.fromtimestamp(when, tz=tz).utcoffset().total_seconds() // 60)


def _spec(rule, now=None):
    """Schedule-seam spec (UTC). The rule's start hour is in its timeZone; it is converted with the offset in force at `now`."""
    sch = rule["standardSchedule"]
    rec, hh = sch["recurrenceType"], (sch.get("backupWindow") or {}).get("startHourOfDay", 0)
    if rec == "HOURLY":
        return "hourly@%d" % sch["hourlyFrequency"]
    tot = hh * 60 - _offset_min(rule, now if now is not None else time.time())
    shift = tot // 1440
    tot %= 1440
    hhmm = "%02d:%02d" % (tot // 60, tot % 60)
    if rec == "WEEKLY":
        order = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
        return "weekly@%s@%s" % (hhmm, ",".join(order[(order.index(_DOW[d]) + shift) % 7] for d in sch["daysOfWeek"]))
    return "daily@" + hhmm      # MONTHLY / YEARLY are gated on the day in _day_ok


def _day_ok(rule, when_ts):
    """MONTHLY / YEARLY day gate, evaluated on the date in the rule's time zone."""
    sch = rule["standardSchedule"]
    when = datetime.fromtimestamp(when_ts, tz=_tz(sch.get("timeZone")))
    if sch["recurrenceType"] == "MONTHLY":
        return not sch.get("daysOfMonth") or when.day in sch["daysOfMonth"]
    if sch["recurrenceType"] == "YEARLY":
        months = [m[:3] for m in sch.get("months", [])]
        return when.strftime("%b").upper() in months and (not sch.get("daysOfMonth") or when.day in sch["daysOfMonth"])
    return True


# ── vaults ───────────────────────────────────────────────────────────────────
def _vault_name(p, l, v):
    return "projects/%s/locations/%s/backupVaults/%s" % (p, l, v)


def _ts(v, field):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        raise _bad("Invalid value for field '%s': %r is not an RFC 3339 timestamp." % (field, v))


def _locked(rec, now):
    """A vault is immutable (WORM-style) once its effectiveTime has passed."""
    et = rec.get("effectiveTime")
    return bool(et) and _parse(et) <= (datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc))


def _vault_view(d, rec):
    out = _clean(rec)
    bks = [b for b in d["backups"].values() if b["_vault"] == rec["name"]]
    out["backupCount"] = str(len(bks))
    out["totalStoredBytes"] = str(sum(int(b.get("resourceSizeBytes") or 0) for b in bks))
    out["deletable"] = not bks
    return out


def _vault_list(d, p, l, q, usable=False):
    pre = "projects/%s/locations/%s/" % (p, l) if l != "-" else "projects/%s/" % p
    items = [_vault_view(d, v) for n, v in sorted(d["vaults"].items()) if n.startswith(pre) and (not usable or v["state"] == "ACTIVE")]
    return _page(_filter_order(items, q), q, "backupVaults")


def _vault_create(d, p, l, q, body, now):
    vid = q.get("backupVaultId") or ""
    if not ID_RE.match(vid):
        raise _bad("Invalid backupVaultId %r: must be 1-63 characters, start with a lowercase letter, contain only lowercase letters, digits and hyphens." % vid)
    name = _vault_name(p, l, vid)
    if name in d["vaults"]:
        raise _E(409, "ALREADY_EXISTS", "Resource %s already exists." % name)
    ret = _seconds(body.get("backupMinimumEnforcedRetentionDuration"), "backupMinimumEnforcedRetentionDuration")
    if ret < MIN_RETENTION_S:
        raise _bad("backupMinimumEnforcedRetentionDuration must be at least 1 day (86400s).")
    ar = body.get("accessRestriction") or "WITHIN_ORGANIZATION"
    if ar not in ACCESS_RESTRICTIONS:
        raise _bad("Invalid value for field 'accessRestriction': %r. Must be one of %s." % (ar, ", ".join(ACCESS_RESTRICTIONS)))
    now_s = _now_iso(now)
    rec = {"name": name, "description": body.get("description", ""), "labels": body.get("labels") or {},
           "createTime": now_s, "updateTime": now_s, "backupMinimumEnforcedRetentionDuration": "%ds" % ret,
           "state": "ACTIVE", "uid": _uid(name), "etag": _uid(name, now_s)[:8], "annotations": body.get("annotations") or {},
           "accessRestriction": ar,
           "serviceAccount": "service-%s@gcp-sa-backupdr.iam.gserviceaccount.com" % hashlib.sha1(p.encode()).hexdigest()[:12]}
    if body.get("effectiveTime"):
        et = _ts(body["effectiveTime"], "effectiveTime")
        if et <= (datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc)):
            raise _bad("effectiveTime must be in the future: the vault becomes immutable from that moment.")
        rec["effectiveTime"] = _iso(et)
    return name, rec


def _vault_patch(d, rec, q, body, now):
    if body.get("etag") and body["etag"] != rec["etag"]:
        raise _E(409, "ABORTED", "The etag %s does not match the vault's current etag; re-read it and retry." % body["etag"])
    fields = _mask(q, VAULT_MASK, "BackupVault", body)
    new, force, locked = dict(rec), str(q.get("force", "")).lower() == "true", _locked(rec, now)
    for f in fields & {"description", "labels", "annotations"}:
        new[f] = body.get(f, {} if f != "description" else "")
    if "accessRestriction" in fields:
        ar = body.get("accessRestriction") or ""
        if ar not in ACCESS_RESTRICTIONS:
            raise _bad("Invalid value for field 'accessRestriction': %r. Must be one of %s." % (ar, ", ".join(ACCESS_RESTRICTIONS)))
        new["accessRestriction"] = ar
    if "backupMinimumEnforcedRetentionDuration" in fields:
        nv = _seconds(body.get("backupMinimumEnforcedRetentionDuration"), "backupMinimumEnforcedRetentionDuration")
        cur = _seconds(rec["backupMinimumEnforcedRetentionDuration"], "x")
        if nv < MIN_RETENTION_S:
            raise _bad("backupMinimumEnforcedRetentionDuration must be at least 1 day (86400s).")
        if nv < cur and locked:
            raise _pre("The vault is locked (effectiveTime %s has passed): its minimum enforced retention duration can only be increased." % rec["effectiveTime"])
        if nv > cur and not force:
            for pl in d["plans"].values():
                if pl["backupVault"] == rec["name"] and any(r["backupRetentionDays"] * 86400 < nv for r in pl["backupRules"]):
                    raise _pre("BackupPlan %s has a rule that retains backups for less than the new minimum enforced retention of %ds; update the plan first or pass force=true." % (pl["name"], nv))
        new["backupMinimumEnforcedRetentionDuration"] = "%ds" % nv
    if "effectiveTime" in fields:
        if locked:
            raise _pre("The vault is locked (effectiveTime %s has passed); effectiveTime cannot be changed." % rec["effectiveTime"])
        if body.get("effectiveTime"):
            et = _ts(body["effectiveTime"], "effectiveTime")
            if et <= (datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc)):
                raise _bad("effectiveTime must be in the future: the vault becomes immutable from that moment.")
            new["effectiveTime"] = _iso(et)
        else:
            new.pop("effectiveTime", None)
    new["updateTime"] = _now_iso(now)
    new["etag"] = _uid(rec["name"], new["updateTime"])[:8]
    return new


def _vault_delete(store, d, rec, q, now):
    name, force = rec["name"], str(q.get("force", "")).lower() == "true"
    if q.get("etag") and q["etag"] != rec["etag"]:
        raise _E(409, "ABORTED", "The etag %s does not match the vault's current etag." % q["etag"])
    if str(q.get("ignoreBackupPlanReferences", "")).lower() != "true":
        users = [pl for pl in d["plans"].values() if pl["backupVault"] == name]
        if users:
            raise _pre("BackupVault %s is referenced by BackupPlan %s; delete the plan or pass ignoreBackupPlanReferences=true." % (name, users[0]["name"]))
    bks = [b for b in d["backups"].values() if b["_vault"] == name]
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc)
    held = [b for b in bks if _parse(b["enforcedRetentionEndTime"]) > now_dt]
    if held and _locked(rec, now):
        raise _pre("BackupVault %s is locked and %d backup(s) are still within their enforced retention (the first ends %s); it cannot be deleted, even with force." % (name, len(held), min(b["enforcedRetentionEndTime"] for b in held)))
    if bks and not force:
        raise _pre("BackupVault %s has %d backup(s); delete them first or pass force=true." % (name, len(bks)))
    return bks


def _vaults(store, d, method, p, l, rest, q, body, now):
    validate = str(q.get("validateOnly", "")).lower() == "true"
    if not rest:
        if method == "POST":
            name, rec = _vault_create(d, p, l, q, body, now)
            if not validate:
                d["vaults"][name] = rec
            return _wrap(p, l, "create", name, _vault_view(d, rec), "BackupVault")
        if method == "GET":
            return _vault_list(d, p, l, q)
        raise _E(405, "UNIMPLEMENTED", "Method not allowed")
    if rest[0] == ":fetchUsable":
        if method != "GET":
            raise _E(405, "UNIMPLEMENTED", "Method not allowed")
        return _vault_list(d, p, l, q, usable=True)
    v = rest[0]
    name = _vault_name(p, l, v)
    rec = d["vaults"].get(name)
    if len(rest) == 1:
        if rec is None:
            if method == "DELETE" and str(q.get("allowMissing", "")).lower() == "true":
                return _wrap(p, l, "delete", name, {}, "OperationMetadata")
            raise _nf("BackupVault", name)
        if method == "GET":
            return _vault_view(d, rec)
        if method == "PATCH":
            new = _vault_patch(d, rec, q, body, now)
            if not validate:
                rec.clear()
                rec.update(new)
            return _wrap(p, l, "update", name, _vault_view(d, new), "BackupVault")
        if method == "DELETE":
            bks = _vault_delete(store, d, rec, q, now)
            if not validate:
                for b in bks:
                    _drop_backup(store, d, b, enforce=False, now=now)
                for dn in [n for n, ds in d["datasources"].items() if ds["_vault"] == name]:
                    del d["datasources"][dn]
                del d["vaults"][name]
            return _wrap(p, l, "delete", name, {}, "OperationMetadata")
        raise _E(405, "UNIMPLEMENTED", "Method not allowed")
    if rec is None:
        raise _nf("BackupVault", name)
    if rest[1] != "dataSources":
        raise _E(404, "NOT_FOUND", "Unknown path")
    return _datasources(store, d, method, p, l, name, rest[2:], q, body, now)


# ── data sources + backups ───────────────────────────────────────────────────
def _ds_view(d, ds):
    out = _clean(ds)
    out["backupCount"] = str(sum(1 for b in d["backups"].values() if b["_ds"] == ds["name"]))
    return out


def _datasources(store, d, method, p, l, vname, rest, q, body, now):
    if not rest:
        if method != "GET":
            raise _E(405, "UNIMPLEMENTED", "Data sources are created by associating a backup plan with a resource.")
        return _page(_filter_order([_ds_view(d, ds) for _, ds in sorted(d["datasources"].items()) if ds["_vault"] == vname], q), q, "dataSources")
    dsname = "%s/dataSources/%s" % (vname, rest[0])
    ds = d["datasources"].get(dsname)
    if ds is None:
        raise _nf("DataSource", dsname)
    if len(rest) == 1:
        if method == "GET":
            return _ds_view(d, ds)
        raise _E(405, "UNIMPLEMENTED", "Method not allowed")
    if rest[1] != "backups":
        raise _E(404, "NOT_FOUND", "Unknown path")
    if len(rest) == 2:
        if method != "GET":
            raise _E(405, "UNIMPLEMENTED", "Backups are created by a plan rule or :triggerBackup.")
        return _page(_filter_order([_backup_view(b) for _, b in sorted(d["backups"].items(), reverse=True) if b["_ds"] == dsname], q), q, "backups")
    last = rest[2]
    verb = ""
    if ":" in last:
        last, verb = last.split(":", 1)
    bname = "%s/backups/%s" % (dsname, last)
    b = d["backups"].get(bname)
    if b is None:
        raise _nf("Backup", bname)
    if verb == "restore" and method == "POST":
        return _restore(store, d, p, l, b, body, now)
    if verb:
        raise _E(404, "NOT_FOUND", "Unknown method :%s" % verb)
    if method == "GET":
        return _backup_view(b)
    if method == "DELETE":
        _drop_backup(store, d, b, enforce=True, now=now)
        return _wrap(p, l, "delete", bname, {}, "OperationMetadata")
    raise _E(405, "UNIMPLEMENTED", "Method not allowed")


def _backup_view(b):
    out = _clean(b)
    out["gcpBackupPlanInfo"] = b.get("gcpBackupPlanInfo")
    return out


def _drop_backup(store, d, b, enforce, now=None):
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc)
    if enforce and _parse(b["enforcedRetentionEndTime"]) > now_dt:
        raise _pre("Backup %s cannot be deleted before %s (the vault's enforced retention period)." % (b["name"], b["enforcedRetentionEndTime"]))
    for sn in b["_snapshots"]:
        store.snapshots.pop("projects/%s/global/snapshots/%s" % (b["_project"], sn), None)
    d["backups"].pop(b["name"], None)
    d["sqlbackups"].pop(b["name"], None)


# ── plans ────────────────────────────────────────────────────────────────────
def _validate_rules(rules, vault):
    if not rules or not isinstance(rules, list):
        raise _bad("At least one backupRule is required.")
    if len({r.get("ruleId") for r in rules}) != len(rules):
        raise _bad("backupRules.ruleId values must be unique within a plan.")
    vmin = _seconds(vault["backupMinimumEnforcedRetentionDuration"], "x")
    for r in rules:
        _validate_rule(r, vmin)


def _plan_revise(d, rec, now_s):
    """Every create / update records an immutable BackupPlanRevision (the plan as it was then)."""
    revs = d["revisions"].setdefault(rec["name"], [])
    rid = "revision-%d" % (len(revs) + 1)
    rec["revisionId"] = rid
    rec["revisionName"] = "%s/revisions/%s" % (rec["name"], rid)
    for r in revs:
        r["state"] = "INACTIVE"
    revs.append({"name": rec["revisionName"], "revisionId": rid, "state": "ACTIVE", "createTime": now_s,
                 "backupPlanSnapshot": json.loads(json.dumps({k: v for k, v in rec.items() if k not in ("revisionId", "revisionName")}))})


def _plans(store, d, method, p, l, rest, q, body, now):
    validate = str(q.get("validateOnly", "")).lower() == "true"
    if not rest:
        if method == "POST":
            pid = q.get("backupPlanId") or ""
            if not ID_RE.match(pid):
                raise _bad("Invalid backupPlanId %r." % pid)
            name = "projects/%s/locations/%s/backupPlans/%s" % (p, l, pid)
            if name in d["plans"]:
                raise _E(409, "ALREADY_EXISTS", "Resource %s already exists." % name)
            rt = body.get("resourceType")
            if rt not in RES_TYPES:
                raise _bad("resourceType must be one of %s (other workload types need a management server, which Vyomi does not run)." % ", ".join(RES_TYPES))
            vault = d["vaults"].get(body.get("backupVault") or "")
            if vault is None:
                raise _nf("BackupVault", body.get("backupVault") or "")
            rules = body.get("backupRules") or []
            _validate_rules(rules, vault)
            now_s = _now_iso(now)
            rec = {"name": name, "description": body.get("description", ""), "labels": body.get("labels") or {}, "backupRules": rules,
                   "state": "ACTIVE", "resourceType": rt, "etag": _uid(name)[:8], "createTime": now_s, "updateTime": now_s,
                   "backupVault": vault["name"], "backupVaultServiceAccount": vault["serviceAccount"]}
            if not validate:
                d["plans"][name] = rec
                _plan_revise(d, rec, now_s)
            return _wrap(p, l, "create", name, rec, "BackupPlan")
        if method == "GET":
            pre = "projects/%s/locations/%s/" % (p, l)
            items = [dict(v) for n, v in sorted(d["plans"].items()) if n.startswith(pre) or l == "-"]
            return _page(_filter_order(items, q), q, "backupPlans")
        raise _E(405, "UNIMPLEMENTED", "Method not allowed")
    name = "projects/%s/locations/%s/backupPlans/%s" % (p, l, rest[0])
    rec = d["plans"].get(name)
    if rec is None:
        raise _nf("BackupPlan", name)
    if len(rest) > 1:
        if rest[1] != "revisions" or method != "GET":
            raise _E(404, "NOT_FOUND", "Unknown path")
        if not d["revisions"].get(name):       # plan created before revisions existed: its current state is revision 1
            _plan_revise(d, rec, rec["createTime"])
        revs = d["revisions"][name]
        if len(rest) == 2:
            return _page(list(reversed(revs)), q, "backupPlanRevisions")
        rev = next((r for r in revs if r["revisionId"] == rest[2]), None)
        if rev is None:
            raise _nf("BackupPlanRevision", "%s/revisions/%s" % (name, rest[2]))
        return rev
    if method == "GET":
        return dict(rec)
    if method == "PATCH":
        if body.get("etag") and body["etag"] != rec["etag"]:
            raise _E(409, "ABORTED", "The etag %s does not match the plan's current etag; re-read it and retry." % body["etag"])
        fields = _mask(q, PLAN_MASK, "BackupPlan", body)
        new = dict(rec)
        for f in fields & {"description", "labels"}:
            new[f] = body.get(f, "" if f == "description" else {})
        if "backupRules" in fields:
            _validate_rules(body.get("backupRules"), d["vaults"][rec["backupVault"]])
            new["backupRules"] = body["backupRules"]
        new["updateTime"] = _now_iso(now)
        new["etag"] = _uid(name, new["updateTime"])[:8]
        if not validate:
            rec.clear()
            rec.update(new)
            _plan_revise(d, rec, new["updateTime"])
            ids = {r["ruleId"] for r in rec["backupRules"]}
            for a in d["assocs"].values():      # associations follow the new rule set: kept rules keep their state, new rules start pending
                if a["backupPlan"] != name:
                    continue
                old = {c["ruleId"]: c for c in a["rulesConfigInfo"]}
                a["rulesConfigInfo"] = [old.get(i) or {"ruleId": i, "lastBackupState": "FIRST_BACKUP_PENDING"} for i in sorted(ids)]
                for k in [k for k in d["tick"] if k.startswith(a["name"] + "#") and k.split("#", 1)[1] not in ids]:
                    d["tick"].pop(k, None)
                for i in ids:
                    d["tick"].setdefault(a["name"] + "#" + i, now or time.time())
        return _wrap(p, l, "update", name, new, "BackupPlan")
    if method == "DELETE":
        users = [a for a in d["assocs"].values() if a["backupPlan"] == name]
        if users:
            raise _pre("BackupPlan %s is still used by %d association(s): %s" % (name, len(users), users[0]["name"]))
        if not validate:
            del d["plans"][name]
            d["revisions"].pop(name, None)
        return _wrap(p, l, "delete", name, {}, "OperationMetadata")
    raise _E(405, "UNIMPLEMENTED", "Method not allowed")


# ── associations, backups ────────────────────────────────────────────────────
def _res_ref(store, project, rtype, resource):
    """(zone, name, record) of the Compute instance / disk a plan association protects."""
    m = re.match(r"^(?:https://[^/]+/compute/[^/]+/)?projects/([^/]+)/zones/([^/]+)/(instances|disks)/([^/]+)$", resource or "")
    if not m:
        raise _bad("resource must be projects/{project}/zones/{zone}/%s/{name}." % ("instances" if rtype.endswith("Instance") else "disks"))
    if (m.group(3) == "instances") != rtype.endswith("Instance"):
        raise _bad("resource %s does not match the plan's resourceType %s." % (resource, rtype))
    full = "projects/%s/zones/%s/%s/%s" % (m.group(1), m.group(2), m.group(3), m.group(4))
    rec = (store.instances if m.group(3) == "instances" else store.disks).get(full)
    if rec is None:
        raise _nf("Resource", full)
    return m.group(1), m.group(2), m.group(4), rec


def _sql(store):
    sq = getattr(store, "_sql_store", None)
    if sq is None:
        raise _pre("Cloud SQL is not available to Backup and DR on this substrate.")
    return sq


def _csql():
    try:
        from core import gcp_cloudsql_core as c
    except ImportError:  # pragma: no cover - Pyodide flat layout
        import gcp_cloudsql_core as c  # type: ignore
    return c


def _sql_ref(store, resource):
    """(project, instance, record) of the Cloud SQL instance a plan association protects."""
    m = re.match(r"^(?://sqladmin\.googleapis\.com/)?projects/([^/]+)/instances/([^/]+)$", resource or "")
    if not m:
        raise _bad("resource must be projects/{project}/instances/{instance} for a Cloud SQL instance.")
    rec = _csql()._get_instance(_sql(store), m.group(1), m.group(2))
    if rec is None:
        raise _nf("Resource", "projects/%s/instances/%s" % (m.group(1), m.group(2)))
    if rec.get("masterInstanceName"):
        raise _pre("%s is a read replica; back up its primary instead." % m.group(2))
    return m.group(1), m.group(2), rec


def _short(s, n):
    return re.sub(r"[^a-z0-9-]", "", s.lower())[:n]


def _assocs(store, d, method, p, l, rest, q, body, now):
    if not rest or (len(rest) == 1 and rest[0].startswith(":")):
        if method == "POST":
            aid = q.get("backupPlanAssociationId") or ""
            if not ID_RE.match(aid):
                raise _bad("Invalid backupPlanAssociationId %r." % aid)
            name = "projects/%s/locations/%s/backupPlanAssociations/%s" % (p, l, aid)
            if name in d["assocs"]:
                raise _E(409, "ALREADY_EXISTS", "Resource %s already exists." % name)
            plan = d["plans"].get(body.get("backupPlan") or "")
            if plan is None:
                raise _nf("BackupPlan", body.get("backupPlan") or "")
            rt = body.get("resourceType") or plan["resourceType"]
            if rt != plan["resourceType"]:
                raise _bad("resourceType %s does not match the plan's %s." % (rt, plan["resourceType"]))
            if rt == SQL_TYPE:
                rp, rname, rrec = _sql_ref(store, body.get("resource"))
                if rrec.get("region") != l:
                    raise _bad("The resource is in %s but the association location is %s; they must be in the same region." % (rrec.get("region"), l))
                rfull = "projects/%s/instances/%s" % (rp, rname)
            else:
                rp, zone, rname, rrec = _res_ref(store, p, rt, body.get("resource"))
                if G._region_of(zone) != l and l != zone:
                    raise _bad("The resource is in %s but the association location is %s; they must be in the same region." % (G._region_of(zone), l))
                rfull = body["resource"].split("compute/v1/", 1)[-1] if "compute/v1/" in body["resource"] else body["resource"]
            vrec = d["vaults"].get(plan["backupVault"]) or {}
            if vrec.get("accessRestriction") == "WITHIN_PROJECT" and rp != plan["backupVault"].split("/")[1]:
                raise _pre("BackupVault %s has accessRestriction WITHIN_PROJECT: it only accepts resources of project %s, not %s." % (plan["backupVault"], plan["backupVault"].split("/")[1], rp))
            if any(a["resource"] == rfull for a in d["assocs"].values()):
                raise _E(409, "ALREADY_EXISTS", "%s is already protected by a backup plan; remove that association first." % rfull)
            vault = plan["backupVault"]
            dsname = "%s/dataSources/%s" % (vault, "ds-" + _short(rname, 40) + "-" + _uid(rfull)[:6])
            now_s = _now_iso(now)
            if dsname not in d["datasources"]:
                props = {"name": rname, "description": rrec.get("description", "")}
                if rt == SQL_TYPE:
                    props = {"name": "projects/%s/instances/%s" % (rp, rname), "databaseInstalledVersion": rrec.get("databaseVersion"),
                             "instanceCreateTime": rrec.get("createTime"), "instanceTier": (rrec.get("settings") or {}).get("tier")}
                elif rt.endswith("Instance"):
                    props.update({"machineType": G._last(rrec.get("machineType", "")), "totalDiskCount": str(len(rrec.get("disks", [])))})
                d["datasources"][dsname] = {"name": dsname, "state": "ACTIVE", "createTime": now_s, "updateTime": now_s, "_vault": vault,
                                            "dataSourceGcpResource": {"gcpResourcename": ("//sqladmin.googleapis.com/" if rt == SQL_TYPE else "//compute.googleapis.com/") + rfull, "location": l, "type": rt,
                                                                      ("cloudSqlInstanceDatasourceProperties" if rt == SQL_TYPE else "computeInstanceDatasourceProperties" if rt.endswith("Instance") else "diskDatasourceProperties"): props}}
            rec = {"name": name, "resourceType": rt, "resource": rfull, "backupPlan": plan["name"], "state": "ACTIVE", "createTime": now_s, "updateTime": now_s,
                   "dataSource": dsname, "rulesConfigInfo": [{"ruleId": r["ruleId"], "lastBackupState": "FIRST_BACKUP_PENDING"} for r in plan["backupRules"]]}
            d["assocs"][name] = rec
            for r in plan["backupRules"]:     # baseline per rule: nothing fires on create
                d["tick"].setdefault(name + "#" + r["ruleId"], now or time.time())
            return _wrap(p, l, "create", name, rec, "BackupPlanAssociation")
        if method == "GET":
            items = [dict(v) for n, v in sorted(d["assocs"].items()) if n.startswith("projects/%s/locations/%s/" % (p, l)) or l == "-"]
            return _page(_filter_order(items, q), q, "backupPlanAssociations")
        raise _E(405, "UNIMPLEMENTED", "Method not allowed")
    last, verb = rest[0], ""
    if ":" in last:
        last, verb = last.split(":", 1)
    name = "projects/%s/locations/%s/backupPlanAssociations/%s" % (p, l, last)
    rec = d["assocs"].get(name)
    if rec is None:
        raise _nf("BackupPlanAssociation", name)
    if verb == "triggerBackup" and method == "POST":
        plan = d["plans"][rec["backupPlan"]]
        rule = next((r for r in plan["backupRules"] if r["ruleId"] == body.get("ruleId")), None)
        if rule is None:
            raise _bad("ruleId %r is not a rule of plan %s." % (body.get("ruleId"), plan["name"]))
        b = _take_backup(store, d, rec, plan, rule, "ON_DEMAND", now)
        return _wrap(p, l, "triggerBackup", name, _backup_view(b), "Backup")
    if verb:
        raise _E(404, "NOT_FOUND", "Unknown method :%s" % verb)
    if method == "GET":
        return dict(rec)
    if method == "DELETE":
        del d["assocs"][name]
        for k in [k for k in d["tick"] if k.startswith(name + "#")]:
            d["tick"].pop(k, None)
        return _wrap(p, l, "delete", name, {}, "OperationMetadata")
    raise _E(405, "UNIMPLEMENTED", "Method not allowed")


def _take_backup(store, d, assoc, plan, rule, btype, now=None):
    """A real backup: one Compute snapshot per disk (or a real Cloud SQL backup run), recorded under the vault's data source."""
    if assoc["resourceType"] == SQL_TYPE:
        return _take_sql_backup(store, d, assoc, plan, rule, btype, now)
    rp = assoc["resource"].split("/")
    project, zone, kind, rname = rp[1], rp[3], rp[4], rp[5]
    vault = d["vaults"][plan["backupVault"]]
    d["seq"] += 1
    bid = "backup-%s-%04d" % (datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") if not now else datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y%m%d%H%M%S"), d["seq"])
    ds = d["datasources"][assoc["dataSource"]]
    if kind == "instances":
        inst = store.instances.get(assoc["resource"])
        if inst is None:
            raise _pre("Instance %s no longer exists." % assoc["resource"])
        disk_names = [G._last(x["source"]) for x in inst.get("disks", [])]
    else:
        disk_names = [rname]
    snaps, size, disks_meta = [], 0, []
    created_at = datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc)
    for i, dn in enumerate(disk_names):
        disk = store.disks.get("projects/%s/zones/%s/disks/%s" % (project, zone, dn))
        if disk is None:
            continue
        sname = ("bdr-%s-%d-%s" % (_short(dn, 20), d["seq"], created_at.strftime("%H%M%S")))[:63].rstrip("-")
        G.create_snapshot(store, project, zone, dn, {"name": sname, "labels": {"vyomi-backupdr": _short(vault["name"].rsplit("/", 1)[-1], 40)}})
        store.snapshots["projects/%s/global/snapshots/%s" % (project, sname)]["creationTimestamp"] = _iso(created_at)
        snaps.append(sname)
        size += int(store.snapshots["projects/%s/global/snapshots/%s" % (project, sname)].get("storageBytes") or 0)
        disks_meta.append({"name": dn, "boot": bool(next((x for x in (store.instances.get(assoc["resource"], {}).get("disks") or []) if G._last(x["source"]) == dn and x.get("boot")), None)),
                           "sizeGb": disk["sizeGb"], "type": G._last(disk["type"])})
    if not snaps:
        raise _pre("Nothing to back up: the resource has no readable disks.")
    ret = timedelta(days=rule["backupRetentionDays"])
    enforced = timedelta(seconds=_seconds(vault["backupMinimumEnforcedRetentionDuration"], "x"))
    name = "%s/backups/%s" % (ds["name"], bid)
    rec = {"name": name, "createTime": _iso(created_at), "updateTime": _iso(created_at), "labels": {}, "enforcedRetentionEndTime": _iso(created_at + enforced),
           "expireTime": _iso(created_at + ret), "consistencyTime": _iso(created_at), "etag": _uid(name)[:8], "state": "ACTIVE", "backupType": btype,
           "resourceSizeBytes": str(size), "gcpBackupPlanInfo": {"backupPlan": plan["name"], "backupPlanRuleId": rule["ruleId"]},
           "gcpResourcename": "//compute.googleapis.com/" + assoc["resource"],
           "_vault": vault["name"], "_ds": ds["name"], "_project": project, "_zone": zone, "_kind": kind, "_snapshots": snaps, "_disks": disks_meta,
           "_machineType": G._last((store.instances.get(assoc["resource"]) or {}).get("machineType", ""))}
    if kind == "instances":
        rec["computeInstanceBackupProperties"] = {"machineType": rec["_machineType"], "description": (store.instances.get(assoc["resource"]) or {}).get("description", "")}
    else:
        rec["diskBackupProperties"] = {"sizeGb": disks_meta[0]["sizeGb"], "type": disks_meta[0]["type"]}
    d["backups"][name] = rec
    for c in assoc["rulesConfigInfo"]:
        if c["ruleId"] == rule["ruleId"]:
            c["lastBackupState"] = "PASSED"
            c["lastSuccessfulBackupConsistencyTime"] = rec["consistencyTime"]
    assoc["updateTime"] = rec["createTime"]
    return rec


def _take_sql_backup(store, d, assoc, plan, rule, btype, now=None):
    """A real Cloud SQL backup: a backupRun through the Cloud SQL core (metadata + row data), then moved into the vault so it
    outlives the instance and is not visible as an instance backup run."""
    cs, sq = _csql(), _sql(store)
    project, inst = assoc["resource"].split("/")[1], assoc["resource"].split("/")[3]
    rec = cs._get_instance(sq, project, inst)
    if rec is None:
        raise _pre("Cloud SQL instance %s no longer exists." % assoc["resource"])
    vault = d["vaults"][plan["backupVault"]]
    d["seq"] += 1
    created_at = datetime.fromtimestamp(now, tz=timezone.utc) if now else datetime.now(timezone.utc)
    bid = "backup-%s-%04d" % (created_at.strftime("%Y%m%d%H%M%S"), d["seq"])
    r = cs._insert_backup(sq, project, inst, {"description": "Backup and DR %s backup (vault %s)" % (btype.lower(), vault["name"].rsplit("/", 1)[-1])})
    out = json.loads(r.body)
    if r.status >= 300:
        raise _pre((out.get("error") or {}).get("message", "Cloud SQL backup failed."))
    key = cs._backup_key(project, inst, out["id"])
    snap = json.loads(json.dumps(sq.get_snapshot(key)))
    sq.snapshots.pop(key, None)
    sq.persist()
    size = len((snap.get("dataScript") or "").encode()) or len(json.dumps(snap.get("snapshot") or {}))
    ds = d["datasources"][assoc["dataSource"]]
    ret = timedelta(days=rule["backupRetentionDays"])
    enforced = timedelta(seconds=_seconds(vault["backupMinimumEnforcedRetentionDuration"], "x"))
    name = "%s/backups/%s" % (ds["name"], bid)
    d["sqlbackups"][name] = {"snapshot": snap, "region": rec.get("region"), "settings": json.loads(json.dumps(rec.get("settings") or {})),
                             "databaseVersion": rec.get("databaseVersion")}
    brec = {"name": name, "createTime": _iso(created_at), "updateTime": _iso(created_at), "labels": {}, "enforcedRetentionEndTime": _iso(created_at + enforced),
            "expireTime": _iso(created_at + ret), "consistencyTime": _iso(created_at), "etag": _uid(name)[:8], "state": "ACTIVE", "backupType": btype,
            "resourceSizeBytes": str(size), "gcpBackupPlanInfo": {"backupPlan": plan["name"], "backupPlanRuleId": rule["ruleId"]},
            "gcpResourcename": "//sqladmin.googleapis.com/" + assoc["resource"],
            "cloudSqlInstanceBackupProperties": {"databaseInstalledVersion": rec.get("databaseVersion"), "finalBackup": False,
                                                 "sourceInstance": assoc["resource"], "instanceTier": (rec.get("settings") or {}).get("tier")},
            "_vault": vault["name"], "_ds": ds["name"], "_project": project, "_zone": rec.get("region"), "_kind": "sql", "_snapshots": [], "_disks": [],
            "_machineType": ""}
    d["backups"][name] = brec
    for c in assoc["rulesConfigInfo"]:
        if c["ruleId"] == rule["ruleId"]:
            c["lastBackupState"] = "PASSED"
            c["lastSuccessfulBackupConsistencyTime"] = brec["consistencyTime"]
    assoc["updateTime"] = brec["createTime"]
    return brec


def _restore_sql(store, d, p, l, b, body, now):
    """Restore a Cloud SQL backup: onto an existing instance (restoreBackup semantics: databases, users and rows are replaced) or,
    when the named instance does not exist, into a NEW instance created with the source's engine, region and settings."""
    cs, sq = _csql(), _sql(store)
    project = b["_project"]
    held = d["sqlbackups"].get(b["name"])
    if held is None:
        raise _pre("The backup's data is no longer available.")
    props = body.get("cloudSqlInstanceRestoreProperties") or {}
    src = b["cloudSqlInstanceBackupProperties"]["sourceInstance"].split("/")[-1]
    target = props.get("name") or src
    tenv = body.get("cloudSqlInstanceTargetEnvironment") or {}
    if tenv.get("project") and tenv["project"] != project:
        raise _pre("Restoring a Cloud SQL backup into another project is not supported in this simulator.")
    existing = cs._get_instance(sq, project, target)
    if existing is None:
        settings = json.loads(json.dumps(held["settings"]))
        if props.get("tier"):
            settings["tier"] = props["tier"]
        r = cs._insert_instance(sq, project, {"name": target, "databaseVersion": held["databaseVersion"], "region": held["region"], "settings": settings})
        if r.status >= 300:
            raise _bad((json.loads(r.body).get("error") or {}).get("message", "Cannot create the restore target."))
    else:
        fam = lambda v: str(v or "").split("_")[0]
        if fam(existing.get("databaseVersion")) != fam(held["databaseVersion"]):
            raise _pre("The backup is from a %s instance and cannot be restored onto a %s instance." % (fam(held["databaseVersion"]), fam(existing.get("databaseVersion"))))
    key = cs._backup_key(project, target, held["snapshot"]["id"])
    sq.put_snapshot(key, held["snapshot"])
    try:
        r = cs._restore_backup(sq, project, target, {"restoreBackupContext": {"backupRunId": held["snapshot"]["id"]}})
    finally:
        sq.snapshots.pop(key, None)
    if r.status >= 300:
        raise _E(r.status, (json.loads(r.body).get("error") or {}).get("status", "INTERNAL"), (json.loads(r.body).get("error") or {}).get("message", "Restore failed."))
    region = (cs._get_instance(sq, project, target) or {}).get("region")
    return _wrap(p, l, "restore", b["name"], {"targetResource": {"gcpResource": {"gcpResourcename": "//sqladmin.googleapis.com/projects/%s/instances/%s" % (project, target),
                                                                                   "location": region, "type": SQL_TYPE}}}, "RestoreBackupResponse")


def _restore(store, d, p, l, b, body, now):
    if b["_kind"] == "sql":
        return _restore_sql(store, d, p, l, b, body, now)
    """Restore creates NEW disks from the backup's snapshots (and a new instance for an instance backup)."""
    project = b["_project"]
    if b["_kind"] == "disks":
        env = body.get("diskTargetEnvironment") or {}
        props = body.get("diskRestoreProperties") or {}
        name, zone = props.get("name") or "", env.get("zone") or b["_zone"]
        if not name:
            raise _bad("diskRestoreProperties.name is required.")
        G.insert_disk(store, project, zone, {"name": name, "sizeGb": b["_disks"][0]["sizeGb"], "type": b["_disks"][0]["type"],
                                             "sourceSnapshot": "projects/%s/global/snapshots/%s" % (project, b["_snapshots"][0]),
                                             "labels": {"vyomi-restored-from": "backupdr"}})
        return _wrap(p, l, "restore", b["name"], {"disks": ["projects/%s/zones/%s/disks/%s" % (project, zone, name)]}, "RestoreBackupResponse")
    env = body.get("computeInstanceTargetEnvironment") or {}
    props = body.get("computeInstanceRestoreProperties") or {}
    name, zone = props.get("name") or "", env.get("zone") or b["_zone"]
    if not name:
        raise _bad("computeInstanceRestoreProperties.name is required.")
    if "projects/%s/zones/%s/instances/%s" % (project, zone, name) in store.instances:
        raise _E(409, "ALREADY_EXISTS", "Instance %s already exists; restore creates a new instance." % name)
    disks_in = []
    for i, (sn, meta) in enumerate(zip(b["_snapshots"], b["_disks"])):
        dname = "%s-%s" % (name, _short(meta["name"], 30)) if i else name
        G.insert_disk(store, project, zone, {"name": dname, "sizeGb": meta["sizeGb"], "type": meta["type"],
                                             "sourceSnapshot": "projects/%s/global/snapshots/%s" % (project, sn), "labels": {"vyomi-restored-from": "backupdr"}})
        disks_in.append({"source": "projects/%s/zones/%s/disks/%s" % (project, zone, dname), "boot": meta["boot"] or i == 0, "autoDelete": True})
    G.insert_instance(store, project, zone, {"name": name, "machineType": props.get("machineType") or b["_machineType"] or "e2-medium", "disks": disks_in})
    return _wrap(p, l, "restore", b["name"], {"instance": "projects/%s/zones/%s/instances/%s" % (project, zone, name)}, "RestoreBackupResponse")


# ── scheduler ────────────────────────────────────────────────────────────────
def tick(store, now=None):
    """Fire due plan rules (one run per rule per tick, missed fires coalesce) and expire old backups."""
    d = _x(store)
    if not d["assocs"] and not d["backups"]:
        return 0
    now = time.time() if now is None else now
    tk = SC.Ticker(d["tick"])
    ran = 0
    for aname, a in list(d["assocs"].items()):
        plan = d["plans"].get(a["backupPlan"])
        if plan is None:
            continue
        if a["resourceType"] == SQL_TYPE:
            sq = getattr(store, "_sql_store", None)
            if sq is None or _csql()._get_instance(sq, a["resource"].split("/")[1], a["resource"].split("/")[3]) is None:
                continue
        elif a["resource"] not in (store.instances if a["resource"].split("/")[4] == "instances" else store.disks):
            continue
        for rule in plan["backupRules"]:
            key = aname + "#" + rule["ruleId"]
            if tk.due(key, _spec(rule, now), now) and _day_ok(rule, now):
                try:
                    _take_backup(store, d, a, plan, rule, "SCHEDULED", now)
                    ran += 1
                except _E:
                    for c in a["rulesConfigInfo"]:
                        if c["ruleId"] == rule["ruleId"]:
                            c["lastBackupState"] = "FAILED"
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    for b in list(d["backups"].values()):
        if _parse(b["expireTime"]) <= now_dt and _parse(b["enforcedRetentionEndTime"]) <= now_dt:
            _drop_backup(store, d, b, enforce=False)
    return ran


_SEG = {"backupVaults": _vaults, "backupPlans": _plans, "backupPlanAssociations": _assocs}


def dispatch(store, method, path, query=None, headers=None, body=b"", now=None):
    query, method = dict(query or {}), method.upper()
    try:
        payload = json.loads(body.decode("utf-8")) if body else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        return Resp(400, {"error": {"code": 400, "message": "Invalid JSON payload received.", "status": "INVALID_ARGUMENT"}})
    segs = path.split("?", 1)[0].strip("/").split("/")
    try:
        if len(segs) < 6 or segs[0] != "v1" or segs[1] != "projects" or segs[3] != "locations":
            raise _E(404, "NOT_FOUND", "Unknown path: %s" % path)
        project, loc, kind, rest = segs[2], segs[4], segs[5], segs[6:]
        if ":" in kind:     # collection-level verb, e.g. backupPlanAssociations:fetchForResourceType
            kind, verb = kind.split(":", 1)
            rest = [":" + verb] + rest
        fn = _SEG.get(kind)
        if fn is None:
            raise _E(404, "NOT_FOUND", "%s is not simulated by Vyomi Backup and DR." % kind)
        d = _x(store)
        tick(store, now)
        out = fn(store, d, method, project, loc, rest, query, payload, now)
        if method != "GET" and hasattr(store, "persist"):
            try:
                store.persist()
            except Exception:
                pass
        return Resp(200, out)
    except G._E as e:       # surfaced from the Compute core (snapshot / disk / instance create)
        return Resp(e.status, {"error": {"code": e.status, "message": e.message, "status": e.gcp_status}})
    except _E as e:
        return Resp(e.status, {"error": {"code": e.status, "message": e.message, "status": e.gcp_status}})
