# Floki personal workspace (Phases 4–6)

**Later implementation:** see [release readiness](release-readiness.md) for hosted authentication, additional provider integrations, parallel workers, manual browser control, PDF/Office reading and current remaining release gates.

This is a single-user local runtime, not a multi-tenant service. Start a local
Ollama installation and the NeuroOS worker and dashboard in separate terminals:

```sh
python -m pip install -e '.[documents]'
neuroos worker --model YOUR_INSTALLED_MODEL --high-model YOUR_REASONING_MODEL
neuroos dashboard
```

An explicit model override must be configured through an effort override or
`--allow-model INSTALLED_MODEL`; unknown names block the task rather than
silently selecting a different model. The reasoning selector sets a bounded
round/token budget, not a guarantee of model intelligence.

- **Conversation:** use Continue conversation on a terminal objective to include
  the previous six turns, with per-turn length caps, in the next request.
  Follow-ups stay within their assistant scope. They do not inherit source
  snapshots, artifacts, privileges, or web/connector authorization.
- **Activity streaming:** authenticated SSE delivers persisted activity events
  with sequence cursors and a bounded stream lifetime; periodic polling is a
  recovery path. This is tool/progress streaming, not model token streaming.
- **Structured results:** the model can return bounded table and nonnegative bar
  chart data alongside its answer. A strict server-side schema rejects arbitrary
  markup, executable code, unknown keys, and invalid values. DOM rendering uses
  text nodes. Numeric/factual claims are not independently verified by the schema.
- **Attachments:** up to three local-only UTF-8 text or PNG/JPEG files (750 KB
  combined) can be submitted. Text is bounded to 24 KB per file; images are
  decoded, dimension-capped and normalized to JPEG without original metadata.
  Inputs are stored separately from generated files and passed as untrusted
  model context. Configure `--vision-model YOUR_INSTALLED_VISION_MODEL` for
  image objectives and visual reasoning over the most recent verified browser
  screenshot. Without a configured vision model, image tasks block rather than
  invent image observations. A text-only model may still use DOM observations.
  Attachments cannot be combined with public web or GitHub tools; follow-ups
  containing private input-derived context cannot enable network permissions.
  Attachments persist in the local database; do not upload sensitive data.
- **Skills:** create, edit, select or delete reusable instruction-only workflows.
  A job snapshots the selected skill and it cannot grant tools or privileges.
  This is not an executable third-party plugin or MCP marketplace.
- **Assistants:** create named assistants with instructions. Each job snapshots
  its assistant instructions; disabling an assistant prevents future submissions
  and schedules, but does not cancel existing or already scheduled jobs.
- **Memory:** manually save, edit or delete facts under a global or assistant
  scope. Explicitly opt in each objective. The worker retrieves at most six
  entries using bounded weighted term matching. To enable actual local semantic
  retrieval, install an Ollama embedding model and start with
  `--embedding-model YOUR_INSTALLED_EMBEDDING_MODEL`. The gateway calls
  `/api/embed`, validates returned vectors, combines cosine similarity with
  lexical score, and identifies lexical fallback if the service is unavailable.
  No automatic extraction or external embedding provider is used. Deleting a
  memory does not erase facts already present in older answers or receipts.
- **Schedules:** create a recurring assistant objective with a 15-minute to
  seven-day interval. Network and memory authorization are explicit at creation.
  The separately running worker atomically advances the schedule and queues a
  real job. Downtime coalesces missed runs; overlapping pending/running jobs are
  skipped. Pause/delete prevent future enqueueing, not execution of existing
  jobs. Existing exact-operation approval rules still apply. The worker must
  be running; this is not a hosted cloud scheduler.

## Read-only GitHub connector

Configure a single repository and immutable commit, optionally passing a
fine-grained, read-only token via the worker's process environment:

```sh
neuroos worker --model YOUR_INSTALLED_MODEL \
  --github-repo OWNER/REPO --github-commit EXACT_40_CHARACTER_COMMIT_SHA
```

For private repositories, set `NEUROOS_GITHUB_TOKEN` securely outside command
arguments and source files. Only enable "Allow configured GitHub read access"
for objectives which need this repository. The adapter contacts the fixed GitHub
API origin over checked HTTPS, checks the exact commit and tree, verifies Git
blob hashes, rejects symlinks and potential credential paths, and exposes no
write, token, URL or arbitrary path tools. No token is stored in SQLite.
Public web tools and GitHub connector authorization are mutually exclusive
within an objective. A follow-up with inherited connector context cannot turn
on public-web access; start a separate conversation instead. This is not a
complete data-loss prevention system: never explicitly copy confidential data
into public research objectives, and only authorize trusted local models.

OAuth, managed secret storage, Gmail/Drive/Calendar/Slack/Notion/Microsoft 365,
webhooks, executable third-party skills, MCP and multi-tenant authentication require additional infrastructure
and implementation. Operator-provided environment credentials are not an OAuth
vault. No simulated connectors are offered.

## Validation and limitations

Automated headless tests cover scoped opt-in retrieval/edit/delete, local
embedding client contract and fallback (test transport), conversation isolation,
allowlisted model selection, durable schedule enqueue/duplicate prevention,
structured component validation and rendering contract, GitHub commit/blob
scope and authorization (test transport), local authenticated HTTP/SSE, and
the previous phases' real file/repository behavior. Attachment validation and image routing are tested using real image bytes and a local HTTP model test endpoint; reusable skill snapshots are tested across edit/deletion. The final local suite contains 71 tests (70 pass, one optional OCI integration skipped). The suite does not test a
live Ollama, GitHub token, Brave API, or Docker/Chromium instance. UI browser
rendering still needs a compatible Chromium installation. This implementation
is not ready for public hosting: local credentials/data, single process
worker, cooperative cancellation and lack of tenant isolation remain.

## Calendar schedules and portable skills

In the assistant panel, choose an interval, daily, weekdays or weekly.
Calendar rules store the selected wall time and IANA timezone. The browser
suggests its local zone. The worker needs an installed zone database. For
daylight saving, a repeated time runs on the first occurrence, and a missing
time advances by the size of the clock change. Missed runs coalesce. A running
or approval-pending objective prevents another copy. The worker must be online
to enqueue work. Pausing future runs does not cancel existing jobs.

Scheduled source comparisons require public web opt-in and use the same
citation and review requirements as interactive deep research. Review access
before enabling a recurring task. If a new host lacks a configured timezone,
the worker pauses the affected schedule.

Skills can be downloaded as JSON with exactly three fields, `format` set to
`floki-skill-v1`, `name` and `instructions`. Import opens a review draft.
Only saving it adds the skill, and selecting it on a later objective applies
the instructions. Export contains no permission settings, secrets from the
vault or executable extensions. Do not add secrets to instruction text.
