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

## Native Floki Wake — My Mac mode

The native **Floki** window includes **My Mac**, a separate local-app controller
from the isolated browser and terminal worker. In Auto, say an exact installed
application name: “Floki, open Calculator” or “Floki, open TextEdit and write a
short note about my project.” Successful app launches are checked against the
running app identity. Common launch aliases such as Chrome and VS Code are
supported. Floki switches to My Mac for follow-up requests in the chosen app.
Switch back to Auto or a different mode for ordinary chat, research or coding.
New chat forgets the selected app. No dashboard opens for native tasks.

* App launching works without Accessibility. On the first in-app task, grant
  **Floki Wake** Accessibility in System Settings → Privacy & Security →
  Accessibility, then repeat the request. Rebuilding an ad-hoc signed app may
  require granting permission again. Do not grant Full Disk Access or disable
  macOS security protections.
* Floki observes the selected app's focused window and exposed menu controls
  using Apple's Accessibility API. Direct unique “click LABEL” and “type TEXT”
  commands bypass the model. General tasks use the configured local Ollama
  model and a bounded sequential observe/plan/act loop. The planner receives
  bounded labels and values from the selected app; close sensitive documents
  and use a trusted local-only model server. The managed service disables
  Ollama cloud features; do not substitute a remote or cloud-backed server.
* Calculator arithmetic controls and writing into an empty TextEdit field
  (with a writing instruction) can proceed without review. Other supported
  presses, scroll actions and field replacements require a local exact-action
  approval sheet. A changed app/window/control, denied permission, declined
  approval, invalid plan or uncertain dispatch stops the task. Stop cancels
  subsequent actions, not changes that already occurred.
* Floki can launch protected apps on request but does not automate terminals,
  script editors, security/settings apps, password managers or other restricted
  targets. Secure controls and detected sensitive content are excluded.
  There is no host shell executor, unrestricted keyboard injection, or remote
  Mac-control endpoint. See the visual controller below for restricted process-addressed input. Existing sandbox terminal tools remain separate.
* App compatibility depends on accessible controls. Custom-rendered canvases,
  non-running apps installed outside the standard Applications folders, modal dialogs without
  accessible windows, complex editing and unsupported accessibility actions
  may need manual input. The native controller verifies successful launches
  and text replacement; other actions report acceptance and use the new app
  observation to assess results. It cannot guarantee semantic task completion.
  The visual controller below allows up to 24 actions per stage, 48 in a multi-app workflow. App labels and documents are
  untrusted. Approve only intended actions, especially in signed-in apps.
  Mac tasks are foreground user-present sessions; they do not resume after quit.

### User-present acceptance test

1. Minimize Floki and say “Floki, open Calculator.” Verify Calculator opened.
2. Say “Floki, click 7” (or its exact accessible label). Grant Accessibility if
   prompted and repeat. Check the calculator changes.
3. Say “Floki, open TextEdit”, create a blank document if needed, then
   “Floki, type Hello from Floki.” Check the document contains that exact text.
4. Select an existing field and request a replacement. Decline the review;
   verify the original text remains. Repeat, approve, and verify the new text.
5. Request a non-trivial task and stop Floki midway. Verify no later actions
   execute. Use Auto to return to normal conversation.

CI builds the signed-local native app, runs parser and policy self-tests, and
opens the real Calculator on a disposable macOS runner. It does not edit TCC
or claim to test microphone recognition or privileged AX input on your Mac.

## Native visual and voice app control

The My Mac controller now resolves applications from a fresh scan of the standard
Applications folders and your Desktop (including application aliases), running
apps and Spotlight's local application index. Newly installed apps do not need a
hard-coded integration. Duplicate names require disambiguation, and Spotlight
may need time to index an unusual location. Floki launches the verified bundle
using NSWorkspace, not a model-supplied command.

On macOS 14 or newer, grant Floki Wake **Screen & System Audio Recording** in
Privacy & Security as well as **Accessibility**, **Microphone** and **Speech
Recognition**. The first in-app task can request Screen Recording. The menu bar
also has **Enable Mac visual permission…**. Floki captures only the selected
foreground application's ordinary window through ScreenCaptureKit. The Apple
Vision framework recognizes visible text locally. When installed, the local
`qwen2.5vl:3b` model receives the bounded window image for pixel-level planning (or the already-installed local Gemma 3 4B vision model if Qwen is absent):

```bash
FLOKI_INSTALL_VISION=1 bash deployment/macos/update-voice.sh
```

The extra model requires a multi-gigabyte download, disk space and enough RAM.
Without it, Floki still uses Accessibility and local OCR-target actions; the
text model never receives raw screenshot bytes. Only local Ollama receives
vision data, and Floki does not use cloud image APIs. Run a trusted local-only
Ollama service. Sensitive detected windows and secure input are blocked, but
OCR and heuristic filtering are imperfect; avoid confidential content.

Supported physical actions include clicking a unique OCR text label, pixel
click/double-click, drag, scroll, literal Unicode text and a limited set of
navigation/editing shortcuts. The visual model is needed for arbitrary pixel
planning, not for exact OCR-label clicks or direct keyboard requests. Each
physical action is scoped to the verified foreground process and window,
reviewed, re-observed and checked for changes before dispatch. No global HID
fallback, clipboard access, arbitrary scripts, unrestricted hotkeys or TCC
bypass. Protected apps and security dialogs remain blocked. Some custom apps
ignore process-addressed input events; Floki stops or reports uncertainty
rather than escalating to global input.

Explicit app sequences such as “Open TextEdit and type Hello then open
Calculator” run up to four stages, with a maximum of 24 actions per stage and
48 total. Stage results are labeled observations, not guaranteed completion.
My Mac stays selected for follow-up commands. **“Floki stop”** is an emergency
interrupt in the native window: it works while capturing a command, starting a
task, awaiting approval, planning, controlling apps, and speaking a reply.
There is no need to open the webpage or press Finish. The mic stays on-device in
stop-only mode during speech and request admission. The Stop button uses the
same path. Pending approvals and future steps are discarded; long typed input
yields between complete key pairs. The native window immediately returns to
wake-word listening, and local model connections are interrupted. A durable
request ID prevents an overtaken admission from starting after cancellation.
If the backend is disconnected, the UI retries cancellation before admitting
new work. Already-dispatched clicks, text, sent messages, calls, or external
effects are not undone; worker tools already inside an operation cancel at a
safe boundary. The command applies to the current native voice workflow, not
unrelated independently scheduled jobs. Speech recognition latency and the
microphone's pickup of speech during playback depend on the Mac and its audio
devices. App focus changes, screen sleep and user-session changes stop Mac work.

### Hands-free review and communication

Say “Floki, open WhatsApp” (if the native app is installed and signed in).
Then say “Floki, send a text to Alex saying I'll be there at five” or
“Floki, video call Alex”. Floki attempts to find the named contact and compose
the requested action through the app's accessible/visual UI. A recognized
Send or Call control requires explicit communication intent and visible
recipient/message evidence; if uncertain Floki stops. Other physical actions
are also individually reviewed, and the approval sheet displays the exact
operation, goal, observed context, and window screenshot with click markers
when available. Continue only when the actual recipient, message and control
are correct. These are UI-driven workflows, not private WhatsApp APIs or
guaranteed provider-specific integrations.

For a hands-free review, say the exact one-time phrase displayed and spoken
by Floki, for example “Floki approve amber cedar river” (real phrases are
random, expire after 90 seconds and are single-use). Say “Floki cancel” to
reject. A bare “yes” never approves. The recognizer pauses while Floki speaks;
voice approval is a user-present confirmation, NOT authentication or speaker
verification. Anyone near the microphone could repeat the phrase. Disable
**Voice action approvals** in the menu bar and use the click approval if other
people can hear your Mac. Do not leave the microphone and unlocked app
unattended. Floki cannot sign into apps, bypass their permissions, access secure
fields, or silently initiate sensitive external actions.

### Additional acceptance checks

1. Install or copy a harmless app into Desktop or Applications, say “Floki,
   open [exact app name]” without restarting Floki, and verify the launched app.
2. In a scratch document, test “Floki, click [unique visible label]” and
   “Floki, press tab”, accept one exact voice challenge, and check the state.
3. Decline a proposed visual click. Repeat, change the window during review,
   then approve; changed content must prevent dispatch.
4. Try the explicit two-app sequence above. Say “Floki stop” during a task.
   Repeat during speech output, an approval dialog and task submission. Check
   that Floki returns to listening, no later actions dispatch, and a new
   “Floki, calculate 6 times 7” command works. Use a harmless scratch app.
5. In a signed-in messenger, send a harmless test message to yourself or a
   consenting test contact. Check the recipient and exact text before approving.
   Do not test by contacting anyone without authorization.
6. Test calls only with a consenting contact. Verify the call screen before
   reporting success.

CI tests the actual native build, real Calculator launch, Apple Vision OCR on
a rendered image, action validation, review freshness, voice phrase parsing,
and local planner/API contracts. The push workflow independently exercises the real local Qwen and Gemma 3 vision models with a synthetic image-only window, with no OCR answer supplied. Local vision inference has a 150-second safety deadline (the native app remains cancellable). Cold starts on CPU can take substantially longer than direct native actions. It cannot grant or bypass your Mac's
Accessibility, Screen Recording, microphone or account permissions. Live
messaging, calling and arbitrary app compatibility require user-present testing.


## Repeatable Mac update and acceptance

Run the following as the signed-in user from the existing managed checkout,
after finishing or cancelling active jobs:

```sh
git fetch origin
git switch agentic-os-phase-1
git pull --ff-only origin agentic-os-phase-1
FLOKI_INSTALL_VISION=1 bash deployment/macos/update-voice.sh
bash deployment/macos/verify.sh
```

The verifier checks the native window, emergency-stop parser and handler,
real Calculator launch, local Apple Vision OCR, service status, public-web
citations, real isolated browser and terminal, core tests, the configured
Ollama model, supported installed vision model and the native client's
calculation through the running worker. Tests requiring other infrastructure
remain explicitly skipped. `--native-only` intentionally does not exercise
Docker, model inference or the dashboard. Do not run while operating Floki.

Click the Floki menu bar item and choose **Mac permission status…** to see
the actual current permission states from the native app. **Enable
Accessibility…** asks macOS to show the grant prompt. If not already listed,
add the exact Floki Wake.app path shown in the status report to System
Settings → Privacy & Security → Accessibility. System Settings remains the
authority: Floki never grants its own permissions. Enable visual permission
only if you want the app to inspect the selected window. Reopen Floki after
granting permissions, especially after a rebuild. Actual microphone pickup,
window access, WhatsApp calling and message delivery require user-present
acceptance with a harmless test app or consenting contact; no automated
test sends your real contacts messages.
