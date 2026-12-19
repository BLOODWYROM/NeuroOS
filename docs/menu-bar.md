# Speak to NeuroOS from the macOS menu bar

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

## Using the panel

- **Listen** starts another command. **Stop** cancels listening or asks the active mission to stop. It cannot undo actions already completed. Closing the panel ends listening and speech. A submitted mission can continue after the panel closes.
- After a speech error or denied microphone permission, type or edit the command and click **Run**. A failed or partial transcript never automatically runs. Speech recognition can mishear a finalized command. Exact sends to linked chats can run directly. Use typed input for messages that need precise wording.
- **Status** reads the current session. If a result is uncertain, check it before repeating a command, especially a send. Review generated plans and messages directly in the panel.
- A normal click never opens the dashboard. Right-click the icon and choose **Open web dashboard** to open it explicitly. Websites and browser-based tasks still open their destination when requested.
- Apple speech recognition favors on-device support among Indian English, your current locale and US English. Where unavailable, Apple may process speech online. NeuroOS does not save raw audio. Each listening session ends after a final result, cancellation, or a 55-second recording limit. A long pause can finish the command early.
- The runtime starts on demand at 127.0.0.1 and uses the existing NeuroOS settings. The panel can also reuse an updated runtime launched with `python -m neuroos launch --no-browser`. Quitting the panel interrupts only the runtime it started. Look in `~/Library/Logs/NeuroOS-runtime.log` for startup errors. If an old server occupies the port, stop it before trying again.
- To keep the icon after login, check **System Settings → General → Login Items & Extensions** for the app. Add it if missing. Login alone does not activate the microphone. Hold Command while dragging the icon to reposition it. To uninstall, quit the companion, remove its login item, and move the menu bar app to Trash.

## Apple Music catalog and Accessibility

For **Play Intezaar on Apple Music**, NeuroOS first asks Music to play a library match. If the song is missing and native control is enabled, it tries a catalog search. Check that Music is signed in and that your account can play the track. Add the artist to distinguish versions. A direct library match can work with Music Automation alone.

If the runtime lacks Accessibility access, it can ask macOS once per session when you request in-app control. Right-click the waveform and choose **Accessibility Settings…** or open **System Settings → Privacy & Security → Accessibility**. Enable only the trusted launcher identified in the permission prompt. The menu bar app is installed at `~/Applications/NeuroOS Menu Bar.app`. A separately started server can use Terminal or VS Code instead. Quit and reopen that launcher, then issue the command again. The app cannot grant its own permissions.
