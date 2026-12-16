# v4/public-pages-refresh

Owner: AI session - Started: 2026-12-15 - Base: origin/v4-on-main (efc2849af) - Status: for owner review

## Purpose
Bring the GitHub README and the Docker Hub page up to date (they described v3.0.47 and offline packages) with the new positioning.

## Architecture
`README.md`, `docs/DOCKERHUB.md` (published by docker-publish.yml on release) and the short description in that workflow.

## Design decisions
| Decision | Alternatives rejected | Why |
|---|---|---|
| Only claim what was run | listing all services | on the Free tier the 4.1.5 image refused DynamoDB (tier) and a GCS request |
| Release history left to CHANGELOG | keep it in the README | too long |

## Open issues
- [ ] The tier error message links to cloudlearn.io, the old brand.
- [ ] `main` is at v4.1.0 code while the image is 4.1.5.

## Testing
One container of vyomi/appliance:4.1.5: healthz, S3 create/upload/list, SQS create queue, Secrets Manager create.
