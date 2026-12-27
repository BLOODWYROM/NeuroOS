# Hosted Floki preview: accounts and OAuth

**Later implementation:** see [release readiness](release-readiness.md) for hosted authentication, additional provider integrations, parallel workers, manual browser control, PDF/Office reading and current remaining release gates.

The legacy loopback dashboard is unchanged. The new hosted mode requires direct
TLS and an operator-provisioned account. It is a **single-host authenticated
preview**, not a public, horizontally scaled production deployment.

## Start an authenticated workspace

Install with `python -m pip install -e '.[documents]'`. Provision a real TLS
certificate and private key for the exact DNS name and port (do not bypass
certificate validation). On a trusted host:

```sh
mkdir -m 700 /srv/floki
neuroos account --root /srv/floki --origin https://floki.example:8443 create alice
neuroos hosted --root /srv/floki --origin https://floki.example:8443 \
  --host 127.0.0.1 --port 8443 --cert /secure/tls.crt --key /secure/tls.key
```

Use a real name/certificate rather than the example. The operator may explicitly
select a non-loopback bind address in a properly secured deployment. Do not
expose the service before penetration testing, host hardening, backup and
monitoring, resource limits, and a reviewed network/TLS configuration. Direct
TLS is required; proxy headers are not trusted. Each account has a separate
SQLite database, artifact and repository workspace, model job events, memory,
skill and schedule tables. Account roles are member/admin; admin health reports
only counts, not other users' content. Create/enable/disable/password rotation
are operator CLI tasks. Passwords use salted scrypt, sessions are random,
hashed, expiring and revocable, and CSRF/Origin checking protects mutations.
Cookies are Secure and HttpOnly. Login and connection concurrency are bounded;
per-account HTTP rate limiting is single-process. Disabling an account revokes
sessions, closes the durable workspace execution gate, pauses schedules/webhooks and requests cancellation of active jobs. Previously authenticated requests cannot admit new work after the gate commits; already-dispatched effects cannot be undone.

Run one separate worker per authorized account, in its own supervised process:

```sh
WORK_DIR="$(neuroos account --root /srv/floki --origin https://floki.example:8443 worker-dir alice)"
neuroos worker --work-dir "$WORK_DIR" --model YOUR_LOCAL_MODEL
```

Do not use the loopback dashboard to expose tenant data. The hosted dashboard
does not offer the shared desktop simulator or an operator's repository
snapshot. Tenant separation is application-level on a trusted host, not a VM:
the host operator and same-UID malicious processes can access data. Work
databases and artifacts are not encrypted at rest. Use separate OS service
accounts/volumes and a reviewed backup/retention policy for stronger isolation.

## OAuth connections

Create and register provider applications with exactly this callback:
`https://YOUR_HOST:PORT/api/oauth/callback`. Default to read scopes; optional create scopes require the explicit operator configuration below. Configure
Notion's integration capability as read-only. Providers may require app review,
administrator consent, or test-user registration. Do not put secrets in source,
CLI args, or model inputs.

Create a private, separate vault key: `neuroos vault-key /secure/floki-vault.key`.
Maintain a secure backup of this key separate from encrypted credential files.
Create a private (0600) JSON configuration file:

```json
{
  "origin": "https://floki.example:8443",
  "apps": {
    "gmail": {"client_id": "YOUR_REGISTERED_ID", "client_secret": "YOUR_REGISTERED_SECRET"},
    "drive": {"client_id": "YOUR_REGISTERED_ID", "client_secret": "YOUR_REGISTERED_SECRET"},
    "calendar": {"client_id": "YOUR_REGISTERED_ID", "client_secret": "YOUR_REGISTERED_SECRET"},
    "microsoft": {"client_id": "YOUR_REGISTERED_ID", "client_secret": "YOUR_REGISTERED_SECRET"},
    "slack": {"client_id": "YOUR_REGISTERED_ID", "client_secret": "YOUR_REGISTERED_SECRET"},
    "notion": {"client_id": "YOUR_REGISTERED_ID", "client_secret": "YOUR_REGISTERED_SECRET"}
  }
}
```

Omit providers you do not configure. Supply both `--oauth-config /secure/apps.json`
and `--vault-key /secure/floki-vault.key` to the hosted server and each relevant
worker. In the workspace, open Connected apps, choose Connect and approve the
provider authorization in its own page. A single-use session-bound state protects
callbacks; Google and Microsoft use PKCE. Tokens are stored in the account's
AES-256-GCM encrypted vault. Workers get credentials only through the fixed
provider adapter; no credential is exposed to a tool schema, model, or UI.
Select one connected app per objective; public web, GitHub and local attachments
are mutually exclusive with connected app access. Follow-up conversations cannot
enable other external tools after connected data entered their context.

| Connector | Read operations |
|---|---|
| Gmail | List message IDs, retrieve metadata/snippet |
| Google Drive | List files, read UTF-8 text or export Google Docs as text |
| Google Calendar | List upcoming primary-calendar events |
| Microsoft 365 | List mail, read mail, list calendar events, list root drive children |
| Slack | List accessible channels, read bounded channel history (user token) |
| Notion | Search granted pages and list page blocks |

The adapters only use fixed provider URLs and typed operations. HTTPS is checked,
responses are size-bounded and redirects rejected. No arbitrary API calls or
send/delete/update actions. Optional create-only operations below are disabled by default. Google, Microsoft and Notion refresh credentials
when supported; expired non-refreshable connections require reconnection.
Each fresh grant receives a random connection ID. The workspace pins the ID when
submitting a connected job and checks it again before using the grant. Token
refresh keeps the ID. Reconnection changes it. A stale tab, approved write or
earlier conversation cannot select the replacement connection. Pending OAuth
callbacks cannot re-establish a grant after disconnection.

**Disconnect locally** removes Floki's credential. **Revoke at provider** also
requests revocation from Google, Slack or Notion after confirmation. Google
revocation may affect other grants for the same project. Microsoft consent
must be removed in the provider account. The UI distinguishes an accepted
revocation request from a network error or an ambiguous response. In either
case local removal happens first. Already dispatched operations, stored job
history and offline backup copies can remain. Review provider settings after
an uncertain outcome.

Reference provider documentation:
- https://developers.google.com/identity/protocols/oauth2/web-server
- https://learn.microsoft.com/en-us/graph/auth-v2-user
- https://api.slack.com/authentication/oauth-v2
- https://docs.slack.dev/reference/methods/auth.revoke/
- https://developers.notion.com/reference/revoke-token
- https://developers.notion.com/guides/connections-and-tokens/public-integrations/overview

Local tests exercise actual TLS, isolated account APIs, CSRF, session revocation,
password verification, role boundaries, encryption, OAuth state/PKCE, refresh,
fixed read operations and tool dispatch via deterministic provider transport
fixtures. No real provider app registration, consent or external API call
has been verified here.


### Optional approved creates

Add `"write_providers": ["gmail", "calendar", "drive"]` as a top-level member of the private OAuth config only for the apps you have reviewed. Reconnect and consent to the additional Gmail compose or Calendar events-owned scope in the provider's own OAuth page. Missing explicit scope returns read-only access. The Gmail scope is broad enough to send in the provider API, but Floki's fixed implementation only creates drafts; no send endpoint is available. Calendar creates primary-calendar personal events without guests, attachments, conferencing, or recurrence. Drive requests the per-file drive.file scope and permits creating a new file from an approved job artifact.

A user must select the connected app and explicitly opt in to approved creates for a one-off objective without assistant/skill/memory instructions. The model proposes `connected_create` with exact arguments; approve the specific recipient, subject, draft body or event title, time-zone-aware start/end and description. The independent worker consumes the approval before dispatch, checks the current permission again and reads the provider resource back. If a network error makes the result uncertain, inspect the provider before approving any retry; Gmail draft creation has no automatic idempotency guarantee. There is never an automatic send, invitation, deletion or provider account update. Drive is described below; other providers remain read-only. Local tests use HTTP-contract fixtures, not real account mutations.

References:
- https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/create
- https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/get
- https://developers.google.com/workspace/calendar/api/v3/reference/events/insert

### Optional Drive artifact uploads

Authorize Drive with optional write consent, select Drive for a one-off job and
explicitly opt in to creates. Generate the artifact in that job, inspect it,
then approve `connected_upload` with its exact filename and SHA-256. The
worker rechecks scope and permissions, allocates a provider file ID, multipart
uploads a bounded document/data artifact, requests no default domain visibility
and no folder/sharing changes, and confirms the returned metadata and exact
media bytes using independent GET requests. No authenticated browser uploads,
arbitrary local paths, overwrites, existing-folder targets or automatic retries.
If a response is uncertain, inspect the indicated Drive file ID before retrying.

Provider-specific behavior and access still require real consent and account
acceptance testing. References: [Drive files.create](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/create),
[files.generateIds](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/generateIds),
[files.get](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/get).
