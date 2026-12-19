# macOS setup, operation and limitations

## Hardware and software

The demo is lightweight and works with only Python and Pillow. For an Apple Silicon Mac with 8 GB RAM, start with the simulator; local model inference is optional and can consume substantial memory. Favor small quantized text models and test model latency before adding a vision model. No GPU performance claims are made.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-desktop.txt
brew install tesseract
tesseract --version
```

Grant **only your terminal application** the macOS permissions needed for Screen Recording and Accessibility, under System Settings → Privacy & Security. Restart the terminal if required. Avoid granting permissions to unrelated applications.

## First live test

1. Close confidential applications and open a scratch test app with an obvious visible text label.
2. Run `python -m neuroos run "move to LABEL" --mode desktop`, replacing LABEL with that visible label.
3. Press Enter and switch to the target app during the five-second countdown.
4. The agent captures the primary display and prints a proposed action with a visual label; review it before approving.
5. Switch to the terminal, type only `y` if you explicitly approve that exact action, and return to the same target app within five seconds.
6. NeuroOS captures a fresh screenshot and rejects changed/ambiguous targets. A mismatch may trigger a bounded re-observation and a new proposal. It never retries an uncertain dispatch automatically.
7. Move the pointer to a screen corner to trigger PyAutoGUI's failsafe, or interrupt the terminal with Ctrl+C. Declining an action stops the run.

Native screen guards are conservative but imperfect. Avoid layout changes, animation, dashboards, confidential windows and sensitive services; do not use live mode for irreversible or external transactions. The screenshot is captured locally when live mode is enabled. Without `--vision`, the local model sees detected text and geometry; with `--vision`, it also sees a resized screenshot. Neither is stored in the SQLite audit log.

## Optional local model

Install and start Ollama separately, and confirm you have an installed image-capable model if using `--vision`. Use a local model, not a cloud-tagged model or a proxy. NeuroOS POSTs to the fixed loopback address `127.0.0.1:11434/api/chat`; the user controls the local server and it may have its own behavior or logging. The model receives user goals, element labels, recent in-memory trace, and aggregate previous outcomes. Never expose secrets in the task or screen.

```bash
python -m neuroos run "Open the visible note editor and type Hello NeuroOS" \
  --mode desktop --model YOUR_LOCAL_MODEL --max-steps 12
```

Use `--vision` only if your local model supports images. Without a model, native mode is a simple visual command planner.

## Troubleshooting

| Symptom | Suggested check |
|---|---|
| Module not found | Activate the virtual environment and install desktop requirements |
| Tesseract not found | Run `tesseract --version` and confirm Homebrew's bin directory is on PATH |
| Screenshot black or permission error | Check Screen Recording permission and relaunch your terminal |
| Pointer refuses to move | Check Accessibility permission and whether the pointer is in a failsafe corner |
| Target not found | Maximize the target app, use a clearly readable label and avoid duplicates |
| Changed desktop rejected | Return to the same app, wait for animation to settle and approve the fresh proposal |
| Local model unavailable | Check the local server/model name; try the deterministic baseline first |
| Native input dispatched | Verify in the app yourself; only the sandbox gives independently verified goal completion |

Resetting the simulated desktop clears the virtual state, not the audit history. The audit database defaults to `memory/neuroos.sqlite3`. To use temporary memory, provide `--memory :memory:`. Delete the database manually only if you want to clear your own local history.
