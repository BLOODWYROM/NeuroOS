# NeuroOS autonomous operating system — audit and roadmap

For current capabilities and remaining deployment work see the
[Floki release matrix](floki-status.md). This audit preserves the original
implementation baseline.

Audit baseline: `BLOODWYROM/NeuroOS`, main commit
`a18cfbaba46e47a76d8e9fe2a7969a448d937fca`. All tracked blobs were retrieved and
hash-checked. The repository is a local-first Python desktop agent, not a cloud
agentic operating system. Its 26 headless tests passed before changes. Legacy
native desktop scripts were inspected but not run (they can control the host).
No inference service or native macOS desktop was available in the test environment.

## Architecture

- `neuroos/schema.py`, `policy.py`, `runtime.py`: typed visual actions, bounded
  observe-plan-act loop, safety checks, recovery, and distinct reported vs verified status.
- `backends.py`, `perception.py`, `perception/`, `actions/`: virtual desktop,
  macOS PyAutoGUI, OCR and geometric target matching. Keep this as the desktop adapter.
- `planners.py`: deterministic simulator/command planners and optional loopback
  Ollama JSON and screenshot adapter.
- `memory.py`: intentionally privacy-minimal SQLite audit outcomes, not semantic memory.
- `cli.py`, `server.py`, `web/`: CLI and local simulator dashboard.
- `agents/`, root scripts, `tests/`: legacy prototypes and hardware demonstrations;
  superseded by the packaged runtime for normal use.
- `neuroos_tests/`, CI: deterministic core, safety, perception and HTTP tests.

Phase 1 adds a separate work queue and worker, with the existing runtime untouched:

```text
Browser (Floki Work / Desktop Lab)
  ├─ localhost HTTP API ── existing Desktop Agent + audit DB
  └─ localhost Work API ── SQLite queue / receipt journal
                               │
                       independent worker process
                               │
                     Ollama Gateway (loopback)
                               │
                     validate → dispatch → observe
                               │
                   typed registry / scoped workspace
                               │
                      verify receipts → deliver
```

## Capability parity matrix

Status refers to source-level functionality, not claims of equivalence to a
commercial assistant. "Implemented" means a bounded local feature; it does not
imply scale, semantic accuracy, or live model validation.

| Area | Baseline | Phase 1 result | Remaining work / blocker |
|---|---|---|---|
| Model gateway and intent | One local desktop planner | Local model selects direct answer, tool loop, or blocker; configured model by effort; four round budgets | Provider gateway, streaming tokens, automatic capability/cost router, vision for work, real model quality evaluations |
| Agent execution | Single visual action loop | Durable queue, model-driven tool rounds, parallel independent reads, serial writes, receipts, replanning, cancellation, exact-write approval, explicit crash recovery | General dependency DAG, time/cost quotas across tasks, stronger semantic verification, distributed leases |
| Unified experience | Desktop demo | Shared Work and Desktop Lab UI, objective history, search, model name, reasoning-budget selector, progress and artifact panel | Phase 4 adds bounded parent-thread context, SSE progress, configured model selection and local text/image inputs; remaining projects, richer attachments, voice, light theme, token streaming and responsive browser QA |
| Computer use | Virtual desktop + opt-in local macOS | Existing guarded local CLI retained; Phase 2 offline HTML screenshot adapter (infrastructure-gated) | Phase 3 adds opt-in isolated browser/DOM/screenshot relay; live Docker QA, direct takeover, authenticated session, safe uploads/downloads and remote desktop remain |
| Research | Absent | Phase 3: public HTTPS reader with pinned-DNS/redirect checks, Wikipedia and optional Brave discovery, preserved source text/hash/URL, exact quote citation verification | Live provider validation, PDF/document parsing, semantic fact checking, research quality evaluations |
| Artifacts | Virtual note only | Real text/Markdown/CSV/JSON/code/HTML, PDF/DOCX/PPTX/XLSX; immutable job-local files, read-back hashes, text preview and downloads | Image generation, ZIP, rich format previews, editors, revisions, complex layout/Unicode PDF, dashboards, attachment input |
| Software engineering | Absent | Phase 2: authorized committed Git snapshot, new project, SHA-guarded source reads/edits, patch/ZIP export, approval-gated offline Docker command adapter | Live OCI validation, project dependencies, branch/PR connector, deployment, stronger VM isolation and egress |
| Memory | Local aggregate audit | Separate durable objective/receipt history, bounded recent observation context | Phase 5 adds editable scoped opt-in memory, optional real embeddings and hybrid retrieval; export, full erasure, automatic extraction, project memory and tenant isolation remain |
| Personal agents | Absent | Worker persists queued/approval jobs across interruptions; separate process runs without tab | Phase 6 adds persistent assistants and durable interval scheduler; event triggers, notifications and distributed workers remain |
| Connectors / skills | Absent | Tool registry exposes typed schema and rejects unknown calls | Phase 5 adds read-only commit-pinned GitHub adapter; reusable instruction-only skills; OAuth, vault, other connectors and executable MCP skills remain |
| Generative UI | Static dashboard | Structured activity, status, approval and artifact components driven by API | Phase 4 adds strictly validated table and bar chart components; maps, forms and application previews remain |
| Security | Loopback Host/Origin/token checks; live approval | Work API token required for private reads/downloads and mutations; flat file namespace, no overwrite/shell/network/HTML execution, receipt hashes, exact approval ID, budgets | Authentication/RBAC, TLS, encryption at rest, robust sandbox isolation, model prompt-injection red teaming, rate limits, cost accounting |
| Observability | Local audit | Durable work events with actual tool success/error and validation results | Measures, tracing, alerts, privacy/deletion controls, external monitoring |

## Risks and scalability findings

1. The legacy root-level demonstrations perform desktop actions at import/run time.
   The packaged CLI is the supported route; do not expose legacy scripts as remote tools.
   Legacy action logging stores parameters, and legacy screen-state export persists OCR.
2. The baseline dashboard is a single shared simulator instance protected by a
   loopback token, not authentication suitable for remote or multi-user hosting.
   Do not bind it to public interfaces or tunnel it to the internet.
3. Screenshot comparison cannot prove semantic completion or block all harmful desktop
   inputs. Native model output is correctly distinguished as reported, not independently verified.
   Never operate real sensitive accounts via this CLI.
4. The README advertised voice/automatic cross-app actions and referenced a missing
   screenshot. These claims were not substantiated by the audited source; documentation
   now distinguishes implemented code from aspirations.
5. The baseline has no model configuration for work, session persistence, file outputs,
   browser capability or general-purpose task scheduler. Local Ollama response is synchronous.
6. The new worker is intentionally single-host and single-user. SQLite and a POSIX
   advisory process lock provide crash detection on the same filesystem, not distributed
   leases. Only the worker's scoped artifact directory is exposed to tools. This is
   an application boundary, not a VM or hostile-code sandbox.
7. Work goals, answers, file content and receipts are persistent local data. They
   are not encrypted and have no user-facing deletion/export yet. Local account
   privileges still apply; the boundary does not protect against malicious software
   running as the same OS user. No credentials or confidential objectives should be entered.
8. Cancellation is cooperative between calls; an already-started model request or
   tool operation can finish. An interrupted worker may leave an atomically written
   artifact without a receipt; resume inventories files and never replays an approved
   dispatch automatically. An artifact cannot overwrite prior output.
9. Output verification checks real numeric tool results, file bytes/hash and format
   reopening where applicable. It does not independently establish that model prose,
   a report's factual claims, or the overall objective are correct.
10. Job count, round count, and artifact sizes are bounded; older jobs are retained
    without global disk quota/retention policy. The dashboard now streams persisted events with polling fallback. Public content and sandbox execution are opt-in and infrastructure-gated.

## Prioritized implementation phases and gates

1. **Local execution foundation (this change).** Preserve the desktop agent. Build
   the model-driven work runtime, persistent queue, worker, registry, permissions,
   output verification and integrated interface. Test direct answers, multi-step
   tool calls, parallel calculation, actual file formats, HTTP authorization,
   cancellations, unsafe names, stale approvals, failure adaptation and recovery.
   Validate live Ollama inference on target hardware before claiming model quality.
2. **Sandbox and engineering (in progress; see [Phase 2 setup](sandbox-engineering.md)).** Provision isolated per-job container or VM
   infrastructure, no host mounts by default, network egress controls and quotas.
   Add scoped repo/file/terminal adapters, test runner, Git approval flow and
   read-only application preview. Require sandbox escape, network, authorization
   and process cancellation tests before adding arbitrary code execution.
3. **Browser and research (in progress; see [Phase 3 setup](live-research.md)).** Playwright/CDP in the sandbox, browser state observation,
   user takeover/approval, read-only URL acquisition and search API adapter.
   Block private IP ranges and unsafe redirects; preserve source URL, timestamps
   and extracted evidence; require verified citation linking.
4. **Multi-model and conversation.** Provider adapters, capability/cost routing,
   SSE event streaming, chat threads with bounded context, multimodal inputs,
   voice and structured generative UI. Evaluate model/research quality and latency.
5. **Identity, memory and integrations.** Authentication, RBAC, per-user encrypted
   secret storage, OAuth revocation, project/semantic retrieval, privacy/erase/export,
   skills/MCP registry. Threat model and cross-user access tests are release gates.
6. **Persistent personal agents and scale.** Dedicated distributed workers with
   leases, idempotency keys, recovery checkpoints, schedules/triggers, notifications,
   per-user quotas, cost tracking, observability and load tests. Only then assess
   production readiness and end-to-end capability parity.

No public deployment, external account actions, shell execution, unverified
citations, or simulated integrations are introduced by Phase 1.

## Phase 1 validation record

- 39/39 headless tests passed locally (26 original plus 13 work-runtime tests).
- The work tests use scripted decisions or a local HTTP test double for the model
  contract only. The calculation, file generation, office reopening, approval,
  queue, recovery, API authorization and artifact download paths are real.
- Python compilation, JavaScript syntax checks and the original CLI calculator
  smoke test passed (verified result 101).
- Browser-rendering smoke test was attempted but the installed Chromium launcher
  had no Chromium executable. UI layout and downloads still need live browser QA.
- Ollama was not installed in this environment; live model execution remains
  unverified. No external account or native desktop action was attempted.

## Phase 2 implementation record

The repository inspection/edit/export path now operates on real isolated local
source snapshots; new source projects are also supported. Source writes never
touch the authorized checkout. Patches were verified with real Git and ZIPs
were reopened. An optional no-network Docker execution adapter and offline
Chromium screenshot adapter are implemented, with explicit configuration and
per-operation approvals. OCI/browser execution is unverified in this workspace;
no host execution fallback exists. See [Phase 2 setup and limits](sandbox-engineering.md).

## Phase 3 implementation record

Public-source reading and discovery are operator- and objective-authorized.
Observed source metadata and quotations are validated and displayed, not
fabricated. The optional isolated live browser relay, DOM action/approval
protocol, screenshots and session recovery require a compatible trusted Docker
image and live host validation. No account login, form submission, external
mutations or continuous video stream is enabled.

## Phase 4–6 implementation record

See [personal workspace](personal-workspace.md). Phase 4 implements bounded
conversation, configured explicit model/vision routing, bounded local attachments, SSE activity and validated
tables/bar charts. Phase 5 implements opt-in global/assistant memory with
optional local embeddings a read-only commit-pinned GitHub connector and reusable instruction-only skills.
Phase 6 implements reusable persistent assistants and atomic recurring interval
jobs in the independent worker. Tests cover these paths; production gates
above remain open. None of these changes imply full commercial feature parity.

Follow-up validation: 70/71 tests passed locally, with one infrastructure-dependent OCI test skipped. Python compilation and JavaScript syntax checks passed. Local image routing was exercised against a test HTTP endpoint, not live vision inference.

## Hosted and agentic follow-up

The expanded hosted preview implements per-account HTTPS identity, credential encryption, read-only OAuth, opt-in remote inference, real direct-stream chat, bounded concurrent jobs, explicit browser takeover, project memory, webhook triggers, passive document extraction, revision/export and allowlisted MCP. See [release readiness](release-readiness.md) for the current implementation/verification matrix and infrastructure blockers. This supersedes earlier descriptions of those features as wholly absent, not their production security and scale gates.
