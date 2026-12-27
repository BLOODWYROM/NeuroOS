# Phase 3 — live browser and research

**Later implementation:** see [release readiness](release-readiness.md) for hosted authentication, additional provider integrations, parallel workers, manual browser control, PDF/Office reading and current remaining release gates.

## Enable actual public research

Start a local model worker with:

```bash
python -m neuroos worker --model YOUR_LOCAL_MODEL --research
```

Check **Allow public web research** for the objective in the Work composer.
The model cannot use public network tools unless both the operator and objective
enable them. `web_open` reads real public HTTPS text/HTML; `wiki_search` searches
English Wikipedia only without an API credential. For general web search, set
`NEUROOS_BRAVE_API_KEY` in the worker environment and restart the worker.
Obtain the key from your own Brave Search account; no token is placed in prompts,
the job database, or tool arguments. `web_search` is absent without the key.
The fixed search endpoint is the Brave public web search API. Search snippets are
only discovery; a final research answer must open sources and present citations.

The source store preserves actual canonical HTTPS URL, title, captured text,
retrieval time, method, content hash and source ID. `web_read` obtains further
ranges. A research answer supplies citations referencing observed source IDs,
a concrete claim and a short exact excerpt. The runtime verifies hashes, IDs
and literal quotations against observed source ranges. The UI displays the actual
source URL and evidence. It rejects made-up identifiers and quotations, but this
is not independent semantic fact checking; the model can still misinterpret a
source or cite low-quality material. Review sources for credibility and recency.
Passive public PDF text extraction is supported when document dependencies are installed. Paywall bypass, user-account scraping and authenticated web actions are not implemented.

## Live isolated Chromium

Provision a *trusted locally installed* Linux image with Python, Playwright,
Chromium and a functioning Chromium sandbox, plus `/bin/sh` and coreutils
`timeout`. Enable the browser with its immutable locally installed repository digest:

```bash
BROWSER_IMAGE=$(docker image inspect --format '{{index .RepoDigests 0}}' your-browser-image)
python -m neuroos worker --model YOUR_LOCAL_MODEL --research --live-browser-image "$BROWSER_IMAGE"
```

The existing `--docker-socket` selects an explicit local Unix socket. The worker
refuses to start an unavailable image or daemon. Chromium sandbox failures are
reported; do not disable the browser sandbox as a workaround.

The browser has a real page context and persistent DOM element handles for
the current session. It supports public HTTPS navigation, DOM observation,
screenshots, scrolling, exact-observation clicks and nonsensitive text field
fills. Clicking/filling requires an exact per-action user checkpoint even if
ordinary file approvals are disabled. Password/file/submit controls and form
clicks are rejected. No login, credentials, purchase, payment, upload,
download, form submission, arbitrary JS/evaluate, POST, WebSocket, remote
desktop, continuous video or user takeover is implemented.

The UI shows the latest actual 1280×800 screenshot, public URL, task activity
and preserved source citations. This is snapshot-based visual feedback, not
continuous real-time video. The agent sees DOM candidates/text, not vision
reasoning over screenshot pixels in this phase.

### Network boundary

The browser process runs in the same restricted OCI policy as Phase 2 with
network mode **none**, no host mounts, non-root UID, dropped capabilities,
read-only image, limited temp filesystems, memory/PID/CPU limits, immutable
image and bounded lifetime. Only a trusted bundled RPC program communicates
with the local worker through stdin/stdout. Every accepted Chromium GET
request is relayed through the public HTTPS reader, not directly to the
network. The relay discards page-provided headers/cookies/auth, rejects
non-HTTPS, non-443, userinfo, IP literals, local domains, mixed private/public
DNS answers, multicast/reserved IPs and unsafe redirects. It connects to
the checked numerical IP while verifying TLS for the original hostname.
No ambient HTTP proxy is trusted. Response types, bytes, request counts and
source counts are bounded; media, downloads, non-GET requests and credentials
are blocked. The quota is persisted per objective.

The relay intentionally breaks some authenticated, dynamic, CORS-dependent
or compressed sites. It is not a general egress proxy and allows only public
read-oriented browsing; external GET endpoints may still cause effects, so
review approved actions. Do not attach sensitive data or credentials. The
container boundary has the limitations documented in Phase 2. Browser/image
compatibility must be tested on the operator's host. No untrusted host
browser fallback exists.

The local worker manages one browser session at a time, keyed to its owning
objective. It retains session handles across an approval pause if still
alive; idle/expired/interrupted or displaced sessions are closed or require
fresh navigation. Click/type/scroll operations require the exact observed
element or snapshot ID; uncertain dispatch closes the session. Names are
recorded in a durable cleanup registry for recovery.

## Tests

The research and citation paths are tested with deterministic HTTP/provider
fixtures, real extraction/source files, DNS/URL policy tests, persistent quota
and citation validation. Real external provider calls, target model inference,
OCI Chromium rendering and live public browsing were not available for local
testing. Credentials and a compatible Docker browser image are required.

For Docker containerd image stores, prefer a trusted, already pulled repository digest (`repository@sha256:…`). Local image IDs are accepted when the daemon resolves them; mutable tags are never accepted. For custom builds, publish to your controlled registry and pull by digest before enabling the worker.

Chromium's namespace sandbox uses the chroot syscall in its newly created user namespace. If using the reviewed Playwright deny-default profile with all container capabilities dropped, derive a profile with `python deployment/browser-seccomp.py reviewed-playwright-seccomp.json browser-seccomp.json`, review the resulting policy, and pass its absolute path with `--browser-seccomp`. This does not add a host capability or disable either sandbox. See the real OCI CI gate.

The paused browser UI supports screenshot-coordinate clicks on unchanged observed DOM controls and the existing keyboard-accessible element selector. The job and exact observation ID must match; hit testing, current bounding box and element metadata are rechecked. Public downloads are a separate exact-approval tool (PDF, plain UTF-8 text, JSON and PNG, bounded MIME and format checks, immutable verified file). Public files are untrusted; authenticated uploads/downloads remain unavailable.

An anonymous public GET can retry once across its entire redirect chain on
HTTP 502, 503 or 504 when the server supplies no Retry-After header. Both
attempts consume request quota and validate DNS addresses. Cancellation
prevents the next attempt. The policy excludes credentialed searches and
HTTP 429. It never repeats clicks, form actions or provider writes.
