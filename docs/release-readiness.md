# Floki release readiness — hosted and agentic expansion

This is a substantial implementation of the NeuroOS roadmap, not a certification
of production readiness or a proprietary service clone. The hosted mode and
provider implementations are configuration-gated. Neither paid APIs nor public
hosting are automatically activated.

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
- Pause/resume including manual DOM-based browser control, exact approved
  operations, stale-observation rejection and separate bounded browser contexts.
  Browser sessions expire; no login, arbitrary authenticated browsing, downloads,
  uploads, transactions, host computer control or full remote desktop streaming.
- Parallel independent jobs (1–4 per worker), independent per-account workers,
  durable queue, scheduler and authenticated idempotent webhook triggers.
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
The optional `--openai-price MODEL:INPUT_USD:OUTPUT_USD` records operator-supplied
USD per million tokens, using actual returned usage. A cost estimate is not
the provider bill. Local models' hosting costs are not estimated.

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

## Release gates

| Gate | Status in this workspace |
|---|---|
| Unit/integration headless suite | 85 passed, 4 optional integration gates skipped |
| Real HTTPS multi-account and access isolation | Exercised with real local TLS sockets |
| Real worker concurrency and persisted queue | Exercised with independent worker process and model protocol fixture |
| Real Office/PDF/Git/ZIP files | Exercised locally |
| OAuth/MCP/cloud model protocols | Contract tests with deterministic provider transport fixtures; external credentials and consent not available |
| Docker code execution | CI gate; local Docker socket/CLI unavailable |
| Live isolated Chromium + browser UI | CI gates provided; local browser binary unavailable |
| Live Ollama model reasoning and verified tool delivery | Explicit optional acceptance test; local Ollama unavailable |
| Actual Brave search and OAuth consent/account read | Requires keys, app registration, test accounts and explicit user authorization |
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
account sessions and uploads/downloads, advanced rich document editors and
interactive applications, provider-write permissions, cloud push notifications,
full OAuth app review/revocation, MCP compatibility beyond the defined subset,
distributed workers and database leases, strong tenant/OS isolation,
encrypted work data, security review, resource and billing controls, monitoring,
backup/restore drills, and live provider/load/UX testing remain release
requirements. The local/hosted implementation is not an internet-facing service
ready for unrestricted use.

### Latest local verification

- 89 tests discovered: 85 passed and 4 skipped (real OCI shell, real OCI Chromium, real Playwright UI, live Ollama).
- Python compilation, all JavaScript syntax checks, wheel build with bundled UI assets, and Git diff whitespace validation passed.
- `neuroos doctor --require-model --require-docker --require-ui` exited 1 as expected: no reachable Ollama install or model, no Docker socket/CLI, no usable local Chromium. OpenAI and Brave credentials were absent. This is a genuine release blocker rather than a passing acceptance gate.
- No live third-party OAuth consent or provider tests or deployment were verified in this workspace. The preceding GitHub CI run passed all three Python versions and real UI; the OCI gates initially failed on Docker containerd image-ID resolution. Immutable repository digest support is now implemented and tested locally. The next CI run passed the real isolated shell and UI gates and all three Python versions. The browser OCI gate reached actual Chromium startup but disconnected; startup diagnostics identified a Chromium zygote chroot denial. The CI profile now permits the chroot syscall while keeping all container capabilities dropped, no-new-privileges, and deny-default policy. Real Chromium verification remains required.
