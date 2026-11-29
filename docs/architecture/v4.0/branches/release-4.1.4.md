# release-4.1.4

Cut from `origin/v4-on-main` (7e5a6777a) plus v4/nano-sqs-detail-url (0956ff38d).

## Open issues
- The SQS console fix is verified in a local Chromium run only; the reporter's session was not reproduced.
- Other console pages that display a URL stored at creation were not audited.
- `nano-cli` `gcp-container` tier failure may recur in Release checks; the `[tier-probe]` line reports the cause.
