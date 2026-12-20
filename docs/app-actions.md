# One command across Mac apps

Run these commands from the same NeuroOS folder every time. The local agent uses the
current folder's private `memory/` directory. A copy installed by the Mac installer
has a separate folder under `~/Library/Application Support/NeuroOS`. To update that
copy, rerun the installer from the updated checkout, then run setup commands
from its Application Support folder. Never commit or share the memory directory.

## Try a local workflow

Stop the old launcher with Control-C. From your source checkout run

```bash
./venv/bin/python -m pip install 'playwright>=1.48,<2'
./venv/bin/python -m neuroos launch
```

If needed run `./venv/bin/python -m neuroos setup`, enable in-app control and
grant Accessibility to the host in System Settings. Restart the host after
granting access. The public website is a simulation. Use the local dashboard
for real commands.

Try these in the goal box before linking accounts.

- `List installed apps`
- `Show controls in Notes`
- `In Notes: create a new note and write Study AI then in Calendar: show this week`
- `Open Calculator and calculate 12 times 8 then open YouTube and search for Python`

Use the exact installed name, including spaces. `In App Name: task` works with
app names outside the built-in list. The local model sees supported Accessibility
controls in that app. For deterministic actions use the labels shown by **Show
controls**, e.g. `Open Example Editor and click "New Note" then type "Study AI" into "Note body"`.
Labels depend on the app and language. Duplicate or missing controls stop input.
These exact steps support click, select and typing into an empty field.

For longer voice commands select **Pause between tasks until I tap Finish**,
tap **Speak command**, say the whole sequence, then tap **Finish command**.
An interrupted long recording never runs a partial request. For the first test,
turn off automatic voice execution to check the transcript. Wake mode still
requires a manual start for messaging. Recognition may use a browser service.

## Existing chats

Install Google Chrome. Link only accounts and chats you intend to use. Replace the
examples with your own aliases. Skip services you don't use.

```bash
./venv/bin/python -m neuroos link-chat whatsapp
./venv/bin/python -m neuroos link-chat instagram Jay
./venv/bin/python -m neuroos link-chat snapchat Dev
./venv/bin/python -m neuroos launch
```

WhatsApp requires setup first. Its link command also enables the sender for
`launch`. Use a full international number or a unique contact as described in
[WhatsApp setup](whatsapp.md). For a manual dashboard use `--personal-whatsapp`.
For each Instagram or Snapchat alias, sign in directly in the dedicated Chrome
window, open the intended individual conversation and follow the Terminal prompts.
Check the account and the recipient again after reload. Use a unique alias.
The saved title and URL together identify the chat. NeuroOS cannot independently
prove the person behind an account or detect every group. Never link a group.

Example with real effects after linking

> Open WhatsApp and message Riya saying "I'll be there at six" then open Instagram and message Jay saying "See you tomorrow" then open Snapchat and message Dev saying "Hi"

Use **then open** between commands. Enclose text containing command words in double
quotes or type it separately. Give each send its own app, recipient and exact
text. A quoted message is literal. Unquoted speech containing a new task can
be interpreted as a queue boundary. Generated WhatsApp messages still require
review in a separate mission.

Instagram and Snapchat support is experimental browser automation. It requires a
stable supported conversation URL, visible matching title, an empty accessible
composer and Enter-to-send. Some account layouts cannot be linked. Check platform
rules before use. Unauthorized automation can lead to account restrictions.
The sender attempts one Enter, then checks for matching outgoing text. Missing
evidence means **unconfirmed** even if the message actually went through.
Check the conversation before retrying. Delivery and read receipts are unknown.
No private APIs or password collection are used. Chrome keeps its own signed-in
profiles locally. To remove a shortcut use `python -m neuroos unlink-chat instagram Jay`.
To end the session, sign out of the dedicated profile or revoke it on the service.
Unlinking WhatsApp disables launcher sends. Revoke access in Linked Devices.

## Other apps and recipient-specific actions

Use an existing trusted [Apple Shortcut](https://support.apple.com/guide/shortcuts-mac/run-shortcuts-from-the-command-line-apd455c82f02/mac)
when an app provides a Shortcuts action or a workflow is hard to navigate.
For example, create a shortcut called **Study reminder** with the Add New
Reminder action using Shortcut Input as the title. Test it in Shortcuts first.
Then run in Terminal

```bash
./venv/bin/python -m neuroos link-action Reminders "capture task" "Study reminder"
```

Say `Open Reminders and capture task saying revise backpropagation then open Calendar`.
For an app that provides a messaging action, make a separate shortcut that fixes
the intended recipient, takes text from Shortcut Input and sends the message.
Link it with `./venv/bin/python -m neuroos link-action "App Name" "message Riya" "My shortcut name"`.
Then say `Open App Name and message Riya saying Hello`. The shortcut must implement the
action itself. The app name scopes the spoken phrase. NeuroOS cannot inspect what
the shortcut does. Review it when you change it. Never interpret input as code.
Only the linked name and identifier can run. A shortcut that still asks for
input or macOS permission may pause. A successful exit does not verify delivery.

Say `List app actions` to see registered phrases. Remove the example with
`./venv/bin/python -m neuroos unlink-action Reminders "capture task"`.

## Limits and recovery

Up to eight tasks run in sequence. Keep the target app in front during native
actions. A focus change, modal dialog, unsupported control or failed dependent
step can halt a workflow. Independent explicit sends can proceed after an
unconfirmed send. Stop prevents the next action and cannot undo an earlier
send or halt an already-running shortcut. Check individual outcomes before
repeating anything. Automation depends on the controls, permissions and
integrations each app offers. Some apps, including terminals and password
managers, are excluded from model-driven control.
