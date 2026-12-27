# Floki capability and release matrix

Branch `agentic-os-phase-1`, 27 December 2026. This matrix supersedes the
phase-specific status in the original [architecture audit](autonomous-roadmap.md).
**Private evaluation only.** This repository has no access to a closed product's
internal systems or benchmark results.

| Area | Working path | Remaining limit or acceptance gate |
|---|---|---|
| Chat and planning | Local model decisions, streaming chat, optional vision, effort and model selection, parallel reads, step plans tied to receipts, one bounded local recovery attempt | Plans are model-selected. A receipt verifies an operation, not semantic completion. No broad quality or cost benchmark |
| Delivery | Required format selection or conservative English hints, atomic recording of verification and final output, rechecked hashes, exact approvals | Format detection is heuristic. Verify claims, accessibility and document layout independently |
| Projects and context | Scoped conversation excerpts, original and recent turns, keyword retrieval for old turns, opt-in memory and embeddings, search across up to 500 jobs, explicit local file and source copies | No cross-host synchronization or automatic knowledge graph. Omitted context may matter |
| Research | Public HTTPS, PDF reading, optional search, isolated browser and manual controls, two-host comparisons with checked quotes and a downloadable report | Two hosts can share a publisher. Source assessments are model judgments. Brave needs credentials. Multi-site quality needs evaluation |
| Browser and terminal | Docker command snapshots, public Chromium DOM and screenshot interaction, pause and resume, bounded downloads | Public browsing remains separate from sign-in. No arbitrary site uploads or purchase flow |
| [Personal browser](private-browser.md) | Local, per-site Chromium profiles, user sign-in, editable selection review, opt-in job attachment and profile deletion | Single-site local evaluation. No agent-driven account control, shared cookies or hosted profile storage. Real provider compatibility unverified |
| [Isolated computer](computer.md) | Per-job Linux GUI, live frames, full-screen takeover, mouse and keyboard, editor, terminal, calculator, file transfer, approved text export and local vision actions | Offline 15-minute guest, sampled frames, printable ASCII input, 500 KB transfers. Docker shares the kernel by default. Optional per-job QEMU VM with separate kernel. KVM and Kata require validation on the target host |
| Data and artifacts | Editable answers saved as Word, PDF, Markdown or text, immutable Office revisions, spreadsheets and slides, ZIP, PNG charts, CSV statistics and portable dashboards | PDF limited to supported glyphs and left-to-right layout, limited binary editing, no arbitrary live application hosting or general-purpose image synthesis |
| Interactive UI | Filterable tables, forms, calculators, charts, selectable projected coordinates, GeoJSON export and an offline HTML renderer | Maps plot supplied coordinates without basemap tiles, routes or geocoding. Form data stays in the browser |
| Coding | Snapshot inspection, targeted edits, isolated test execution, patch and ZIP export, approved Git bundle, operator-reviewed GitHub draft publication | No upstream history in bundles. Draft delivery is contract-tested only. No merge, dependency egress or automatic deployment |
| Assistants and skills | Interval, daily, weekday and weekly jobs, time zones, webhook triggers, in-app notifications, reviewed JSON skill portability | Worker must run. No push service or third-party package installation |
| Providers | Vault, OAuth, account-bound approvals, provider revocation where supported, scoped reads and selected consented writes, allowlisted MCP tools, optional remote models | Contract tests only for third-party OAuth, MCP and paid models. No real provider accounts, subscriptions or billing acceptance |
| Infrastructure | Local and private TLS modes, separate account workers, quotas, backup, restore drills, worker configuration checks, system service and three cloud template validations | No provisioned fleet, distributed leases, live volume encryption guarantee or failover certification |

## Response speed

Automatic and Instant modes with format detection can stream short general questions
or send standalone arithmetic to the existing bounded calculator. The calculator
records a receipt and verification without inference. Invalid expressions block.
Short follow-up questions can stream when continuing a direct chat.
This routing is a conservative English heuristic. Additional tools, files or output
requirements retain the planner. Direct chat always excludes tool use.

The worker receives a one-byte wakeup after queue commits and retains a periodic
sweep for missed signals. SQLite remains authoritative. Streams read new journal
entries by cursor and send the first safe text immediately. The UI updates the
visible draft from those events, resynchronizes from the saved job and displays
only committed answers as complete. The sidebar requests summaries. Queue claims and recent history use indexed lookups.
The Mac login service attempts one prompt-free preload of the default local
Qwen model at worker startup. Direct local chat requests 15 minutes of model
residency, which uses memory and can end early under resource pressure.

The Chromium probe in `neuroos_tests/latency.py` measures submission to the
first animation frame with nonempty answer text, then checks the final saved
text against the DOM. It reports the first request and subsequent samples
separately. Each test uses an isolated workspace, a real worker and a real
local model. CI also checks three browser calculations and 40 concurrent submissions from four producers. These short
samples do not bound cold start, long prompts, multiple users, inference time,
tool execution or complete answer latency.

## Verification

The suite reports the current test and skip counts at execution time. Integration cases require additional runtimes, including a Unix socket, Ollama, and real graphical desktops. Check the **push** workflow for the
commit being evaluated. The pull-request workflow omits live inference.
The push workflow runs tests on Python 3.10, 3.11 and 3.12 and separately runs
Chromium UI, Docker terminal, Docker browser, public HTTPS/citation, Ollama,
X11 desktop takeover, private test-site login persistence, VM boot and file isolation, TLS account separation and deployment schema checks. The cloud release job assembles a checksummed Linux wheelhouse, installs it offline and checks real authenticated HTTPS and independent-worker delivery; the live-model job also exercises actual inference through that hosted interface.
The push workflow also tests one approved application launch with local
vision. Check each workflow result before relying on that model. The real model scenario tests approval, a reopened
queue and numeric group totals from a CSV. It does not measure broad agent
intelligence. Separate macOS jobs build the wake app, check phrase matching, open the native window and exercise a real native client task, and run regression tests, Chromium against
a local SmolLM2 135M model, and real launchd install, repeat install, status
and removal checks. Native CI verifies window creation, emergency interruption, actual Calculator launch and local OCR. Physical wake-word capture, privileged AX/visual control, third-party provider accounts and persistent public cloud deployments require user-present or operator acceptance.

## Release sequence

1. Expand task-level evaluations across representative models, languages and
   larger files. Measure correct deliveries, blockers, runtime and spend.
2. Complete provider registration, consent, revocation and scoped account
   tests in isolated test tenants. Require readback before approving writes.
3. Validate the image, encrypted storage, network boundaries, TLS, monitoring,
   quota controls, backups and restore drills on each authorized staging host.
4. Build distributed job ownership, failure recovery and per-session compute
   isolation before a multi-host service. Review the resulting deployment and
   measure sustained workload behavior before public availability.

See [testing](hands-on-testing.md), [research](live-research.md),
[engineering](sandbox-engineering.md), [operations](operations.md) and
[deployments](deployment.md). The review above is scoped to code and tests.
