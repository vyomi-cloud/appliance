# v4/plugin-bump-4.3.3

Owner: Claude session - Started: 2026-12-01 - Base: origin/v4-on-main (87f3d31df) - Status: ready

## Purpose
CI "Tunnel + MCP checks" failed on the v4.1.5 release branch: plugin content changed but the version did not (vyomi-cloud 4.3.2), so installed copies would never update. Bumps the Claude plugins to 4.3.3. No appliance release: the appliance stays v4.1.5.

## Architecture
`integrations/claude-plugins`: marketplace metadata.version, the `vyomi` and `vyomi-cloud` entries in `.claude-plugin/marketplace.json`, and each plugin's four manifests (`plugin.json`, `.claude-plugin`, `.codex-plugin`, `.cursor-plugin`). `scripts/sync_claude_plugins.py` requires marketplace and all plugins to share one version, so `vyomi` moves with `vyomi-cloud` although its content is unchanged.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Bump both plugins and the marketplace to 4.3.3 | Bump only vyomi-cloud | The sync script rejects manifests that disagree (reproduced locally) |
| Plain trunk commit, no new tag | Cut appliance v4.1.6 | The appliance version is unrelated to the plugin version; v4.1.5 stays |

## Open issues
- [ ] The v4.1.5 tag (87f3d31df) predates this commit; it does not include the bump.
