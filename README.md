# NeuroOS — Autonomous Desktop AI Agent

**NeuroOS is a local-first desktop-agent research project** that observes a computer interface, reasons about a goal, proposes a structured action, validates it, and re-observes the resulting state. It includes a safe virtual desktop for reproducible demonstrations and an opt-in macOS adapter that extends the original OCR/GUI pipeline.

![Virtual desktop after the agent calculates 12 * 8 + 5](docs/calculator-demo.png)

## Public web demo and Vercel deployment

The `public-site/` directory is a static public website with an interactive
browser sandbox, installation steps, and the source download for the macOS beta.
The hosted demo does not control visitors' computers; the local companion
remains responsible for native operations and permission prompts.

From the repository root, deploy only the public directory:

```bash
cd public-site
npx vercel login
npx vercel deploy --prod
```

See [Vercel deployment instructions](docs/vercel.md) for more detail.

## NeuroOS 3.0 — native personal assistant beta

Right-click the Mac menu bar waveform and choose **Enable Hey Floki**. Say “Floki, open Notes” directly or say “Hey Floki” to bring up the listening panel. [Set up hands-free voice control](docs/menu-bar.md#wake-floki-hands-free).

Floki supports spoken follow-ups, a native animated orb, opt-in conversation memory,
screen and project explanations, saved routines, reminders, Calendar briefings,
public internship search watches and device status. Optional Home Assistant light
control and a TLS-protected read-only mobile briefing extend the desktop agent.

[Update, example commands, permissions and optional integrations](docs/personal-assistant.md)

## NeuroOS v2.10 — voice playback in Chrome

Say **Play Tere Te on YouTube**, **Pause YouTube**, or **Open Prime Video and play The Boys** in the Mac panel. NeuroOS now routes web playback directly to a separate Chrome profile and checks for an advancing player. JioHotstar and other compatible sites are supported experimentally. Sign-in, subscriptions and player prompts may require manual steps.

[Upgrade instructions, examples and playback limits](docs/web-media.md)

## NeuroOS v2.9 — speak directly from your Mac desktop

Quit the old menu bar icon and dashboard. From your configured checkout and
virtual environment, run `python -m neuroos menubar`. The installer builds the
Swift app locally using Apple Command Line Tools. Click the waveform to speak
one command, pause, and view the result in a floating panel. The web dashboard
is optional and available by right-click. Final transcripts run automatically.
Apple may process audio online if local recognition is unavailable.
Read the [upgrade and voice guide](docs/menu-bar.md) before sending messages.

## NeuroOS v2.7 — one command across apps

Try `In Notes: create a note and write Study AI then in Calendar: show this week`
in the local dashboard. Use `Show controls in Notes` to discover exact control
labels, or link a trusted macOS Shortcut to an app-specific phrase. Direct
messages can share a queue with app tasks. The new Instagram and Snapchat
Web senders are experimental and require one-time chat linking in Chrome.
They have been tested against offline fixtures only.

[Setup, examples, privacy and limits](docs/app-actions.md)

## NeuroOS v2.6.1 — verified Apple Music playback

Native Music control now supports **Open Apple Music and play music**,
**Play "Blinding Lights" by The Weeknd on Apple Music**, **Pause music**,
**Resume music**, **Next song**, **Previous track**, and **Stop music**.
It invokes the Music application's fixed Apple Event playback commands
instead of asking the language model to guess UI buttons. Exact song and
artist matches are searched in the Music library, including cloud tracks
added to that library. Duplicate matches stop rather than choosing a random
version. Player state and track metadata are read back before reporting success.

On first use macOS may request **Automation** permission for the host
(Terminal or NeuroOS launcher) to control Music. Allow it if you want playback
control, or check System Settings → Privacy & Security → Automation. This is
separate from Accessibility and screen recording. Direct playback and track
lookup do not need screen recording or Ollama. With the optional native
Accessibility controller enabled, tracks not in the library get a best-effort
search and playback attempt in the signed-in Apple Music catalog. Catalog
availability, subscription, sign-in, and exposed Music controls vary; add the
song to your library for more reliable playback. A failed or wrong-track
readback never counts as success. No song downloads, account changes, store
purchases, or arbitrary generated scripts are enabled.

## NeuroOS v2.6 — native app discovery and installable macOS beta

Type or say **Open Music**, **Open the Notes application**, **List installed apps**,
or **Open the app called Pixelmator Pro**. The native router launches installed
Mac applications directly, without asking the language model. The installed-app
catalog discovers bundle names from system and user Application directories and
verifies the foreground bundle identity. **Open Notes and create a note** and
other named app tasks use the opt-in Accessibility controller rather than a
chat reply, where the app provides usable controls. In-app automation is
experimental and not universal.

New users can download the source and run `bash install-mac.command`. Setup
requests optional device permissions, configures a local model and creates a
per-user launcher. Existing users can run `python -m neuroos setup` followed by
`python -m neuroos launch`. This update also provides explicit public web
research, resume matching, selected local document tools, local preferences and
opt-in browser wake-word mode. See [macOS beta setup and capabilities](docs/public-beta.md).

## Run the simulator in 2 minutes

Python 3.10–3.12 recommended. From a clone of the repository:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m neuroos dashboard
```

Open the displayed loopback URL (normally `http://127.0.0.1:8765`). Choose a mission, select **Start mission**, and select **Auto-run** or **Single step**. The dashboard shows the virtual screen, target bounding boxes, latency, action trace, and session history. It never controls your real desktop and requires no API keys.

### Demo goals

```bash
python -m neuroos run "Create a note: NeuroOS is online"
python -m neuroos run "Calculate 12 * 8 + 5"
python -m neuroos run "Enable focus mode"
```

The deterministic planner supports those three task families (including disabling focus mode) and checks the sandbox state before declaring a mission complete. It is intentionally not a general natural-language model.

## Architecture

```mermaid
flowchart LR
    U[User goal] --> P[Planner]
    S[Desktop screenshot] --> V[Perception / OCR + GUI fusion]
    V --> P
    M[(SQLite outcome history)] --> P
    P --> A[Typed action]
    A --> G[Policy validation]
    G --> H{Live physical input?}
    H -->|Yes| R[Human approval]
    H -->|No| E[Sandbox / backend]
    R -->|Approved| E
    R -->|Declined| X[Stop]
    E --> C[Re-observe / verify]
    C --> V
    C --> M
    C --> D[Status and trace]
```

| Subsystem | Implementation |
|---|---|
| Perception | Original OpenCV geometry, Tesseract OCR and fusion; normalized labels and boxes for native mode |
| Planning | Deterministic sandbox planner, visual command baseline or optional local language/vision model |
| Execution | Explicit bounded click/move/type/press/wait actions; Retina coordinate conversion |
| Verification | Sandbox goal/state checks, native pointer checks, fresh observation, stale-target detection |
| Safety | Strict schemas, action and recovery budgets, mission-scoped authorization for bounded native workflows; per-action approval for general GUI input; failsafe |
| Memory | Local SQLite outcomes, session trace metadata and prior-run statistics; no persisted screenshots, goals or typed content in the audit log (automatic drafts are deliberate separate files) |
| Dashboard | Responsive loopback-only web interface; simulator by default, optional supervised desktop mode |
| Evaluation | Headless unit/integration tests, deterministic workload benchmark and multi-version CI |

## NeuroOS v2.5 — natural spoken WhatsApp sends

With `--personal-whatsapp` and a linked personal account, commands such as
`Open WhatsApp and send a message to Riya saying I will call you later`,
`Tell Riya on WhatsApp that I will be late`, and
`Send WhatsApp to Riya: Hello` route straight to the messaging adapter, not
the conversation model. A saved local alias or explicit international number
is preferred; otherwise the linked web client searches for an exact displayed
contact name. The adapter requires one unique visible matching title, matching
chat identity and a one-to-one Contact info panel containing one phone number
before dispatch. This search is best-effort and not a complete contact audit;
use a verified number if names are ambiguous. Dictated messages need no
second approval. If the user explicitly asks for an AI-written birthday or
similar message, NeuroOS composes it and asks for one review before sending
the approved text automatically. Missing details or authentication now produce
actionable errors instead of a conversational answer that cannot send.

The dedicated Chrome profile opens WhatsApp Web using the user's own linked
account; it is not automation of the native WhatsApp desktop window. Unverified
recipient, duplicate name, group results, a changed chat, existing different
draft, missing login, or uncertain send stop without an automatic retry. See
[WhatsApp setup](docs/whatsapp.md).

## NeuroOS v2.4 — longer in-app workflows and app handoffs

With the existing `--auto-plan --native-agent` launch flags, speak or type an
ordered workflow such as:

> Open Notes and create a note then write Study AI, then switch to Calendar and
> show this week, then return to Notes and show the note.

The coordinator keeps sequential steps inside their named app, automatically
activates and verifies subsequent apps, and supports returning to earlier apps.
Use `Agent: ...` for model-decomposed workflows across explicitly named apps.
The plan's native tool is opt-in and revalidates each requested app before input.
No per-step approvals for supported routines.

Each native task has a 24-action / four-minute budget (checked between actions).
The scoped controller supports advertised menu actions, selection, navigation,
empty-field writes, and appends to unchanged text it created in that task.
Text and selection are read back after input. Eligible navigation presses may
rebind to up to four newly observed windows of the same app; unexpected focus
changes and dialogs stop the task. Final goal completion remains a model
assessment. App and window compatibility varies, and generic automation excludes
sensitive apps and actions. These features have headless mock coverage, not
live macOS validation. See [native agent setup](docs/native-agent.md).

## NeuroOS v2.3 — multi-task coordinator and contextual shopping navigation

Give one spoken or typed request containing up to eight explicit tasks. NeuroOS
routes each clause to a browser navigator, a native macOS app controller, a
local AI planning worker, or another supported desktop tool. It executes the
queue in order: native GUI work cannot safely compete for one foreground window.
With `--auto-plan --native-agent`, supported mixed plans need no per-step approval.
Exact personal WhatsApp sends can also run in explicit queues as of v2.7.

Examples:
- `Open YouTube, Amazon, GitHub and LinkedIn in Chrome`
- `Open Amazon and I want to buy shirts` (opens Amazon India search results)
- `Open Amazon and search for shirts, then open YouTube and search for Python tutorials`
- `Control Notes: create a new note; Control Calendar: show this week; Open Amazon and find shirts`
- `Create a to-do list for tomorrow and open Calendar`

Every website receives its own OS launch request; a failed website does not
drop later destinations. The browser determines tab/window placement and page
load; neither is verified by dispatch alone. Direct search routes cover Amazon,
Flipkart, YouTube, Google, GitHub and Wikipedia. Other known sites or an explicit
domain use a domain-limited Google search. Shopping is browsing only; no
checkout or purchase. Native tasks remain app-scoped and depend on accessible
controls and model reliability, not universal device automation. Ordered
multi-app missions stop on an unconfirmed failure and report tasks not run.

## NeuroOS v2.2 — native macOS app control and personal WhatsApp

The new opt-in Accessibility loop lets a local model perform a bounded sequence
of actions inside the named macOS app's focused window without per-action
approval. Use `Control Notes: Create a new note and write NeuroOS is online`.
It stops on changed targets, unsafe/unsupported controls, dialogs, or uncertain
outcomes. This is an experimental app-scoped agent, not arbitrary control of
every application.

A separate opt-in personal WhatsApp sender uses a dedicated linked WhatsApp Web
session to send one exact user-commanded message if the recipient and UI controls
can be verified. Sign in once with `python -m neuroos whatsapp-login`; use
`--personal-whatsapp` at dashboard launch. The Business API and click-to-chat
draft workflows remain available. Read [native agent setup](docs/native-agent.md)
and [WhatsApp setup](docs/whatsapp.md). Live Mac/WhatsApp tests remain required.

## NeuroOS v2.1 — automatic task plans and WhatsApp

Launch the desktop dashboard with `--auto-plan` to run supported routine AI
plans without a second approval. Save WhatsApp contact aliases locally, then
open a pre-filled chat for an exact recipient or ask the AI to compose a draft.
In the original draft-only workflow, the user presses Send; v2.2 adds the optional personal sender above. An optional official
Business Cloud API integration supports actual single-message sends from a
configured business number to authorized recipients, with review by default
or explicit opt-in for exact commands. See [WhatsApp setup and examples](docs/whatsapp.md).

## NeuroOS v2.0 — local desktop companion

The same automatic dashboard now adapts to macOS, Windows and Linux. It discovers
installed application names, opens apps and websites, answers questions, and can
turn a complex goal into a validated multi-tool plan. See the
[cross-platform setup and capabilities](docs/cross-platform.md).

Try: `List installed apps`, `Prepare a presentation on computer science history`,
`Create a to-do list for today and tomorrow`, or
`Agent: open Calendar, prepare a study plan and search YouTube for neural networks`.
Complex plans require one review by default; optional `--auto-plan` skips review for validated routine non-message plans. Generated Markdown documents, checklists and HTML
slide decks are real files under `memory/artifacts/` and can be downloaded from the
mission result. Search opens results; it does not read those pages.

Each device must run its own local companion. A hosted webpage cannot by itself
control a visitor's installed apps. This is a local desktop prototype, not yet a
public hosted service, mobile app or unrestricted computer-use agent.

## Real macOS dashboard: automatic mode

Read [macOS setup and safety](docs/macos.md). Automatic launches and planning require the Mac application bridge but not Screen Recording or Accessibility. The full visual adapter requires the optional desktop dependencies, Tesseract and appropriate permissions.

```bash
brew install tesseract
python -m pip install -r requirements-desktop.txt
python -m neuroos doctor
python -m neuroos dashboard --mode desktop --port 8767
```

**Start authorizes a deterministic supported mission.** AI-generated multi-tool plans require one full-plan review. There are no per-action approval prompts, focus switching countdowns or model-generated screen clicks in automatic mode. The dashboard launches the applicable app automatically.

| Goal examples | Native behavior |
|---|---|
| `Write a note: Hello, I am NeuroOS` | Create a unique UTF-8 text file and open it in TextEdit |
| `Type "Hello NeuroOS" into the open document.` | Create a fresh draft with the exact quoted content (never modify an existing document) |
| `Calculate 12 * 8 + 5` | Open Calculator, send bounded arithmetic input and independently calculate expected result |
| `Open Finder` | Launch the installed application |
| `Write three lines about neural networks` | Answer directly in dashboard using the local model |
| `Write a note about neural networks` | Generate and open a new local TextEdit draft |
| `Open YouTube, GitHub and LinkedIn in Chrome` | Send three websites to Chrome in one batch |

Supported app launches include TextEdit, Calculator, Finder, Calendar, Notes, Safari, Chrome, VS Code, Spotify, and other installed Mac apps by their names. Websites and web searches launch in the default browser. Drafts are private new files under `memory/drafts/` and remain until you choose to remove them; they are not part of the audit database. Preview capture is limited to draft and calculator workflows. Press Stop to prevent new actions; completed changes are not undone.

**Permissions:** Automatic mode starts without Screen Recording or Accessibility permission. Questions, app/website launches, and new draft files still work. Screen previews require confirmed Screen Recording access; Calculator keyboard input requires confirmed Accessibility access. Without keyboard access, arithmetic is computed in the dashboard. Supervised visual mode continues to require its original permission checks.

### Voice commands (v1.4)

Open the dashboard in Chrome. Click **Speak command**, grant microphone access if prompted, and speak one command in English. A completed final transcript authorizes a supported mission automatically when **Run automatically after speech** is checked (the default in automatic desktop mode). Uncheck it to review the transcript before pressing Start. Click **Cancel listening** to abort.

Examples:

- "Open YouTube"
- "Open Spotify" (if installed)
- "Open Xcode" (if installed)
- "Open GitHub"
- "Open example dot com"
- "Search YouTube for Python tutorials"
- "Search the web for AI internships in India"
- "Calculate 12 times 8 plus 5"
- "Write a note that says NeuroOS is online"

Voice uses the browser's Web Speech recognition service; depending on the browser, audio may leave the Mac and internet may be needed. NeuroOS does not store audio. Listening is push-to-talk only, times out after 20 seconds, and aborted/failed/incomplete speech never executes. The browser/OS may still require one-time microphone authorization. If voice recognition is unavailable, type the goal or use macOS Dictation in the goal box. In demo and supervised mode voice only fills the goal box.

### Conversation and multiple launches

NeuroOS distinguishes explicit desktop tasks from normal questions and creative requests. With Ollama configured, ask "What is machine learning?", "Give my sister best wishes", or "Write three lines about Python". The answer appears in the dashboard rather than opening TextEdit. Follow-up questions can use the last three conversational exchanges, within the small local model's context budget. The last six exchanges are held in process memory for display, not persisted in SQLite. **Clear session & chat** removes them. The model cannot browse the web or read personal files in this mode; it may make mistakes or have outdated knowledge.

For website/app lists, say "Open YouTube, GitHub and LinkedIn", "Open Spotify and VS Code", or "Open YouTube in one tab and GitHub in another tab". Up to eight targets per mission are accepted. Each website URL is dispatched individually to the default browser or named browser (e.g. "in Chrome"). The browser determines tab/window placement and site loading; NeuroOS reports dispatch, not verified web content. No additional mission authorization is needed.

Replies to spoken requests are read aloud when **Speak replies to voice commands** is checked. You can mute speech, or use **Read aloud** on a result. Browser speech synthesis availability and voice providers vary; local voices are preferred where available. Text always remains available even if audio fails.

### Open websites by name (v1.5)

Say "Open Amazon" (Amazon India by default), "Open the website of Khan Academy", "Open Stack Overflow in Chrome", or a full HTTPS domain such as "Open example dot org". Known sites launch immediately; an unfamiliar name is checked against installed Mac apps and then the public Wikidata directory for a unique exact name/alias and official website (P856). The app sends only the requested website name to Wikidata; no API key or extra software is required. Explicit "open app Xcode" never falls back to web; explicit "open website Xcode" skips the installed-app lookup.

Directory data is publicly edited, not proof of identity or security. If the name is ambiguous, missing, offline or the returned site is unsuitable, NeuroOS opens Google search results for the requested name instead of guessing a domain. Check an unfamiliar domain before entering credentials or payment details. Web launches require browser/internet access and report dispatch rather than page-load verification. Discovered websites can be batched with known URLs. Browser tab placement is controlled by the browser.

### Optional local AI answers and drafting

Quit any already-running Ollama server, then start it in local-only mode (see [Ollama's local-only configuration](https://docs.ollama.com/faq)):

```bash
OLLAMA_NO_CLOUD=1 ollama serve
```

In the NeuroOS environment, after downloading a local model:

```bash
ollama pull qwen2.5:3b
python -m neuroos doctor --model qwen2.5:3b
python -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767
```

Automatic exact-text, app-launch, web navigation and arithmetic missions **do not depend on LLM output**. The model generates conversational replies, draft text and structured multi-tool proposals. Only validated catalog tools can run after the user reviews the proposed plan; no arbitrary model-generated commands are executed. Screen content is not sent to the model in automatic mode.

### Supervised general GUI mode

For more open-ended visual commands, retain manual action review:

```bash
python -m neuroos dashboard --mode desktop --supervised --model qwen2.5:3b --port 8766
```

This uses vision/OCR target selection, a focus-switch countdown, freshness checks and per-action human approval. The terminal command interface (`python -m neuroos run ... --mode desktop`) also remains supervised. Add `--vision` only with `--supervised` and a local image-capable model. Native results remain experimental and must be tested on your Mac.

Automatic mode is deliberately limited to the supported application workflows. It does not execute arbitrary commands, delete files, transact online or change security settings. Explicit selected TXT/MD in-place edits are supported with a backup; ordinary drafts never overwrite existing documents. Messaging requires dedicated senders or a user-linked Shortcut as described above. Unsupported direct operations are rejected; generated plans explicitly list unfulfilled parts of a request.

## Evaluation

```bash
python -m unittest discover -s neuroos_tests -v
node --test neuroos_tests/test_voice.js
python -m neuroos.benchmark --repetitions 10
```

See [validation and benchmark results](docs/evaluation.md) for the measured sandbox workload and explicit limitations.

## Repository structure

```text
neuroos/             # v1 agent runtime, schemas, policy, planners, backends
  web/               # Local simulator and real desktop dashboard (HTML/CSS/JS)
  benchmark.py       # Repeatable performance evaluation
neuroos_tests/        # Headless runtime and HTTP integration tests
perception/          # Original Day 1–4 CV, OCR and GUI detection
actions/             # Original input controllers and mapping
agents/              # Original Day 5 prototype agents
tests/               # Original manual desktop demonstrations/benchmarks
docs/                # Setup, architecture, validation and example screenshot
```

The earlier Day 1–5 prototypes are retained for historical context. Use `python -m neuroos` for the integrated v1 runtime. The original `tests/` include interactive desktop demonstrations; use the separate `neuroos_tests/` suite for safe headless automation.

## Limitations and next research milestones

- Simulator signals are synthetic, not computer-vision inference. Real OCR and GUI fusion use the native adapter.
- Native macOS input, app launch behavior, screen permissions, Tesseract and Ollama need target-hardware validation; no real-world performance claims are made. Real-mode controller tests use a mocked Mac.
- Visual target identification is heuristic; a screen change or ambiguous label may stop the agent. Native typing is ASCII-only and primary-display-only.
- Send authorizes supported automatic workflows; arbitrary general visual actions still require per-action approval. There is no unrestricted system control, credential access, shell tool or file deletion tool. Visual guards are best-effort, not comprehensive security guarantees.
- Memory is structured outcome retrieval, not semantic/vector RAG. A learned GUI detector, multimodal policy training and cross-application benchmark remain future research.

**Author:** Aditya Rao
