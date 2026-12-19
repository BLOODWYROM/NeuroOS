# v2.2 — Native macOS agent

This optional mode controls supported accessibility elements in a named app.
It does not grant itself macOS permissions: the device owner must enable
Accessibility for the process hosting NeuroOS once. Routine tasks then run from
Start without per-action approval. No screen capture, synthetic keyboard
shortcuts, or shell commands are used by this mode.

## Install and launch

On the Mac, inside the already working NeuroOS virtual environment:

```sh
python -m pip install pyobjc-framework-ApplicationServices playwright
```

Google Chrome is required only for the optional personal WhatsApp Web workflow.
Leave Ollama running in a separate Terminal. In System Settings → Privacy &
Security → Accessibility, grant access to the Terminal or other process macOS
identifies when you launch NeuroOS. Restart that app if macOS requires it.

```sh
python -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767 --auto-plan --native-agent
```

If you also want personal WhatsApp sends, first link your own account:

```sh
python -m neuroos whatsapp-login
```

Scan the QR code in the dedicated Chrome window, wait for chats to appear, and
press Enter in Terminal. Then add `--personal-whatsapp` to the dashboard
command. For details and limitations, see [WhatsApp setup](whatsapp.md).

## Try a named app

```text
Control Notes: Create a new note and write NeuroOS is online
Open Notes and write a new note about deep learning
Control Calculator: Calculate 12 times 8
```

These are example goals, not guaranteed live-device successes. The local model
chooses supported accessible controls from the focused app window. It presses
labeled buttons or changes empty editable text fields, refreshes its observation,
and decides the next step. The model receives the selected window's accessible
labels and values via local Ollama. Close private windows and avoid using the
app yourself while the mission runs. A changed process, window, target, modal,
permission, repeated unchanged action, stop request, or action/time budget ends
the mission. Model completion is reported, not independently verified.

This mode intentionally cannot automate every app. Accessibility support
varies, and security/account settings, browsers, terminals, code execution
tools, file managers and messaging clients are outside its generic scope.
Specialized WhatsApp handling is separate. Existing files/fields are not
overwritten, dialogs and unsupported controls stop the mission, and actions
such as sending, purchasing, deleting, executing code, and changing account
settings are not generic model tools. Some apps require opening a new window
or completing a modal dialog manually first. This is not unrestricted
remote control or a production isolation boundary.

You can remove `--native-agent` or `--personal-whatsapp` at restart to turn
those capabilities off. Stop or Ctrl+C prevents subsequent actions but cannot
undo a completed action or retract a sent message. Use only an account you
own and send messages only to intended recipients.
