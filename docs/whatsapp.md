# WhatsApp and automatic plans

## Menu bar voice commands

From an existing NeuroOS installation, use the following command once if the personal sender is disabled. It opens a dedicated Chrome profile. Link WhatsApp Web, wait for the chat list, then press Enter in Terminal. Restart the runtime to load the new setting.

```sh
./venv/bin/python -m neuroos link-chat whatsapp
```

Type `Preview message: Say hi to Riya on WhatsApp` into the panel to inspect the parsed target, exact text and sender setting locally. Preview does not open WhatsApp or verify a live contact. Replace Riya with the exact contact name in your chat list.

With the personal sender enabled, **Say hi to Riya on WhatsApp** requests an immediate send of exactly `hi`. The same works with common greetings like `hello`, `good morning` and `thank you`. You can also say **Open WhatsApp and say hello to Riya**. For longer messages, use **Tell Riya on WhatsApp that I will be there at six** or type **Say "I'll be there at six" to Riya on WhatsApp**. Questions, greeting drafts and incomplete requests do not authorize a send.

The same greeting format works with linked Instagram and Snapchat aliases. See the [chat linking and multi-task guide](app-actions.md).


## Troubleshoot without sending

Run these from the project folder while no other task is using the dedicated WhatsApp profile.

```sh
./venv/bin/python -m neuroos whatsapp-check
./venv/bin/python -m neuroos whatsapp-check "Riya"
```

The first command checks chat search. The second opens one chat and checks the phone number in Contact info. Opening a chat may mark it read. Neither command touches the message composer or clicks Send. Compare the last four digits with your intended recipient.

- If a login code appears, run `./venv/bin/python -m neuroos link-chat whatsapp`, finish linking, then check again.
- If the chat list appears but search fails, or several people share a name, enter `Save WhatsApp contact Riya: +12025550123` in the panel with your own contact’s name and real international number. Repeat the **named** check. Saved names open by number and skip search.
- If the chat list never loads, inspect the dedicated Chrome window during the check and verify the connection.

A failure before Send means NeuroOS did not click Send on that attempt. If the outcome is unconfirmed, inspect the chat before repeating the command. NeuroOS never retries a click automatically.

## Run routine task plans automatically

From an existing working environment, keep Ollama running and restart NeuroOS:

```sh
python -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767 --auto-plan
```

Start now authorizes an entire validated routine AI plan, including app opens,
search-result navigation, arithmetic, and new local documents, without a
second approval. Remove `--auto-plan` to review generated plans first.
This does not enable unrestricted shell/GUI control.

## Personal WhatsApp: natural spoken single-message sends (v2.5)

The optional personal sender operates the WhatsApp Web interface in a dedicated
local Chrome profile. It does not require a Business API account or token.
Install Playwright and have Google Chrome installed:

```sh
python -m pip install playwright
python -m neuroos whatsapp-login
```

Link your own account with WhatsApp's QR code once, wait for the chat list,
then press Enter in Terminal. Keep the local profile private: it contains an
authenticated linked-device session. It is stored at
`memory/whatsapp_browser/`, which is gitignored. Do not upload the directory.
Sign out/revoke the linked device in WhatsApp when you no longer want it active.

Run the dashboard with the personal send capability enabled:

```sh
python -m neuroos dashboard --mode desktop --model qwen2.5:3b --port 8767 --auto-plan --personal-whatsapp
```

Give an explicit command containing an exact contact name and dictated text.
You can use an explicit international number, save a local alias, or let
NeuroOS search your linked WhatsApp Web contact/chat list for an exact name.
Replace the example name and illustrative number below with your recipient:

```text
Save WhatsApp contact Riya: +12025550123
Send WhatsApp to Riya: Hey, how are you?
Open WhatsApp and send a message to Riya saying I will call you later
Tell Riya on WhatsApp that I will be late
Send "Hello" to Riya on WhatsApp
```

Start (or an automatically submitted voice command) authorizes one exact
message. The sender opens the public web chat UI using the specified number or searches
for an exact visible name. It checks the one-to-one Contact info panel and full
phone number, verifies the exact message in the empty composer, and clicks the
visible Send control once. It checks whether
a matching new outgoing message appears, not whether it was delivered or read.
It never presses Enter blindly, overwrites an existing unmatched draft, sends
a batch, guesses a recipient or retries an uncertain click. User-defined contact aliases are resolved locally first. Exact name lookup is
best-effort and intentionally fails on duplicate/unclear visible results,
group info or a missing verified number. Use the full number to disambiguate.
Dictated Say/Send/Message/Text/Tell commands naming WhatsApp enter the sender
without a second approval; Write/Draft commands remain draft-only.

For AI-written content, say `Send a birthday message to Riya on WhatsApp`.
The local model drafts the text, the dashboard shows the exact message and
recipient for one review, and approval runs the same verified sender. This
avoids having to press Send manually in WhatsApp. If a spoken message is
missing its recipient or text, provide the exact command with "saying" or a
colon; NeuroOS does not invent a person or send a vague request.

This is UI automation, not an official WhatsApp personal messaging API.
WhatsApp Web may change, require a fresh QR link, restrict automated access,
or not expose the exact contact number or Send control. In those cases the
agent stops. Use it only for intended single messages on your own account and
in accordance with WhatsApp's terms. No real account has been tested in the
development workspace. If an outcome is unknown, inspect the chat before
repeating the command.

## Personal WhatsApp: draft mode

Explicit Write/Draft commands use the click-to-chat workflow, with or
without `--personal-whatsapp`. Explicit Send without the flag now shows setup
instructions rather than silently creating a draft.

Save one contact by its verified international number. Here, replace the
example name and number with your intended recipient's actual details:

```text
Save WhatsApp contact Riya: +12025550123
List WhatsApp contacts
Write WhatsApp message to Riya: Hey, how are you?
Open WhatsApp and write a message to Riya saying See you tomorrow!
Write a birthday wish to Riya on WhatsApp
```

The first command stores a local contact (the example number is illustrative),
not a WhatsApp account connection. A direct command with an exact message
opens the official click-to-chat link automatically; generated greeting
drafts show the recipient's full number and message for one review.
If you prefer, provide the full international number instead of a saved name.
Unknown or ambiguous names fail rather than guessing phone numbers.

In draft mode, the user must verify the recipient and press Send in WhatsApp. NeuroOS cannot
claim that the browser/app opened successfully, the recipient is registered,
or that the message was sent. This works with the official app or WhatsApp Web
depending on the OS/browser's link handling and sign-in state. The URL contains
the message text and recipient, so it may appear in browser history or be
processed by WhatsApp; use the app directly for confidential content.

Contacts are saved in `memory/whatsapp_contacts.json` (gitignored), not in the
outcome database. To change a number, explicitly forget the old alias first:

```text
Forget WhatsApp contact Riya
```

This only changes the NeuroOS contact book; it does not delete a WhatsApp contact.

## Optional actual sending: official WhatsApp Business Cloud API

This is a separate business-account integration, not a way to send as a
signed-in personal WhatsApp account. Set up your own Business account, obtain
a messaging-authorized access token and phone number ID, and check the
currently supported Graph API version:
[Meta WhatsApp Business Platform documentation](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview/).
Use only opted-in recipients and comply with the
[WhatsApp Business Messaging Policy](https://business.whatsapp.com/policy).
This integration supports individual free-form text replies only. Meta restricts
these to the eligible customer service window; approved template initiation is
not implemented. Never use it for bulk or unsolicited messaging.

Configure these environment variables in the local process that launches NeuroOS.
Do not paste your token into the dashboard, commit it to Git, or share it in chat.

| Variable | Value |
|---|---|
| NEUROOS_WHATSAPP_BUSINESS_SEND | `1` to enable Business sending |
| NEUROOS_WHATSAPP_PHONE_ID | Your business phone number ID, not its phone number |
| NEUROOS_WHATSAPP_API_VERSION | A supported Graph API version from Meta |
| NEUROOS_WHATSAPP_TOKEN | Your authorized access token |
| NEUROOS_WHATSAPP_ALLOWED_NUMBERS | Comma-separated full international numbers for 1–30 opted-in recipients |
| NEUROOS_WHATSAPP_AUTO_SEND | Optional `1` to authorize exact direct send commands without a second review |

With the integration configured, use the precise command:

```text
Send business WhatsApp to Riya: Thanks for your message!
```

The default is one review showing the exact number and message. If the optional
auto-send switch is explicitly enabled, that exact command authorizes one send
without an additional prompt; no AI-generated text, recipient inference, group
sending or batches are supported. A model-generated plan cannot invoke
Business send. Disable the switch or shut down NeuroOS to revoke automatic
sending. The API's acknowledgement is not proof of delivery/read status.
Rate limit: one API attempt per ten seconds per running process. Unknown
outcomes are not automatically retried; inspect your WhatsApp account first.
No credentials are returned by the dashboard. Platform authentication and
network access are required.

The personal draft workflow uses WhatsApp's official
[click-to-chat link format](https://faq.whatsapp.com/5913398998672934/).
No accessibility grant, keystroke injection or unofficial WhatsApp client
is required for these integrations.
