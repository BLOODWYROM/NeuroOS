# NeuroOS menu bar companion (macOS)

Add a native status-bar icon to your existing NeuroOS installation. It does not listen for microphone input, run a mission, access your screen, or start the model just because you log in.

## Install once

Stop a previously running NeuroOS dashboard with Control-C in its original Terminal window. From the **same project directory and virtual environment** used for setup:

```bash
cd ~/NeuroOS
git switch neuroos-v1-1-desktop
git pull --ff-only origin neuroos-v1-1-desktop
source venv/bin/activate
python -m pip install 'pyobjc-framework-Cocoa>=10'
python -m neuroos menubar
```

If your project is elsewhere, use its actual path. If your virtual environment is named `.venv`, activate that one instead. Do not create a new environment or run setup again just to install the menu bar.

The installer creates and opens `~/Applications/NeuroOS Menu Bar.app`, pointing at your current directory and Python interpreter. For the separate installation created by `install-mac.command`, instead run from its data directory:

```bash
cd "$HOME/Library/Application Support/NeuroOS"
source venv/bin/activate
# Update the installed package from your newer source checkout first.
python -m neuroos menubar
```

## Use the button

- **Click the waveform icon** at the right of your Mac menu bar. If your updated dashboard is already running in this same installation, it opens in the default browser. Otherwise a Terminal window starts the existing `neuroos launch` flow, including Ollama and first-run setup if necessary.
- **Right-click** the icon for Open NeuroOS or Quit Menu Bar Icon. Quitting only removes the menu bar companion. To stop the active dashboard and its missions, use Stop in the dashboard, then Control-C in its Terminal window.
- Hold Command and drag the icon toward Bluetooth if you want to rearrange it. macOS determines which slots are available.
- Use the existing dashboard microphone or mission box as before. The menu bar icon itself does not capture audio or automatically execute tasks.

If the icon is hidden, close crowded foreground app menus or check the menu bar's visibility settings. If it is missing after reopening the app, inspect `~/Library/Logs/NeuroOS-menu-bar.log`. The companion requires Cocoa (PyObjC) and a working Mac graphical session. If the launch port is occupied by an older or unrelated service it reports the conflict rather than opening or terminating that process.

## Start at login (optional)

Open System Settings → General → Login Items & Extensions. Under Open at Login, click + and choose `~/Applications/NeuroOS Menu Bar.app` (use Command-Shift-G in the file picker to navigate to that path). Only the icon starts at login, not the AI or the dashboard.

You can also reopen it manually from Finder → Go → Go to Folder → `~/Applications`, or once from Terminal: `open "$HOME/Applications/NeuroOS Menu Bar.app"`.

If you move the checkout or recreate its venv at another path, quit the menu bar icon, move only the old menu bar app to Trash, and reinstall from the new location. To uninstall, remove it from Login Items, quit the icon, and move the app to Trash. Your project, config, linked accounts and model remain untouched.

The companion is a local, unsigned source launcher, not a notarized distribution package; the actual status item and Mac permission behavior need testing on target hardware. If macOS asks for permissions, grant them only for intended functionality. Do not disable system security protections.
