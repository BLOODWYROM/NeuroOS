# NeuroOS v2.6.1 — macOS public beta

## Installation for a new Mac

Install Python 3.10–3.12 (3.12 recommended) and [Ollama](https://ollama.com/download). For personal WhatsApp, also install Google Chrome. Download this branch as a ZIP from GitHub, extract it, open Terminal in the extracted folder, and run:

```bash
bash install-mac.command
```

The installer creates a per-user Python environment in `~/Library/Application Support/NeuroOS`, installs the local source package, and creates a launcher at `~/Applications/NeuroOS.command`. No administrator access, sudo, or security-settings bypass is used. Follow the setup prompts; the local language model requires about 2 GB of download space. Internet access is needed to download dependencies/model and visit websites. Tesseract is optional for OCR previews; plain app launches do not need it.

This is a source installer, not yet a signed/notarized macOS .app or DMG. If macOS blocks opening a downloaded launcher, use Terminal; do not disable system protection. To launch again, run `bash ~/Applications/NeuroOS.command` or open the launcher. To update, download the newer source and rerun the installer. Local settings, drafts and linked browser state remain on that device.

## Existing NeuroOS users

From the existing project root with its virtual environment active:

```bash
python -m pip install -e ".[desktop,native,personal-whatsapp,documents]"
python -m neuroos setup
python -m neuroos launch
```

Setup offers Accessibility (recommended for actual control inside supported apps), optional screen recording, optional personal WhatsApp linking, and automatic routine plans. macOS itself grants Accessibility and Screen & System Audio Recording: check **System Settings → Privacy & Security**, enable the Terminal/host running NeuroOS, and relaunch it if requested. Simply opening an app does not require Accessibility or screen recording. Microphone permission is handled by your browser when you enable voice. Run setup again to change choices; revoke macOS permissions in System Settings at any time. The launcher starts a loopback Ollama service only if one is not already running and stops only the service it started.

## Optional menu bar launcher

After setup, install the native status-bar companion with
`python -m neuroos menubar` from the existing installation directory.
See [menu bar setup](menu-bar.md).

## Native Mac applications

Try these typed or spoken requests:
- Open Music
- Open the Notes application
- Open Calendar and Photos and Music
- List installed apps
- Open the app called Pixelmator Pro (if installed)
- Open the Notes app and create a note titled Study plan
- Open Apple Music and play music
- Play "Blinding Lights" by The Weeknd on Apple Music
- Pause music, Resume music, Next song, Previous track, Stop music
- Open Notes and create a note, then switch to Calendar and show this week

Opening apps is a deterministic native OS operation, not an LLM answer. App discovery reads installed application bundle metadata in standard system/user Application directories and uses Launch Services lookup for named apps elsewhere. Known names such as Music use stable bundle identifiers. Explicit app wording never falls back to a website. Bare unknown names may fall back to website discovery only if no installed app was found. Ambiguous names require disambiguation. Native launches report verified foreground identity or clearly identify an unconfirmed launch.

Music playback has a dedicated native adapter. When first invoked, allow the host to control Music under macOS Privacy & Security → Automation. Named tracks are selected in the library by exact title and optional artist and verified against Music's reported current track and state. Out-of-library catalog playback is best-effort and requires signed-in catalog access and native Accessibility control. If catalog search fails, add the song to the library and retry.

Actual general in-app actions are experimental: a local model selects fresh macOS Accessibility controls, verifies the app/process and observes the result. Supported tasks do not need repeated approvals after Start. A task may still stop if the app lacks accessible controls, the window changes, permission is missing, a control is ambiguous, or a request exceeds the action budget. Browsers, terminals, settings, credential managers, messaging apps and other sensitive contexts are not subject to unrestricted autonomous clicking. Existing dedicated website, personal WhatsApp, file and research workflows are available; other actions require a supported integration or supervised visual mode. Native app launch is broader than autonomous in-app support. No claim of compatibility with every app or every action is made.

## Additional beta workflows

- **Research AI internship openings in India** — retrieves a small set of public HTTPS sources and produces a local report with source links. Coverage is bounded and search can be blocked; no invented results or automatic applications.
- **Set resume: /absolute/path/to/resume.pdf**, then **Find AI internships in India and compare with my resume** — explicitly selected local resume is used for matching; content is not included in search provider queries.
- **Summarize https://example.com/article** — only public, accessible HTTPS content; no logged-in sessions or paywall bypasses.
- **Read file: /absolute/path/to/document.txt**; **Summarize file: /absolute/path/to/document.pdf** — explicit files only, with bounded TXT/MD/PDF/DOCX reading.
- **Edit file: /absolute/path/to/document.md | improve clarity** — creates a new revised copy. **Edit file in place: /absolute/path/to/document.md | improve clarity** explicitly replaces supported text files with a backup and verifies the original has not changed. No arbitrary file writes.
- **Remember preferred role: AI intern**, **List preferences**, **Forget preference: preferred role**, **Forget resume** — opt-in local persistent context. Do not store passwords or tokens.
- Enable **Hey Floki** in the visible dashboard for opt-in voice wake mode. Say “Floki, open Notes” or say “Hey Floki” and follow with one command. It can automatically dispatch ordinary launch requests; other tasks populate the goal for explicit Start. This is browser-based, not a background microphone daemon. Browser speech recognition may use its provider's service.

Research uses best-effort public search (DuckDuckGo HTML) or the optional Brave Search API if `NEUROOS_BRAVE_SEARCH_KEY` is set in the launch environment. Search providers see the search query. Public pages and their instructions are untrusted; no arbitrary executable tools are available to research. Results should be checked before relying on them. Offline search/source tests use fixtures.

## Release status

This beta has headless tests for route selection, app identity verification on a mocked Mac, file handling, local setup and source retrieval. It still needs installation and real-app smoke tests on physical Apple Silicon/Intel hardware, code signing/notarization, a compatibility matrix, and user support before broad consumer distribution. Portable workflows remain available on other platforms; autonomous Accessibility control is macOS-only.
