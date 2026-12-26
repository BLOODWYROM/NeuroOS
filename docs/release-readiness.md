# Floki release readiness — hosted and agentic expansion

This is a substantial implementation of the NeuroOS roadmap, not a certification
of production readiness or a proprietary service clone. The hosted mode and
provider implementations are configuration-gated. Neither paid APIs nor public
hosting are automatically activated.

See the [current status matrix](floki-status.md) for current capability and test
coverage. Earlier test counts and workflow investigations below record the
development history.

## Implemented and locally exercised

- Real direct TLS, operator-provisioned accounts, scrypt passwords, secure
  revocable sessions, CSRF/Origin protection, isolated tenant data stores,
  admin-only aggregate health, request/login limits and bounded connections.
- AES-256-GCM vault, per-account provider connections, state-bound OAuth and
  PKCE where supported, refresh, local disconnect, and fixed read-only API
  actions for Gmail, Drive, Calendar, Microsoft 365, Slack and Notion.
- Local or explicitly selected OpenAI Responses API models, automatic heuristic
  effort budget, configured per-effort model routing, direct answer streaming
  from actual NDJSON/SSE frames, usage tracking; cloud cost estimates only when
  the operator supplies prices. Autonomous tool responses remain withheld until
  validation; they stream activity rather than raw reasoning or draft decisions.
- Pause/resume including manual screenshot-coordinate and DOM-based browser control, exact approved
  operations, stale-observation rejection and separate bounded browser contexts.
  Browser sessions expire; approval-gated bounded PDF/plain text/JSON/PNG downloads use the public HTTPS relay, not browser login or account sessions. No uploads, transactions, host computer control or full remote desktop streaming.
- Parallel independent jobs (1–4 per worker), independent per-account workers,
  durable queue, scheduler and authenticated idempotent webhook triggers. Durable in-app notifications for terminal outcomes and approvals, heartbeat-aware worker health, and aggregate admin monitoring.
  Worker locks are single-host; this is not a distributed lease or cloud VM fleet.
- Project grouping and project-/assistant-/global-scoped opt-in memory,
  text/image/PDF/Office attachments, text extraction from public PDFs, citations,
  safe text previews, immutable text revisions, task ZIP export and deletion.
  PDF/Office extraction is text-only and bounded; no OCR or formula execution.
  Deletion is logical and removes known job files; it is not forensic erasure of
  WAL files, backups, past exports or content repeated in other conversations.
- Configured remote MCP Streamable HTTP tools (stateless 2026-07-28 protocol);
  only allowlisted tool names and a bounded reference-free schema subset.
  Discovery returns a schema digest; calls require exact user approval, re-list
  and validate that digest before dispatch. Server-side tool effects are outside
  Floki's control, so configure only trusted least-privilege tools. No local
  third-party process execution, arbitrary HTTP or automatic plugin installation.
- Encrypted authenticated offline backups, SQLite integrity verification, restore to a new data root, session and pending-approval revocation, disabled schedules/webhooks after restore, and cooperative maintenance locks. Persisted daily model call quotas and operator-priced estimated spending reservations. See [operations](operations.md).
- Light/dark workspace theme, explicit browser dictation when available, and
  user-triggered local speech synthesis when the browser exposes a local voice.
  Dictation may use the browser vendor's recognition service after opt-in.
  Browser capabilities vary; audio recording or cloud TTS is not simulated.

## Configuration

For isolated execution and browser requirements see [sandbox engineering](sandbox-engineering.md)
and [live research](live-research.md). For identity, TLS and OAuth see [hosted](hosted.md).

```sh
neuroos doctor --require-model --require-docker --require-ui
neuroos worker --model YOUR_LOCAL_MODEL --concurrency 2 \
  --research --live-browser-image YOUR_REPOSITORY@sha256:YOUR_ACTUAL_DIGEST
```

The optional `--browser-seccomp /absolute/reviewed-profile.json` accepts an
operator-reviewed deny-default profile for Chromium user namespaces. It does
not grant elevated capabilities or use an unconfined profile. The provided
Dockerfile is a **test fixture**, not a hardened internet browser image.
Production browser environments require separate OS/VM isolation review,
a vetted image and patched Chromium. No host-browser or shell fallback.

### Remote models (optional, may incur charges)

Configure the worker with one or more `--openai-model YOUR_API_MODEL` options
and securely set `OPENAI_API_KEY` in its environment. Then select the
`openai:...` model in Floki and explicitly permit sending the objective and
public tool context. No private attachments, repository imports, connected
apps, personal instructions, project memory or private inherited context are
allowed in remote-model jobs. Provider retention policies still apply;
`store: false` is sent but is not a guarantee of zero retention.
Remote model configuration requires `--openai-price MODEL:INPUT_USD:OUTPUT_USD` for each remote model and `--daily-remote-usd` for conservative estimated admission. Prices are operator-supplied USD per million tokens, with actual returned usage estimates reported separately. See [operations](operations.md). A cost estimate is not the provider bill. Local models' hosting costs are not estimated.

### MCP (optional)

```sh
neuroos worker --model YOUR_LOCAL_MODEL \
  --mcp-url https://YOUR_TRUSTED_SERVER/mcp --mcp-tool search
```

Use the worker environment variable `NEUROOS_MCP_TOKEN` if needed.
MCP requires exclusive explicit task authorization, and private attachments,
repository imports, memory and other external tools are blocked. Each call is
approval-gated; arbitrary MCP tool side effects remain possible.

### Webhook triggers (hosted)

Create a trigger under the personal assistant settings. The generated bearer
secret is shown once; store it in your event sender's secret store. POST JSON
`{"event_id":"a-unique-event-identifier"}` to the supplied HTTPS endpoint with
the Authorization bearer header. The trigger queues the predetermined objective;
event content cannot silently change it. Duplicates return the original job ID,
concurrent active jobs are rejected, and revoking the trigger blocks future
requests. Existing jobs are not automatically cancelled. Keep secrets out of
logs. This is an authenticated inbound hook, not a provider-managed webhook
subscription service.

## Historical release gates

| Gate | Status in this workspace |
|---|---|
| Unit/integration headless suite | 121 passed, 5 optional integration gates skipped |
| Real HTTPS multi-account and access isolation | Exercised with real local TLS sockets |
| Real worker concurrency and persisted queue | Exercised with independent worker process and model protocol fixture |
| Real Office/PDF/Git/ZIP files and Office editing | Exercised locally; edited DOCX/PPTX/XLSX binaries reopened and verified |
| OAuth/MCP/cloud model protocols | Contract tests with deterministic provider transport fixtures; external credentials and consent not available |
| Docker code execution | Real CI passed (run 51698644557); local Docker unavailable |
| Live isolated Chromium + browser UI | Real isolated Chromium, screenshot-coordinate navigation, public-network citations, and real UI passed together (run 51737211703) |
| Live Ollama model reasoning and verified tool delivery | Real CPU direct streaming and tool-verified execution passed three times (latest run 51737211703, Qwen2.5 3B); local Ollama unavailable |
| Disaster recovery and request/cost controls | Actual encrypted backup/restore round trips and concurrent durable quota tests passed |
| Single-host staging preflight and queue contention | Real certificate, database, disabled-account quarantine and concurrent 100-job tests passed locally; no target host configured |
| Actual Brave search and OAuth consent/account read/create | Requires keys, app registration, test accounts and explicit user authorization |
| External deployment | Not performed; certificate, host, DNS, authenticated workers and reviewed operations plan required |
| Multi-host leasing, VM isolation, penetration testing, sustained load/cost limits, disaster recovery | Not completed; required before production launch |

Run `python -m unittest discover -s neuroos_tests -v`. Test fixtures are not
production mock integrations. For optional gated tests, set
`NEUROOS_TEST_SANDBOX_IMAGE`, `NEUROOS_TEST_BROWSER_IMAGE` (and reviewed
`NEUROOS_TEST_BROWSER_SECCOMP` where necessary), `NEUROOS_TEST_UI=1`, and
`NEUROOS_TEST_LIVE_OLLAMA_MODEL` only after the corresponding runtime is
provisioned. The browser UI and isolated browser gates are wired into CI;
their results must actually pass before release.

## Remaining production work

Real cloud computer/VM provisioning and full visual takeover, safe authorized
account sessions and authenticated uploads/downloads, full layout-rich document editing and
interactive applications, broader provider-write coverage, cloud push notifications,
full OAuth app review/revocation, MCP compatibility beyond the defined subset,
distributed workers and database leases, strong tenant/OS isolation,
encrypted live work data, security review, provider-side billing controls, infrastructure monitoring,
large-deployment disaster recovery, and live provider/load/UX testing remain release
requirements. The local/hosted implementation is not an internet-facing service
ready for unrestricted use.

### Earlier local verification

- 126 tests discovered: 121 passed and 5 skipped (real OCI shell, real OCI Chromium, real Playwright UI, actual public web browser/citations, live Ollama).
- Python compilation, all JavaScript syntax checks, wheel build with bundled UI assets, and Git diff whitespace validation passed.
- `neuroos doctor --require-model --require-docker --require-ui` exited 1 as expected: no reachable Ollama install or model, no Docker socket/CLI, no usable local Chromium. OpenAI and Brave credentials were absent. This is a genuine release blocker rather than a passing acceptance gate.
- No live third-party OAuth consent or provider tests or deployment were verified in this workspace. The preceding GitHub CI run passed all three Python versions and real UI; the OCI gates initially failed on Docker containerd image-ID resolution. Immutable repository digest support is now implemented and tested locally. The next CI run passed the real isolated shell and UI gates and all three Python versions. The browser OCI gate reached actual Chromium startup but disconnected; startup diagnostics identified a Chromium zygote chroot denial. The corrected deny-default CI profile permits chroot in the Chromium user namespace without adding container capabilities. All six real CI jobs passed at run 51698644557. The next CI run 51699150922 passed real model streaming and verified tool execution using local Qwen2.5 3B; real Chromium also passed its isolated fixture. The public-site assertion failed because the example domain HTML had changed. The versioned public policy file passed in run 51736719553. A new screenshot-coordinate link-click test found a navigation context race; the fix retries observation only, never the action. The follow-up run 51737211703 passed **all seven jobs**, including the previously failing screenshot link test, live public web, and real Ollama. The staging preflight, concurrent queue stress and quarantine commit then passed all seven jobs in run 51737681168. A further capability-expansion run is required for the new UI, artifacts, upload and deployment templates.

Completed follow-up: bounded immutable DOCX/PPTX text and XLSX literal cell editing, actual binary readback, and optional separate OAuth write consent for Gmail drafts and guest-free Calendar events, each exact-approved and verified by provider readback. Provider tests are contract fixtures; external credentials and consent remain required.

The new `release-check` command is fail-closed for selected staging prerequisites and never certifies public production deployment. See [operations](operations.md).

## Office and staging expansion

- Validated interactive calculator arithmetic, filterable sortable tables,
  line charts and local text/choice/checklist forms with actual JSON downloads.
  No arbitrary model-supplied script; forms do not submit to external systems.
- Native Word/PDF/PowerPoint reports with data tables and multi-sheet Excel
  workbooks with native bar/line charts, content/structure readback, and
  immutable table-cell revisions in Word/PowerPoint. PDF layout editing and
  pixel-perfect rendering are not claimed.
- Separately consented Drive artifact uploads with exact approval, immutable
  filename/hash verification, private-root create request, metadata and byte
  readback. Contract tested; live OAuth consent and provider accounts pending.
- Portable supervised staging services and AWS/GCP/Azure private VM Terraform
  definitions. No cloud resources provisioned. Local security/syntax and CI
  provider schema validation; see [deployment](deployment.md).
- [Hands-on acceptance guide](hands-on-testing.md) for testing the delivered
  workspace independently with a real model and configured tools.

### Task plans and comparative research

High and extra-high effort jobs offer models a dependency-ordered task plan.
A plan is optional. Once proposed it persists across approvals and restarts.
Floki checks dependency order and receipt references before showing updates.
Each step needs a currently valid result before a planned answer can finish.
Task labels, claim support and assessments remain model judgments.

Select **Deep research** for explicit public web access. Automatic effort uses
24 rounds. Two distinct observed texts on different hosts, exact quotations,
a per-source assessment, comparison and limitations are required. The check
does not establish editorial independence or factual accuracy. Search still
requires a configured provider or Wikipedia, or supply public HTTPS URLs.
The download includes source URLs, timestamps, text hashes and the reviewed
quotes in a plain-text report. No provider access is enabled implicitly by a
follow-up. The feature has deterministic transport tests, with live multi-site
quality evaluation still outstanding.

### Conversation continuity

**Continue conversation** offers an explicit offline copy of a finished source
workspace and selected file revisions as local attachments. Copies preserve
the original patch baseline. The child may edit its copy independently.
Normal attachment limits apply. Network, MCP, cloud and provider access are
incompatible with importing these files. To share a specific revision with
another project, export it and explicitly reattach it.

The history filter searches goals and answers across the workspace's 500-job
limit. The six recent turn previews link back to their originals. Long model
contexts use extracts from the original request, up to five relevant older
turns and three recent turns within the same assistant and project. Excerpts
can omit details. No background summarization calls are made. Local tests cover
a real Git tree, copied revisions, scope checks and a 57-turn history.

### Offline applications and data tools

- `create_dashboard` produces a portable HTML application from one to five
  validated interactive components. Previews load the schema through the
  authorized file API. The offline export embeds only the fixed renderer and
  inert data, with hash-restricted scripts and no remote dependencies.
  Arbitrary source HTML still opens as text inside the workspace.
- `analyze_csv` operates on an attached CSV or job-created CSV. Choose a category
  column and a decimal column. The agent can deliver an offline dashboard with
  group counts, totals, means rounded to eight places, medians, minima and
  maxima. Negative totals omit the bar chart. Inputs require unique headers
  and complete rows. Limits are 10,000 rows, 30 groups, 500 KB for artifacts
  and the existing smaller attachment limits. Input and output hashes are checked.
- `create_chart` produces a verified 1200-pixel-wide PNG from up to 20
  nonnegative values and compact printable ASCII labels. This renders data,
  with no image synthesis service required. Photographic generation and
  arbitrary full-stack application hosting remain separate work.

Local verification covers the chart pixels, dashboard data and renderer hash,
invalid inputs and source changes. The Chromium gate also opens the exported
HTML offline and exercises a calculator and table filter.
