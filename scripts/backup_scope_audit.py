#!/usr/bin/env python3
"""Backup / DR / data-protection scope audit (docs/architecture/v4.0/branches/native-backup-sim-scope.md, phase P0).

Re-runnable evidence for the scope document. Two parts, both read-only:

  A. capability audit   every record in core/capabilities/{aws,gcp,azure}/*.json whose key or title matches the backup /
                        DR vocabulary (pass 1) or the wider protection-adjacent vocabulary (pass 2), with its Nano / offline level.
  B. existence probes   for each feature the scope document marks absent or partial, search the code (core, providers, routes,
                        consoles/src, services) for the native API surface. A probe is EXPECTED to find nothing for an absent
                        feature; `--check` fails when that changes (a feature landed, update the document) or when a feature the
                        document marks present disappears.

Usage (from the repo root):
    python3 scripts/backup_scope_audit.py            # markdown report on stdout
    python3 scripts/backup_scope_audit.py --json     # machine-readable
    python3 scripts/backup_scope_audit.py --check    # exit 1 when a probe no longer matches the documented expectation
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PASS1 = re.compile(r"backup|snapshot|restore|recover|pitr|point.in.time|replicat|versioning|soft.?delete|retention|disaster|"
                   r"object.?lock|lifecycle.?polic|immutab", re.I)
PASS2 = re.compile(r"failover|geo|migrat|mgn|multi-?az|cross-?region|continuous|durab|redundan|archive|export|import|clone|"
                   r"copy|replica|availability", re.I)
CODE_DIRS = ("core", "providers", "routes", "consoles/src", "services")
SKIP = re.compile(r"(^|/)(iam_catalog|capabilities|node_modules|__pycache__)(/|$)|mcp_|\.json$|\.md$|\.gz$")

# (id, cloud, what, regex, expectation, ignore-files regex, note)
#   expectation "absent"  -> no file may match outside `ignore`
#   expectation "present" -> at least one file must match
PROBES = [
    ("aws-drs", "aws", "Elastic Disaster Recovery (drs)", r"elasticdisasterrecovery|drs\.amazonaws|\"drs\"", "absent", r"$^",
     "no DRS service; AWS Application Migration Service (mgn) exists with the same source-server model"),
    ("aws-mgn", "aws", "Application Migration Service (mgn)", r"mgn_core|service `mgn`", "present", r"$^",
     "records-only replication; cutover launches a real EC2 instance from a synthetic AMI"),
    ("aws-efs", "aws", "Amazon EFS file systems", r"elasticfilesystem\.amazonaws|\"elasticfilesystem\"|DescribeMountTargets", "absent",
     r"iam_engine|backup_vaults_core|lambda_core|s3files_core|FileSystemPages|filesApi|FunctionDetail|Sweep|vpc_encryption_core",
     "only an EFS ARN regex (Lambda access point) and AWS Backup's 'not simulated' message mention EFS"),
    ("aws-aurora", "aws", "Aurora DB clusters + cluster snapshots (rds_gap_core)", r"op_CreateDBCluster|op_RestoreDBClusterToPointInTime", "present", r"$^",
     "modelled; AWS Backup still rejects cluster ARNs with a stale 'RDS models DB instances only' message (backup_vaults_core._unsupported)"),
    ("aws-rds-pitr-timetravel", "aws", "RDS PITR that honours RestoreTime (time travel)", r"restore_time|RestoreTime.{0,80}(wal|replay|log)", "absent",
     r"$^", "op_RestoreDBInstanceToPointInTime clones the source's CURRENT state and ignores RestoreTime beyond validation"),
    ("aws-redshift-snapshots", "aws", "Redshift cluster snapshots", r"CreateClusterSnapshot|RestoreFromClusterSnapshot|DescribeClusterSnapshots",
     "absent", r"iam_engine", "Redshift is cluster + Data API only; snapshot actions appear only in IAM action tables"),
    ("gcp-bigtable", "gcp", "Cloud Bigtable", r"bigtableadmin|bigtable\.googleapis", "absent", r"$^", "service not simulated"),
    ("gcp-spanner", "gcp", "Cloud Spanner", r"spanner\.googleapis|spanner\.admin", "absent", r"$^", "service not simulated"),
    ("gcp-alloydb", "gcp", "AlloyDB", r"alloydb", "absent", r"$^", "service not simulated"),
    ("gcp-filestore", "gcp", "Filestore", r"file\.googleapis|filestore", "absent", r"$^", "service not simulated"),
    ("azure-dp-blob-disk-pg", "azure", "Backup vault datasources: blobs / disks / PostgreSQL",
     r"datasourceType.{0,40}(Microsoft\.Storage|Microsoft\.Compute/disks|OssDB|DBforPostgreSQL)", "absent", r"$^",
     "azure_dpbackup_core protects AKS only and rejects any other datasourceType"),
    ("azure-disks", "azure", "Managed disks (Microsoft.Compute/disks)", r"azure_disks_core", "present", r"$^",
     "real ARM resources; disk blocks are not modelled"),
    ("azure-vm-restore-points", "azure", "VM restore points (Microsoft.Compute/restorePointCollections)", r"restorePointCollections", "present", r"$^",
     "real ARM resources in azure_arm_ext_core; the 'Backup as a snapshot' blade creates/lists/deletes them"),
    ("azure-disk-snapshots", "azure", "Managed-disk snapshot resource (Microsoft.Compute/snapshots)", r"microsoft\.compute/snapshots", "absent",
     r"azure_disks_core", "referenced only as a disk copy source; no snapshot resource handler"),
    ("azure-pg-mysql-flex", "azure", "PostgreSQL / MySQL flexible servers",
     r"DBforPostgreSQL/flexibleServers|DBforMySQL/flexibleServers", "absent", r"azure_cfgext_core|Networking|azure_tf_core|azure_arm_ext_core",
     "named only in the subnet-delegation service list; no resource model"),
]


def code_files():
    for d in CODE_DIRS:
        for base, _dirs, files in os.walk(os.path.join(ROOT, d)):
            for f in files:
                if not f.endswith((".py", ".js", ".jsx", ".mjs", ".ts", ".tsx")):
                    continue
                rel = os.path.relpath(os.path.join(base, f), ROOT)
                if not SKIP.search(rel):
                    yield rel


def capability_rows():
    rows = []
    for cloud in ("aws", "gcp", "azure"):
        for f in sorted(glob.glob(os.path.join(ROOT, "core", "capabilities", cloud, "*.json"))):
            try:
                d = json.load(open(f))
            except Exception:
                continue
            for k, v in d.items():
                if not isinstance(v, dict) or k.startswith("$"):
                    continue
                t = v.get("title", "")
                p = 1 if (PASS1.search(k) or PASS1.search(t)) else 2 if (PASS2.search(k) or PASS2.search(t)) else 0
                if not p:
                    continue
                lv = v.get("level") or {}
                lim = v.get("limitations") or [""]
                rows.append({"pass": p, "cloud": cloud, "file": os.path.basename(f)[:-5], "id": k, "title": t, "tier": v.get("tier", ""),
                             "nano": lv.get("nano", "?") if isinstance(lv, dict) else lv,
                             "offline": lv.get("offline", "?") if isinstance(lv, dict) else lv,
                             "limit": (lim[0] if isinstance(lim, list) else str(lim))[:160]})
    return rows


def run_probes(files):
    cache = {}
    out = []
    for pid, cloud, what, rx, expect, ignore, note in PROBES:
        r, ig = re.compile(rx, re.I), re.compile(ignore)
        hits = []
        for rel in files:
            if ig.search(rel):
                continue
            if rel not in cache:
                try:
                    cache[rel] = open(os.path.join(ROOT, rel), errors="ignore").read()
                except Exception:
                    cache[rel] = ""
            if r.search(cache[rel]):
                hits.append(rel)
        ok = (not hits) if expect == "absent" else bool(hits)
        out.append({"id": pid, "cloud": cloud, "what": what, "expect": expect, "hits": hits[:5], "n": len(hits), "ok": ok, "note": note})
    return out


def main(argv):
    files = list(code_files())
    caps, probes = capability_rows(), run_probes(files)
    if "--json" in argv:
        print(json.dumps({"capabilities": caps, "probes": probes}, indent=1))
    else:
        print(f"# Backup scope audit\n\nCapability records matched: pass 1 = {sum(c['pass'] == 1 for c in caps)}, "
              f"pass 2 (adjacent) = {sum(c['pass'] == 2 for c in caps)}\n")
        print("## Existence probes\n\n| Probe | Cloud | Expect | Found | Result | Evidence / note |\n|---|---|---|---|---|---|")
        for p in probes:
            ev = (", ".join(p["hits"][:3]) or "-") + " - " + p["note"]
            print(f"| {p['what']} | {p['cloud']} | {p['expect']} | {p['n']} | {'ok' if p['ok'] else 'CHANGED'} | {ev} |")
        print("\n## Capability records (pass 1: backup/DR vocabulary)\n\n| Cloud | File | Id | Nano / offline | Tier | Title |\n|---|---|---|---|---|---|")
        for c in caps:
            if c["pass"] == 1:
                print(f"| {c['cloud']} | {c['file']} | {c['id']} | {c['nano']} / {c['offline']} | {c['tier'] or '-'} | {c['title'][:80]} |")
        print("\n## Protection-adjacent records (pass 2)\n\n| Cloud | File | Id | Nano / offline | Title |\n|---|---|---|---|---|")
        for c in caps:
            if c["pass"] == 2:
                print(f"| {c['cloud']} | {c['file']} | {c['id']} | {c['nano']} / {c['offline']} | {c['title'][:80]} |")
    if "--check" in argv:
        bad = [p for p in probes if not p["ok"]]
        for p in bad:
            print(f"CHANGED: {p['what']} expected {p['expect']}, found {p['n']} file(s): {p['hits'][:3]}", file=sys.stderr)
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
