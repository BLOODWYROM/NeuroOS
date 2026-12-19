# NeuroOS v2.0: desktop companion

Each user installs or clones the project and starts NeuroOS locally. The dashboard
and AI endpoint bind to loopback, not the public internet. It does not expose a
remote-control service. Apps and files belong to the device and user account
running the process.

## Start on macOS or Linux

Install Python (3.10–3.12 recommended) and Ollama. From the NeuroOS repository:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On macOS also install the native bridge (the full optional visual adapter is
described in [macos.md](macos.md)):

```sh
python -m pip install pyobjc-framework-Cocoa
```

Linux requires a graphical desktop session with `gio` and `xdg-open`.
In another terminal start Ollama:

```sh
OLLAMA_NO_CLOUD=1 ollama serve
```

Keep that terminal running. In the NeuroOS environment:

```sh
ollama pull qwen2.5:3b
python -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767
```

If an existing virtual environment is already working, reuse it. If Ollama is
already running locally, do not start a second copy on the same port.

## Start on Windows

Install Python and Ollama for Windows, then open PowerShell in the repository:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Start the local Ollama server in another terminal (or use the running local
Ollama application):

```powershell
$env:OLLAMA_NO_CLOUD="1"
ollama serve
```

Then in the project terminal:

```powershell
ollama pull qwen2.5:3b
.\.venv\Scripts\python.exe -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767
```

Open http://127.0.0.1:8767 on the same device. No network exposure or port
forwarding is required.

## What works

| Request | Behavior |
|---|---|
| List installed apps | Lists discoverable apps in the local OS catalog |
| Open app Visual Studio Code | Requests a launch of an installed app |
| Open YouTube, GitHub and Amazon | Dispatches multiple website requests |
| Search the web for AI internships | Opens search results, does not read results |
| What is deep learning? | Generates a local AI response |
| Prepare a presentation on computer science history | Plans and generates a local HTML slide deck |
| To-do list for today and tomorrow | Plans and generates a Markdown checklist |
| Agent: open Calendar, make a study plan, and search YouTube for neural networks | Proposes a multi-tool plan; review once, then execute |

Direct supported commands run on Start. Generated plans require one explicit review by default; with v2.1 `--auto-plan`, routine non-message plans run automatically. See [WhatsApp integration](whatsapp.md). The tool set includes app/site opens, searches, calculations, answers,
new Markdown documents, checklists and HTML presentations. Each plan contains
at most eight actions and stops after an execution error. Files are created in
unique local folders with no overwrite, and provided via the current mission's
download links. AI content is not fact-checked. A launch acknowledgement does
not prove that an app actually became visible or a site loaded.

## Platform details and limitations

- macOS uses native app launching and the existing optional permission-aware
  visual adapter. Supervised screen control and the optional v2.2 native Accessibility agent are macOS-only; see [native setup](native-agent.md).
- Windows discovers registered Start apps through the native Start catalog.
  Unregistered portable executables may not appear. It uses the OS app launcher
  and default browser, with limited named-browser selection.
- Linux discovers visible XDG application entries (including common Flatpak
  and Snap locations) and delegates launching to the desktop session.
- Windows/Linux do not yet implement screen perception or general synthetic
  mouse/keyboard input. Arithmetic and writing work without those permissions.
- Physical chores, arbitrary in-app interactions, arbitrary shell commands,
  reading existing private files, deletion, unrestricted messaging, purchases and uploads
  are not implemented as automatic tools. A model cannot grant itself new tools.
- Voice input still depends on browser Web Speech recognition availability,
  a microphone grant and potentially an online recognition service.

## Future public release

A webpage cannot grant itself access to a visitor's OS. The supported design
is an installed per-device companion, with explicit OS grants. For public
distribution, signed installers, update verification, per-platform device
testing, scoped tool integrations and a secure authenticated pairing design
would be needed. No public hosted control plane or mobile agent is shipped
in v2.0. Do not expose the local dashboard to the internet.
