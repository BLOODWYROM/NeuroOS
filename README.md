# NeuroOS — Autonomous Desktop AI Agent

**NeuroOS is a local-first desktop-agent research project** that observes a computer interface, reasons about a goal, proposes a structured action, validates it, and re-observes the resulting state. It includes a safe virtual desktop for reproducible demonstrations and an opt-in macOS adapter that extends the original OCR/GUI pipeline.

![Virtual desktop after the agent calculates 12 * 8 + 5](docs/calculator-demo.png)

## Run it in 2 minutes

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
| Safety | Strict schemas, action and recovery budgets, per-action approval for live input, PyAutoGUI failsafe, no shell execution tool |
| Memory | Local SQLite outcomes, session trace metadata and prior-run statistics; no persisted screenshots, goals or typed content |
| Dashboard | Responsive loopback-only web interface; no cloud services or real desktop access |
| Evaluation | Headless unit/integration tests, deterministic workload benchmark and multi-version CI |

## Native macOS mode (experimental)

Read [macOS setup and safety](docs/macos.md) first. Native mode is opt-in; it requires Screen Recording and Accessibility permissions, Tesseract and the optional desktop dependencies. Native execution always asks you to approve each input action. Use a non-sensitive test window, not an account or terminal containing private information.

```bash
brew install tesseract
python -m pip install -r requirements-desktop.txt

# Start with a harmless visual command, with a target app visible.
python -m neuroos run "move to Settings" --mode desktop
```

The visual command baseline recognizes `move to LABEL`, `click LABEL`, `type TEXT` and `press KEY`. It does not automatically interpret arbitrary goals.

### Optional local AI reasoning

Start a local Ollama server and download a model that fits your available RAM. Replace `YOUR_LOCAL_MODEL` with an installed model name.

```bash
python -m neuroos run "Open the visible note editor and type Hello NeuroOS" \
  --mode desktop --model YOUR_LOCAL_MODEL
```

A text model receives OCR and target geometry; add `--vision` only with an installed image-capable model to include a resized screenshot. The inference adapter uses localhost only. No API keys, hosted model or automatic cloud upload are required. Model output is untrusted and schema-validated. Local models may hallucinate; the human approval gate is mandatory and semantic goal completion in native mode is **reported, not independently verified**.

## Evaluation

```bash
python -m unittest discover -s neuroos_tests -v
python -m neuroos.benchmark --repetitions 10
```

See [validation and benchmark results](docs/evaluation.md) for the measured sandbox workload and explicit limitations.

## Repository structure

```text
neuroos/             # v1 agent runtime, schemas, policy, planners, backends
  web/               # Local simulator dashboard (HTML/CSS/JS)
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
- Native macOS input, Tesseract and Ollama need local hardware validation; no native/real-model benchmarks are claimed.
- Visual target identification is heuristic; a screen change or ambiguous label may stop the agent. Native typing is ASCII-only and primary-display-only.
- Live actions require human approval; there is no unattended agent, credential access, shell tool or file deletion tool. Visual guards are best-effort, not comprehensive security guarantees.
- Memory is structured outcome retrieval, not semantic/vector RAG. A learned GUI detector, multimodal policy training and cross-application benchmark remain future research.

**Author:** Aditya Rao
