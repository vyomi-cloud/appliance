# Security capture tools

Read-only crawls of the real AWS, GCP and Azure consoles for the security backlog (design paper, section 13). You sign in; the tools never click Create or Delete and mask account IDs, emails and GUIDs. Login sessions live in `~/.vyomi-capture/` (outside the repo). Output goes to `~/Applications/simulator/console-captures/<cloud>/live` (private repo), resumable.

    ONLY=securityhub,guardduty,... node tools/security-captures/capture-aws-security.mjs
    CLOUD=gcp   SECURITY=1 GCP_PROJECT=<project> node tools/security-captures/capture-cloud-security.mjs
    CLOUD=azure SECURITY=1 node tools/security-captures/capture-cloud-security.mjs

Page lists for GCP and Azure are in `capture-cloud-security.mjs` (`SEC`); the URLs are unverified.
