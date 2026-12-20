# NeuroOS 3.0 — native personal assistant beta

This release adds personal-assistant features to the existing Mac desktop agent.
It is an original local-first assistant, not a general-purpose operating system.
The macOS runtime runs on your own Mac; the hosted Vercel demo cannot access it.

## Update an existing installation

Quit the old NeuroOS menu bar application using its right-click menu and stop the
old runtime with Ctrl+C in its own Terminal. In macOS Terminal:

```bash
cd ~/NeuroOS
git pull --ff-only origin neuroos-v1-1-desktop
./venv/bin/python -m neuroos access-check --request
./venv/bin/python -m neuroos launch --no-browser --port 8767
```

Keep that Terminal running. If necessary, start Ollama in a separate Terminal
with `OLLAMA_NO_CLOUD=1 ollama serve`. Run `ollama list` to verify the local model.
In a new Terminal tab, install the updated native panel:

```bash
cd ~/NeuroOS
./venv/bin/python -m neuroos menubar
```

If this is a clean installation, first complete the
[setup and permissions guide](public-beta.md). Rebuilds may require granting
microphone, Speech Recognition, or Accessibility permissions again. Use the
same host process for Accessibility and Screen Recording permissions. The
[menu bar guide](menu-bar.md) explains the runtime and launcher identities.

## Voice, wake phrase, and conversation

Click the waveform in the menu bar to speak; no dashboard needs to open.
The new dark panel shows an animated state indicator and the mission result.
Right-click the waveform and choose **Enable Hey Floki**. Say “Floki, open Notes” in one breath or say “Hey Floki” and wait for the panel before speaking. The native wake listener uses on-device recognition only. **Enable Hey Floki at launch** is optional and off by default. See [menu bar setup](menu-bar.md#wake-floki-hands-free) for controls and microphone behavior. Manual dictation may use Apple’s speech service.
Conversation mode listens again after a spoken reply. Press Stop or Listen
to interrupt, disable Conversation mode when finished, and use Quit to stop
the assistant's microphone. No wake audio or passive transcripts are saved.

## Try these commands

| Feature | Command |
|---|---|
| Multi-app workflow | Open Notes; Open YouTube; Calculate 24 times 7 |
| Existing media | Play Tere Te on YouTube |
| Question | Explain what a neural network is |
| Conversation memory | Enable conversation memory |
| Memory recall | What did we discuss yesterday |
| Memory privacy | Disable conversation memory / Clear conversation memory |
| Screen understanding | Explain this error / Explain this code / Summarize this PDF |
| Coding | Set project: /Users/yourname/NeuroOS |
| Local code review | Review my project |
| Reminders | Remind me in 10 minutes to study |
| Recurring reminders | Remind me every day at 9 am to review assignments |
| Daily briefing | Good morning |
| Daily briefing prompt | Schedule daily briefing at 08:00 |
| Calendar | Enable calendar briefing / Show my calendar today |
| Internship monitoring | Watch internships every day at 09:00: AI ML internships India |
| Saved workflow | Save routine study: Open Notes; Open YouTube |
| Run workflow | Run routine study |
| Device status | System status |
| Phone briefing | Export my mobile briefing |

Saved routines support explicit launches, calculations and media playback, not
arbitrary scripts or messages. The same existing desktop workers execute a
bounded queue in order, since one physical desktop has a single foreground
application. The assistant's normal reviewed-plan and message safeguards remain.

### Screen and project understanding

Open the target window before asking NeuroOS to explain it. The floating panel
temporarily hides itself for an explicit capture. Screen Recording must be
allowed for the runtime. With your existing small local text model, NeuroOS
uses visible OCR/GUI labels. It does not read an entire PDF or take a continuous
screen recording. For actual image reasoning you can install a supported compact
Ollama vision model separately (for example, `ollama pull moondream`), then say
`Set vision model: moondream`. It downsizes one screenshot and sends it only
to the configured local Ollama endpoint. Say `Set vision model: off` to disable
image input. On an 8 GB Mac, close large applications if inference is slow.

Project review reads a limited sample (at most 16 files, 11,500 characters),
skips hidden directories, environments, symlinks and probable sensitive files.
It does not execute or modify project code. The secret filter is heuristic, not
a guarantee; only register a project you are comfortable having locally analyzed.

### Memory and notifications

Conversation history is off until enabled. It retains at most 300 recent
successful question/reply pairs (up to 90 days in retrieval), stored locally in
SQLite. Recall uses keyword matching and the last few relevant conversations.
Explicitly saved preferences and in-session follow-ups remain separate.
The opt-in history excludes likely credential strings but is not encrypted;
never dictate passwords or API keys. Clear conversation memory removes saved
conversation pairs and clears the current conversation.

Right-click the waveform and enable **Reminder notifications**. Approve
macOS notifications once. The background runtime checks for due reminders
approximately every 10 seconds; the menu bar checks for new alerts periodically.
Notification banners contain generic messages rather than private task text.
Say List my reminders or Good morning to see details. Cancel reminders by
their 8-character ID (e.g. `Cancel reminder 1234abcd`). Missed reminders are
caught up on restart; daily reminders do not repeat every missed occurrence.
The runtime needs to be running and the Mac awake for timely delivery.
A scheduled morning briefing gives a notification prompt; it does not speak
unsolicited private information. Calendar reads events beginning in the next
24 hours only on an explicit request via Apple Calendar's Automation permission.
Internship watches use a read-only public search, store up to five candidate
links, and do not apply to jobs, verify listing availability or guarantee results.

## Optional Home Assistant integration

If you already operate a trusted HTTPS Home Assistant instance, create a
dedicated long-lived access token and link an actual light entity. Use an
ordinary least-privilege account where possible. On your Mac:

```bash
./venv/bin/python -m neuroos home-link https://YOUR-HOME-ASSISTANT:8123 "living room" light.living_room
```

Replace the origin and entity with your real values; paste your token only
at the hidden prompt. NeuroOS saves it locally in a mode-600 config file.
Say `List linked lights`, `Turn on living room light`, or
`Turn off living room light`. Only explicitly linked lights are supported;
locks, doors, alarms and other devices are not controlled. The command reads
back light state before reporting success. Remove the local integration with
`./venv/bin/python -m neuroos home-unlink` and revoke the token in Home Assistant.

## Phone companion

Say `Export my mobile briefing` and AirDrop the private HTML file to your
phone; it contains a snapshot of reminders, alerts and routine names.

An optional live read-only mobile page is available over your trusted local
network. It does not expose the desktop runtime. Configure a trusted TLS
certificate and private key covering your Mac's local hostname or private IP.
Run in a separate Terminal from the checkout:

```bash
./venv/bin/python -m neuroos mobile --bind YOUR_MAC_PRIVATE_IPV4 --cert /path/to/cert.pem --key /path/to/key.pem
```

Open the printed HTTPS address (or matching certificate hostname) on your phone,
using username neuroos and the newly generated session password shown in
Terminal. Use a certificate your phone already trusts; don't bypass TLS
warnings. Stop the server with Ctrl+C to revoke the session. Do not port-forward
it publicly. There is no mobile desktop-control API or native iOS app.

## Beta limitations

Apple permission prompts, wake recognition availability, real app UI changes,
local model accuracy, subscriptions, sign-ins, notification delivery and
network reliability affect success. Keep the Stop button reachable. Features
need real-Mac testing, and individual third-party apps/sites may not expose
the necessary controls. No unrestricted app access or arbitrary code execution
is promised.
