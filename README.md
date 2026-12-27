# NeuroOS — Floki

Floki is a local-first assistant with a model-driven workspace and a separate
desktop lab. The current branch is for private evaluation. See the
[current capabilities, test coverage and release gates](docs/floki-status.md).

Floki can turn an attached CSV into an interactive offline dashboard, continue
editing a copied source project, or compare public sources and export a cited
report. Direct chat streams text. Agent tasks show actions, exact approvals,
tool results and deliverables.

## Start the work workspace

Use Python 3.10+ on macOS/Linux and install/start Ollama separately with a
compatible **local** instruction model already downloaded.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[documents]'
```

In one terminal run the real independent work service (replace YOUR_LOCAL_MODEL
with an installed model name):

```bash
python -m neuroos worker --model YOUR_LOCAL_MODEL
```

Optionally configure per-effort models with `--instant-model`, `--medium-model`,
`--high-model`, and `--extra-high-model`. Reasoning settings control the configured
model and maximum tool/model rounds (4, 8, 16, 24); they are not guarantees of
model-internal reasoning effort.

In a second terminal, start the workspace:

```bash
python -m neuroos dashboard
```

Open `http://127.0.0.1:8765`. Work objectives are queued even when the worker
is offline, and processed when it starts. The worker continues locally when
you close the tab. Each process uses the same `--work-dir` (default `memory/work`).
The queue supports cancellation, optional exact-write approvals and explicit
resume after interrupted execution.

Try: **Calculate 12 * 8 + 5, then create a short report as a Word document
with the result.** The local model must select actual tools. The UI shows real
receipts and downloadable artifacts. A language-only answer is not marked
tool-verified. File outputs are read back and hashed; office formats are reopened.
This does not certify factual accuracy or visual layout.

The optional documents extra enables PDF, DOCX, PPTX and XLSX. Plain text,
Markdown, CSV, JSON, HTML and code artifacts work without it. Source previews
use literal text. Interactive dashboards use Floki’s validated components
and a fixed renderer, both in the preview and in portable HTML exports.
PDFs embed a supported font and check the extracted text before delivery.
Accents and currency symbols depend on font coverage. Use DOCX for
unsupported scripts, contextual shaping, or right-to-left text.

For repository work, operators can review an exact patch offline and authorize
a [GitHub draft pull request](docs/sandbox-engineering.md#reviewed-github-drafts).
The model has no publication credentials.

## Mac setup with Docker and voice wake

From this branch in a trusted checkout, finish active jobs and close any
manually started Floki dashboard and worker first. Then run once as your
normal Mac user.

```bash
bash deployment/macos/setup.sh
```

The installer can install Homebrew, Python 3.12, Ollama and Docker Desktop,
download Qwen 2.5 3B and local browser images, and build a local menu-bar
app using the Mac command line developer tools. Complete Docker's first-run
prompts yourself. The installer checks a real isolated Python command and a
Chromium session before activating the login worker. The worker reuses the
same local workspace and can resume authorized schedules. Docker Desktop
and the wake app are opened on login. This local evaluation uses the
repository's browser test image and needs a functioning Docker Desktop
Linux engine. Existing workers running outside the login service must
be stopped separately. The Mac installer enables public browsing with
per-job consent and approved commands inside offline containers only.

Allow microphone and speech recognition for **Floki Wake**. It requires
on-device English (US) recognition and does not save audio. Say “Floki”
to reveal the native window, then speak the instruction, or say both in
one phrase. The app transcribes your instruction, waits for a short pause,
and submits the text to the actual loopback work service. Results, exact
approval controls, citations, image previews and artifact downloads remain
in the native window. The optional menu command opens the web workspace
only when explicitly selected. The default Auto mode uses the existing
agent router, chooses public research for explicit web requests and opens
a job-local source workspace for programming requests. You can select Web
research or Code & terminal explicitly. Tool checkpoints still require
review. The app cannot access arbitrary signed-in sites or host files.
While a reply is playing, the microphone listener is stopped. The app
accepts the next wake after the current job and retains conversation context.
Hide the window to keep the background assistant available. The Floki
menu-bar item can pause recognition persistently or quit until next login.
Recognition can miss a word or trigger accidentally.

For an already installed managed Docker setup, update the checkout, finish
active jobs and run:

```bash
bash deployment/macos/update-voice.sh
```

The login uninstall command below stops future launches. Quit the menu app
separately and close Docker Desktop when you no longer need them.

## Optional macOS startup

From your working local checkout with the virtual environment and Ollama already
installed, run once as your regular login user. Choose the same installed model
as your manual worker. The default is `qwen2.5:3b-instruct`.

```bash
.venv/bin/python -m neuroos.macos_login install
.venv/bin/python -m neuroos.macos_login status
```

You can append `--model NAME:TAG` to install. A successful check shows the dashboard,
worker and Ollama online. Finish any active tasks before closing your old Terminal
windows. The service reuses running instances and starts missing ones in the
background, including after your next graphical login. It starts the dashboard
without opening a browser, waits for the installed model before launching the
worker, and uses the existing memory directory. This worker enables opt-in research
and two concurrent jobs. Previously authorized scheduled work can run at login.
The basic install command omits Docker and voice wake. It replaces an existing Mac tools configuration. Terminal secrets and VM settings are not imported.

For native voice wake, install the Mac tools and Floki Wake app using
`bash deployment/macos/setup.sh` (or use `bash deployment/macos/update-voice.sh`
to update an existing native installation). Grant the app microphone and speech
recognition permissions when macOS asks. Saying “Floki” brings up its native
window; the dashboard remains available separately. Floki cannot unlock the Mac.
Refresh any page left open across a dashboard restart.

The per-user agent is `~/Library/LaunchAgents/com.neuroos.floki.local.plist`.
Keep this trusted checkout and its virtual environment in place outside protected
folders such as Downloads. If startup fails, check macOS background item permissions,
`memory/login.log`, `ollama list` and the status command above. A missing model
is never downloaded automatically. To stop automatic startup before moving the
checkout or switching configurations, finish active work and run

```bash
.venv/bin/python -m neuroos.macos_login uninstall
```

This leaves your data, separate manually launched services and macOS shortcuts intact.

### Control Mac apps from the native Floki window

With the native voice installation, say “Floki, open Calculator” or
“Floki, open TextEdit and write a note.” **My Mac** mode runs scoped local
Accessibility actions, with exact approval for general mutations. See the
[native controller guide and acceptance test](docs/macos.md#native-floki-wake--my-mac-mode).
App-specific support varies; macOS Accessibility permission is required for
in-app automation. On macOS 14+, enable screen recording for visual OCR
control, and optionally install the local image model via
`FLOKI_INSTALL_VISION=1 bash deployment/macos/update-voice.sh`.
Floki can discover newly installed apps, run explicitly named app sequences,
and review supported actions through one-time spoken approval phrases. See
[the visual and voice controller guide](docs/macos.md#native-visual-and-voice-app-control).

## Engineering workspace and optional sandbox

Start the dashboard with `--repo /absolute/path/to/repository`, then opt in to a
committed source snapshot in the composer; or select **New source project**.
The agent can inspect, edit and export a patch, ZIP or Git bundle without altering the
source checkout. A separate operator-configured Docker image enables approved
offline command execution and optional local HTML screenshots. See
[Phase 2 setup, security model and limits](docs/sandbox-engineering.md).

## Research and live browser

Run the worker with `--research`, opt in to public web research for an
objective, and use the real HTTPS reader and Wikipedia discovery. Configure
`NEUROOS_BRAVE_API_KEY` for general web search. A trusted local Playwright/
Chromium Docker image repository digest passed as `--live-browser-image` enables isolated
live browsing with DOM controls, screenshot previews and verified source
references. See [Phase 3 setup and network boundary](docs/live-research.md).

## Isolated desktop and takeover

The workspace can open an [offline Linux computer](docs/computer.md) on
a configured worker. You can take control of its desktop, interact with a
terminal and transfer files. With a local vision model, Floki can propose
actions on that same screen for review. Each desktop is temporary. See
[private hosting](docs/deployment.md) for deployment and release checks.

For dedicated kernel isolation on an approved Linux VM host, see
[dedicated desktops](docs/computer.md#dedicated-vm-desktops). For a
separate local sign-in window and reviewed text import, see
[personal browser profiles](docs/private-browser.md).

## Desktop lab

The Desktop Lab tab contains a clearly labelled simulated desktop with Notes,
Calculator and Settings. Run it independently via CLI:

```bash
python -m neuroos run "Calculate 12 * 8 + 5" --memory :memory:
```

For opt-in macOS desktop input and local vision, see [macOS setup](docs/macos.md).
The existing per-action approval and stale-screen guards remain intact.

## Safety and scope

The local dashboard listens on loopback only and is designed for a single local user. The optional authenticated HTTPS host mode is described below.
Work goals, answers, tool receipts and files are stored in the local work folder;
they are not encrypted. Do not use it with confidential or regulated data.
The separate desktop audit DB still stores only structured outcomes.

Cloud VM templates require operator provisioning. The [personal browser](docs/private-browser.md) keeps sign-in local and separate from autonomous browsing. Workers run on a single host. Optional OAuth, scheduling and authenticated per-account hosted workspaces are implemented with the limitations below.
The optional research, browser, sandbox and engineering workspace require explicit
operator configuration. No model command is ever executed on the host. Do not expose the HTTP server remotely.
Live Ollama quality, native desktop behavior, and browser compatibility require
testing on target hardware.

## Development

```bash
python -m unittest discover -s neuroos_tests -v
python -m neuroos.benchmark --repetitions 10
```

See the [architecture audit, parity matrix and phased roadmap](docs/autonomous-roadmap.md)
and [baseline evaluation](docs/evaluation.md).


### Floki personal workspace

The Work interface now supports conversational follow-ups, per-objective
configured model selection, live SSE activity, validated response tables/charts,
local text/image attachments, optional configured vision model, reusable skills, persistent assistants, opt-in editable scoped memory, optional local hybrid
embeddings, and durable recurring objectives. A separately configured
commit-pinned read-only GitHub connector is available with explicit per-task
authorization. See [setup, permissions and limits](docs/personal-workspace.md).
The independent worker must be running. External infrastructure and actual
model/browser/provider validation remain required; do not expose the local
dashboard publicly.

### Authenticated hosted preview

The optional HTTPS hosted mode uses operator-provisioned accounts, separate per-account workspaces, revocable sessions, and AES-GCM credential storage. Configured Google, Microsoft 365, Slack and Notion read-only OAuth integrations are available, with separately consented, approval-gated Gmail drafts personal Calendar event creation and Drive artifact uploads. See [hosted setup and security limits](docs/hosted.md). This is not yet an internet-facing production release.

### Expanded agent and release gates

Floki includes pause/manual public-browser control, parallel work, explicit streaming chat, optional cloud-model and MCP adapters, project memory, authenticated webhook triggers, Office/PDF reading, immutable text and Office revisions and task export. Run `neuroos doctor` to inspect local prerequisites. See [release readiness and setup](docs/release-readiness.md) for verified tests and remaining production gates.

### Operations and disaster recovery

The CLI supports authenticated encrypted offline backups, verified restores with session revocation and paused automation, and persisted per-workspace model-call quotas and estimated remote spend admission. See [operations and recovery](docs/operations.md).

## Hands-on testing and staging

Use the [hands-on acceptance guide](docs/hands-on-testing.md) to test real Floki capabilities. For portable private Linux/AWS/GCP/Azure staging definitions, see [deployment](docs/deployment.md).
