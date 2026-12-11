#!/bin/sh
# Repeatable security-layer integration (docs/architecture/v4.0/branches/security-integration.md).
# Run from the v4/security-integration worktree (created with scripts/v4-session-start.sh security-integration).
#   scripts/security_integration_merge.sh [--no-regen]
# Merges the source branches one at a time (merge, not rebase), resolves conflicts with scripts/security_integration_resolve.py
# (hand-written files: union of both sides; generated files: take ours, then regenerate), regenerates outputs, runs gen_mcp_matrix --check.
# Re-running after the sources gained commits just merges the new commits (already-merged branches are "Already up to date").
# It commits merges but never pushes; push with: git push origin v4/security-integration
set -e
cd "$(git rev-parse --show-toplevel)"
[ "$(git rev-parse --abbrev-ref HEAD)" = "v4/security-integration" ] || { echo "run on v4/security-integration"; exit 2; }
git diff --quiet && git diff --cached --quiet || { echo "working tree not clean"; exit 2; }
git fetch -q origin
BRANCHES="diff-harness aws-config aws-acm-shield aws-data-governance aws-extras aws-waf-ir gcp-behavior azure-behavior gcp-azure-data azure-purview layer"
for b in $BRANCHES; do
  echo "##### merge origin/v4/security-$b"
  git merge --no-ff --no-edit "origin/v4/security-$b" || true
  if git status --short | grep -qE '^(UU|AA|DU|UD|AU|UA)'; then
    python3 scripts/security_integration_resolve.py || { echo "UNRESOLVED conflicts above: fix by hand, git add, git commit --no-edit, then re-run"; exit 1; }
    git commit -q --no-edit
  fi
done
python3 scripts/security_integration_resolve.py --sync-lists
[ "$1" = "--no-regen" ] && exit 0
# consoles/node_modules: symlink from any worktree that has it (never commit the symlink; it is git-ignored)
[ -e consoles/node_modules ] || { n=$(ls -d ../appliance*/consoles/node_modules 2>/dev/null | head -1); [ -n "$n" ] && ln -s "../../$n" consoles/node_modules; }
python3 wasm/build_cores.py
for g in gen_iam_catalog gen_iam_coverage gen_service_inventory gen_tier_pills gen_nano_usage_routes; do python3 scripts/$g.py; done
python3 scripts/gen_mcp_matrix.py
(cd consoles && node build.mjs)
python3 wasm/build_cores.py
python3 scripts/gen_mcp_matrix.py --check
echo "regenerated. Review 'git status', then: git add <explicit paths>; git commit -m 'regenerate outputs after security merges'"
