# v4/nano-sqs-detail-url

**Report (owner, 3rd time):** a queue created in the Nano console still shows `https://sqs.us-east-1.amazonaws.com/123456789012/MyQueue` on its detail page.

**Cause found in code:** 4.1.2/4.1.3 fixed the URL the wire hands out when a queue is CREATED, but `wasm/providers/aws_core_adapter.py` showed the console's queue list and detail pages from `q["queue_url"]`, the string persisted at creation. Any queue whose creation did not carry the simulator origin kept the real-AWS URL for good, and the display never re-derived it.

**Fix:** `_live_queue_url(q)` builds the displayed URL from the current request origin (else the local relay `http://127.0.0.1:8090`) plus the account id from the queue ARN and the name. Used by the list row and the detail view only; dispatch still uses the stored URL, which resolves by queue name.

**Verified:** helper unit check (stale amazonaws URL, no origin / relay / tunnel origin gives the relay / relay / tunnel URL); real Nano console in Chromium: a created queue's detail page shows `http://127.0.0.1:8090/123456789012/<name>`, no amazonaws.com (new suite `nano-ui-aws-sqs-console-url`); `nano-endpoint-origin` 6/6.
**Not verified:** (1) the reported browser session itself (the live portal is login-gated, I could not load it); (2) why that queue had the old URL when created. (3) The LIST page URL: the list table has no URL column, so the list check found nothing to read; only the detail page was asserted. (4) Other persisted URLs in the other services were audited on the wire only, not their console pages.
**Ships with:** a new release (4.1.4) plus a portal sync; 4.1.3 does not contain it.
