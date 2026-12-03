# v4/cost-explorer-home

Owner: <session / person> - Started: 2026-12-03 - Base: origin/v4-on-main (1f9b96314) - Status: in progress

## Purpose
Console Home cost surfaces on all three clouds now read the live cost engines instead of showing a hardcoded $0 / "not simulated".

## Architecture
AWS Home "Cost and usage" widget calls GetCostAndUsage + GetCostForecast (core/ce_core.py). GCP Home gets a "Cost (estimated)" card from the billing/total_cost metric. Azure Home Cost Management tool shows the month-to-date total from the cost query. Files: consoles/src/{aws,gcp,azure}/pages/Home.jsx; wasm/v4 rebuilt.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Reuse existing Cost Explorer endpoints | New backend | Engines already exist; the tiles were just unwired |

## Open issues
- [ ] Metering only covers EC2/EBS/RDS (AWS) and VMs/DBs/storage elsewhere: S3, Lambda, DynamoDB, SQS add $0 (owner: owner)
- [ ] Not verified in a browser against a running stack (owner: owner)

## Testing
<what was run, where (Nano on :8099 / headless Docker), and the result; what was NOT run>
