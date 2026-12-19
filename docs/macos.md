# macOS setup, operation and limitations

## Hardware and software

The demo is lightweight and works with only Python and Pillow. For an Apple Silicon Mac with 8 GB RAM, start with the simulator; local model inference is optional and can consume substantial memory. Favor small quantized text models and test model latency before adding a vision model. No GPU performance claims are made.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-desktop.txt
brew install tesseract
tesseract --version
python -m neuroos doctor
```

Grant **only your terminal application** the macOS permissions needed for Screen Recording and Accessibility, under System Settings → Privacy & Security. Restart the terminal if required. Avoid granting permissions to unrelated applications.

## Automatic missions (v1.5)

Running the desktop dashboard without `--supervised` enables automatic missions. Screen Recording and Accessibility are not required at startup in v1.4.1; missing access disables only the corresponding feature. Calculator returns an internally evaluated answer without keyboard input if Accessibility is unavailable. Visual previews are not captured without confirmed Screen Recording access. The supervised mode and its permission checks are unchanged:

```bash
python -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767
```

Click Start once and let NeuroOS open the app. No focus switching or additional application-level approval is required for supported tasks.

- `Write a note: Hello, I am NeuroOS`: creates a unique private text file in `memory/drafts/` and opens it in TextEdit. Older files are untouched.
- `Calculate 6 * 7`: opens Calculator, checks the foreground identity before each restricted arithmetic key and calculates the expected result independently.
- `Open Finder`: launches an installed app without recording its private contents.
- `Draft a short note about Python`: uses the installed local model for plain text only.

Keep the dashboard and Ollama running. Return to the dashboard after the mission to inspect its timeline/result. If TextEdit cannot be opened, inspect the verified draft path, not another retry. Stop prevents future actions; it cannot undo completed actions or remove a draft. Drafts are deliberately persisted outside the audit database. The screenshot preview is in memory and is available only for eligible missions. macOS may still require its own initial OS-level permissions.

The automatic workflow scope is intentionally narrow: no arbitrary screen clicks, sending messages, executing commands, changing security settings, deleting files, or editing existing documents.

## Voice input

Open the dashboard in Chrome and click **Speak command**. Approve the browser microphone prompt; macOS may also require Chrome under System Settings → Privacy & Security → Microphone. The microphone does not listen in the background. In automatic mode a completed voice command runs once with no further app-level approval; deselect **Run automatically after speech** to review first. In supervised or demo mode, speech fills the editor only.

Say "Open YouTube", "Open Spotify", "Open Xcode", "Go to example dot com", "Search the web for AI internships in India", or "Write a note that says hello". App names must be installed; website navigation is HTTPS only. NeuroOS launches the site in the default browser and reports dispatch, not successful page load. Browser speech recognition may use an external provider and require internet; no audio is stored by NeuroOS. Use typing or macOS Dictation if the browser does not support speech recognition, denies permission, or reports a network error.

## Conversational and batch requests

With the local Ollama model running, ask a normal question or request a greeting (e.g. "Give my sister best wishes"). NeuroOS answers in the result panel and, by default, reads responses to voice commands aloud using the browser's speech synthesizer. Uncheck **Speak replies to voice commands** to mute. Browser audio may be unavailable; use **Read aloud** or read the visible response. The last six exchanges are temporary conversation memory (the latest three are offered to the model, with bounded context). Clear session & chat resets that memory. Conversational replies cannot execute actions, access personal files, send messages or retrieve live facts.

Say "Open YouTube, GitHub and LinkedIn in Chrome" to send up to eight websites/apps in one mission. Website URLs are validated and dispatched individually to the browser; the browser decides whether to open them in tabs or windows, and the agent reports dispatch rather than page load. A compound command that mixes website launches with unsupported system actions is rejected before execution.

## Website name discovery

Say "Open Amazon", "Open website Khan Academy", "Open Stack Overflow in Chrome", or a full HTTPS address. NeuroOS resolves installed application names first for ambiguous requests and finds unfamiliar website names through Wikidata when a unique directory match exists. Only the site name is sent to the public directory. If a lookup fails or is ambiguous, it opens a search page instead of selecting a guessed destination. Confirm the domain before entering sensitive information. Amazon defaults to the India storefront; say "Open Amazon dot com" for the US site.

## Supervised GUI mode

```bash
python -m neuroos dashboard --mode desktop --supervised --port 8766
```

1. Open a **new blank TextEdit document**. Do not open personal documents or signed-in sensitive services.
2. On the dashboard enter `type Hello NeuroOS`, then click **Start mission**.
3. During the five-second countdown, switch to TextEdit and focus the blank document. Keep it visible until the capture and planning complete (several seconds).
4. Return to the dashboard. It shows a saved-in-memory preview of the captured display, recognized targets, app name and proposed action. Review them; decline if anything is unexpected.
5. Click **Approve and switch app**, and return to the **same** TextEdit document before the countdown ends.
6. Inspect the document: the text should appear. Native results are reported, not semantically verified by the agent.
7. To cancel, click **Stop** before dispatch or use the PyAutoGUI corner failsafe; already-sent input cannot be undone. **Clear preview / reset** clears the screenshot from dashboard memory.

The dashboard uses a fixed loopback URL, not a public service. Use it only on a trusted local machine. Screenshot previews and OCR text remain in local process/browser memory until cleared or the server closes (other local processes could read the loopback dashboard). Do not capture confidential screens. The real-mode control loop stops if the foreground application mismatches the approved preview. The stale-screen guard is conservative but imperfect.

Run `python -m neuroos doctor --capture` for a read-only capture diagnostic. Add `--switch-delay 8` to the dashboard command if you need more time to switch apps.

## Alternative terminal test

1. Close confidential applications and open a scratch test app with an obvious visible text label.
2. Run `python -m neuroos run "move to LABEL" --mode desktop`, replacing LABEL with that visible label.
3. Press Enter and switch to the target app during the five-second countdown.
4. The agent captures the primary display and prints a proposed action with a visual label; review it before approving.
5. Switch to the terminal, type only `y` if you explicitly approve that exact action, and return to the same target app within five seconds.
6. NeuroOS captures a fresh screenshot and rejects changed/ambiguous targets. A mismatch may trigger a bounded re-observation and a new proposal. It never retries an uncertain dispatch automatically.
7. Move the pointer to a screen corner to trigger PyAutoGUI's failsafe, or interrupt the terminal with Ctrl+C. Declining an action stops the run.

Native screen guards are conservative but imperfect. Avoid layout changes, animation, dashboards, confidential windows and sensitive services; do not use live mode for irreversible or external transactions. The screenshot is captured locally when live mode is enabled. Without `--vision`, the local model sees detected text and geometry; with `--vision`, it also sees a resized screenshot. Neither is stored in the SQLite audit log.

## Optional local model

Install Ollama separately. Disable cloud functionality according to [the Ollama FAQ](https://docs.ollama.com/faq): quit an already-running Ollama server, then start `OLLAMA_NO_CLOUD=1 ollama serve` in a separate terminal (or configure local-only mode permanently). Download a local model with `ollama pull qwen2.5:3b`. Confirm the installed model with `python -m neuroos doctor --model qwen2.5:3b`. Use an installed local model, not a cloud-tagged model or proxy.

```bash
python -m neuroos dashboard --mode desktop --supervised --model qwen2.5:3b --port 8766
```

Confirm you have an installed image-capable model if using `--vision`. NeuroOS POSTs to the fixed loopback address `127.0.0.1:11434/api/chat`; the user controls the local server and it may have its own behavior or logging. The model receives user goals, element labels, recent in-memory trace, and aggregate previous outcomes. Never expose secrets in the task or screen.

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

Resetting the simulated desktop clears the virtual state, not the audit history. Resetting native mode clears the in-memory preview, not actual desktop state. The audit database defaults to `memory/neuroos.sqlite3`. To use temporary memory, provide `--memory :memory:`. Delete the database manually only if you want to clear your own local history.


### Multi-task and shopping commands (v2.3)

Use the existing dashboard launch command with `--auto-plan --native-agent`.
Say “Open Amazon and I want to buy shirts” to open the product results directly;
“Open Amazon USA and search for blue shirts” selects the US store. No items are
ordered. Say “Open Amazon and find shirts, then open YouTube and search for Python”
to queue both searches. Use “Control Notes: create a new note; Control Calendar:
show this week” for independently scoped native app tasks. Quoted text remains
literal, and unquoted note/message bodies are never split into extra commands;
keep explicit WhatsApp sends separate.

The dashboard reports each task's disposition. Browser dispatch is not evidence
of a loaded page; tab/window behavior depends on your browser. A failed website
in a launch list won't prevent other launch requests, while ordered multi-app
missions stop at unconfirmed failures. Native Accessibility work is sequential
and requires the app to expose compatible controls.
