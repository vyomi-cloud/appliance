# Upstream watch — AWS / GCP / Azure changes

Hourly diff of the real clouds for the services Vyomi simulates. Actionable changes are filed as [`upstream-drift` issues](https://github.com/vyomi-cloud/appliance/issues?q=label%3Aupstream-drift) and worked by the conformance agent. Every run: [log.md](log.md).

### Upstream watch — 2026-12-17T07:53:01+00:00

Tracking 4428 AWS + GCP operations, 18 Azure spec areas, 53 SDK/CLI packages and 3 lifecycle feeds.

**2 change(s), 0 actionable.**
- · `spec-commit` Azure eventgrid: [EventGrid] Add C# clientName customizations for namespace autoscale and IP address types (#48977) ([link](https://github.com/Azure/azure-rest-api-specs/commit/cb7e9e25430e279b3c5fae808ebfccae8e41ca94))
- · `spec-commit` Azure web: [Microsoft.Web] Fix C# client.tsp naming and compatibility for AppService 1.6.0 (#48846) ([link](https://github.com/Azure/azure-rest-api-specs/commit/f986471ee1c7b90b4a0f894b6f721e78b693fb0b))

Sources that failed this run (1): maven/com.azure.resourcemanager:azure-resourcemanager-dns: The read operation timed out

Filed 0 backlog issue(s) labelled `upstream-drift`; 0 pending.
