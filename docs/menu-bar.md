# Speak to Floki from the NeuroOS menu bar

Click the waveform once. A floating panel appears below the menu bar and listens for one command. Pause for about three seconds or click **Finish**. A finalized transcript starts a task automatically. The panel shows progress, answers and any plan that requires approval. You can turn off **Speak replies** to keep results quiet.

## Upgrade from the 2.8 launcher

1. Right-click the old waveform and choose **Quit Menu Bar Icon**. Stop any old NeuroOS dashboard with Control-C in the Terminal that launched it. If you ran the old icon directly in a second Terminal, stop that process too.
2. Use the project and Python environment you used for setup. For the default checkout, run

```bash
cd ~/NeuroOS &&
git switch neuroos-v1-1-desktop &&
git pull --ff-only origin neuroos-v1-1-desktop &&
./venv/bin/python -m neuroos menubar
```

The installer builds the Swift panel locally with Apple's command line tools. If they are missing, run `xcode-select --install`, finish installation, then rerun the last command. The bundle uses a local ad hoc signature. It has no Developer ID signature or notarization. A failed build leaves the old launcher in place.

The installer replaces a matching copy at `~/Applications/NeuroOS Menu Bar.app`. Your project, settings, linked accounts and model remain in their existing locations. If you used the standalone installer, update that installed package from the new source, then run `./venv/bin/python -m neuroos menubar` from `~/Library/Application Support/NeuroOS`. If the existing app belongs to another installation, the installer stops. Check the paths before moving the old app.

3. Click the icon and allow **Microphone** and **Speech Recognition** when macOS prompts. Wait for **Listening** and say “Open Notes”. Only Notes and the small panel should appear. Next try “Calculate twelve times eight” or “What is a neural network?” For a task requiring Accessibility or Automation, macOS may request permission again for the new app or Python process. Check **System Settings → Privacy & Security** if needed.

## Wake Floki hands-free

Right-click the waveform and select **Enable Hey Floki**. Allow microphone and speech recognition when macOS asks. The waveform gains a circle when wake mode is enabled. You can close the panel and keep the menu bar app running.

- Say **“Hey Floki”** and wait for the panel, then say **“Open Notes”**. You have about nine seconds to start speaking.
- Or say **“Floki, open YouTube”** in one breath. Floki opens the requested destination directly.
- Try **“Hey Floki, what's your name?”** with **Speak replies** selected.
- **“Floki, open it”** and **“Floki, open this”** bring up the assistant to hear a command.

Standby listens on device. It requires local Apple speech recognition. If unavailable, use **Listen** or type. The wake phrase must start the utterance. Floki drops unrelated speech, uses only finalized commands, and pauses standby while working or speaking. A nearby speaker can also trigger it. Linked messaging commands can send real messages. Use **Stop** to cancel the current recording and **Disable Hey Floki** to turn off standby.

**Enable Hey Floki at launch** is a separate opt-in that enables wake mode now and when the app next starts, including at login if you added it to Login Items. Turning off standby also clears this preference.

## Using the panel

- **Listen** starts another command. **Stop** cancels listening or asks the active mission to stop. It cannot undo actions already completed. Closing the panel cancels current dictation and speech. Enabled standby resumes. A submitted mission can continue after the panel closes.
- After a speech error or denied microphone permission, type or edit the command and click **Run**. A failed or partial transcript never automatically runs. Speech recognition can mishear a finalized command. Exact sends to linked chats can run directly. Use typed input for messages that need precise wording.
- **Status** reads the current session. If a result is uncertain, check it before repeating a command, especially a send. Review generated plans and messages directly in the panel.
- A normal click never opens the dashboard. Right-click the icon and choose **Open web dashboard** to open it explicitly. Websites and browser-based tasks still open their destination when requested.
- Apple speech recognition favors on-device support among Indian English, your current locale and US English. Where unavailable, Apple may process speech online. NeuroOS does not save raw audio. Each listening session ends after a final result, cancellation, or a 55-second recording limit. A long pause can finish the command early.
- The runtime starts on demand at 127.0.0.1 and uses the existing NeuroOS settings. The panel can also reuse an updated runtime launched with `python -m neuroos launch --no-browser`. Quitting the panel interrupts only the runtime it started. Look in `~/Library/Logs/NeuroOS-runtime.log` for startup errors. If an old server occupies the port, stop it before trying again.
- To keep the icon after login, check **System Settings → General → Login Items & Extensions** for the app. Add it if missing. The microphone stays off at launch unless you opted into wake at launch. Hold Command while dragging the icon to reposition it. To uninstall, quit the companion, remove its login item, and move the menu bar app to Trash.

## Apple Music catalog and Accessibility

For **Play Intezaar on Apple Music**, NeuroOS first asks Music to play a library match. If the song is missing and native control is enabled, it tries a catalog search. Check that Music is signed in and that your account can play the track. Add the artist to distinguish versions. A direct library match can work with Music Automation alone.

If the runtime lacks Accessibility access, it can ask macOS once per session when you request in-app control. Right-click the waveform and choose **Accessibility Settings…** or open **System Settings → Privacy & Security → Accessibility**. Enable only the trusted launcher identified in the permission prompt. The menu bar app is installed at `~/Applications/NeuroOS Menu Bar.app`. A separately started server can use Terminal or VS Code instead. Quit and reopen that launcher, then issue the command again. The app cannot grant its own permissions.

### Permission is enabled but NeuroOS still says it is missing

Right-click the menu bar waveform and select **Check app access**. This reports live permission for the running Python service and the native panel separately, plus whether native control is enabled. The runtime, not the panel, sends the actual Accessibility actions. A locally ad-hoc-signed update may also require reauthorization. Do not reset the entire macOS privacy database.

**One-command recovery for an existing installation**

Quit NeuroOS Menu Bar from the waveform menu. Stop any old runtime you started manually with Ctrl+C. In Apple's Terminal run

```bash
cd ~/NeuroOS && ./venv/bin/python -m neuroos menubar --terminal
```

This checks Accessibility in the same Python process that will serve requests, binds the local port and opens the matching voice panel without a browser. Keep Terminal open. The command reports missing permissions or an occupied port before opening the panel. It cannot grant permission on your behalf. Right-click the waveform and select **Check app access**. Look for **Runtime host: Terminal / external** and **Runtime Accessibility: GRANTED**. The panel and the runtime can have different access. Try a song with its exact title and artist. A missing library track still requires a playable catalog result.

**Manual recovery**

If the menu bar runtime remains denied, use a Terminal-hosted runtime with the same panel. Quit the menu bar app first, and end any previous NeuroOS runtime you started. Use Apple's Terminal app, with Accessibility enabled in System Settings. In the same Terminal, run:

\`\`\`bash
cd ~/NeuroOS
./venv/bin/python -m neuroos access-check --request
\`\`\`

If the check says NOT GRANTED, approve the displayed trusted process in Accessibility settings, fully quit Terminal with Command-Q, and open it again. Repeat the check. If the Python bridge is unavailable, install it with \`./venv/bin/python -m pip install pyobjc-framework-ApplicationServices\` from the project.

Once the check says GRANTED, start the runtime from that same Terminal:

\`\`\`bash
./venv/bin/python -m neuroos launch --no-browser --port 8767
\`\`\`

Wait for the local server address and **Native in-app Accessibility: GRANTED**. Keep this Terminal running. Open the menu bar app from Finder, or in a new Terminal tab run \`open "$HOME/Applications/NeuroOS Menu Bar.app"\`. The panel connects to that matching runtime automatically and still accepts voice input without the dashboard. Check app access again to confirm the runtime reports GRANTED. If it reports native control disabled, run setup and enable in-app control. On a different configured port, use that port instead. Only the supported native app controls are available once access is granted; access does not guarantee all catalog results or app interactions.
