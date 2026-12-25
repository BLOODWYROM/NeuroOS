# Floki operations and recovery (single-host preview)

Use an encrypted host filesystem for all live identity/work data, backups, swap and temporary files. Application data is not transparently encrypted at rest; provider credentials are encrypted in the separate AES-GCM vault. Do not store regulated or confidential data until your infrastructure and threat model have been reviewed.

## Offline backup / disaster recovery

Stop the hosted service or local dashboard **and every relevant worker**, including older binaries. The supported CLI entrypoints share maintenance locks; backup acquires exclusive locks and also checks legacy worker locks. A lock protects cooperating processes, not arbitrary scripts or a root administrator. Resolve prior sandbox/browser recovery markers before backing up. Keep the backup key outside the data directory, independent of the provider vault key, and store both keys securely in separate backed-up locations.

```sh
# Generate a new 32-byte backup key once. Never overwrite an existing key.
neuroos vault-key /private/floki-backup.key
# The root is either a hosted identity root or a local work directory (chmod 700).
neuroos backup --root /private/floki-data --output /private/backups/floki-2026.floki --key /private/floki-backup.key
neuroos verify-backup --input /private/backups/floki-2026.floki --key /private/floki-backup.key
# Restore into a NEW directory, with the old root retained for recovery.
neuroos restore --input /private/backups/floki-2026.floki --target /private/floki-restored --key /private/floki-backup.key
```

Archives stream AES-256-GCM authenticated ciphertext, reject replacement of an existing backup, and contain SQLite snapshots plus artifacts, repository and research data. The backup is bounded to 2 GiB and 100,000 members; larger deployments need a reviewed infrastructure-level snapshot strategy. Verification authenticates before parsing, rejects invalid paths, links and special files and runs SQLite integrity checks. It uses restricted temporary plaintext files, so use encrypted temporary storage. Restore never overwrites an existing root. It revokes identity sessions and pending OAuth state, disables recurring schedules/webhooks, and changes unfinished jobs to interrupted, clearing pending approvals. Operator/user review is required before resuming anything. Provider tokens may expire or be revoked; reconnect where needed. Backup contents do not include service configuration, HTTPS keys, OAuth app configuration, the provider vault key, the backup key, or the desktop lab audit DB; keep these separately as needed. Backups preserve past data and are not a substitute for retention/erasure management.

## Quotas and provider cost

Workers default to 1,000 attempted local model requests and 100 remote requests per workspace per UTC day. Lower them with `--daily-model-calls` and `--daily-remote-calls`. Zero blocks dispatch. Quotas are persisted and atomically enforced across concurrent jobs. For OpenAI, configure both a price per model and an estimated daily spend limit before the worker starts:

```sh
neuroos worker --model YOUR_LOCAL_MODEL --openai-model YOUR_REMOTE_MODEL \
  --openai-price YOUR_REMOTE_MODEL:INPUT_USD:OUTPUT_USD --daily-remote-usd 2 \
  --daily-remote-calls 15
```

Prices are per million tokens, supplied by the operator. A conservative estimated reservation (payload bytes plus framing headroom and maximum output tokens) is charged against the local budget before dispatch and not refunded on failure. Actual usage-derived estimates remain reported separately. These budgets are not a guarantee of the provider bill: the model provider's tariff, tools, fees and tokenization may differ. Configure provider-side project spending limits and rate limits separately. `/api/work/metrics` shows the current UTC day counters and reserved estimate for that workspace.

## Release and deployment boundaries

Do not publish the local HTTP dashboard on the internet. For the HTTPS hosted preview use dedicated service accounts, encrypted storage, private network/model endpoints, TLS renewal, a restricted per-tenant worker environment, and an independently reviewed backup/restore plan. Inspect `neuroos doctor`, actual CI and metrics before deployment. A public launch remains blocked on real provider consent and account validation, VM-grade tenant separation, security and load testing, infrastructure-specific monitoring/alerting, and deployment authorization. No cloud resources are provisioned automatically.

The admin-only hosted health API aggregates enabled accounts, sessions, worker states, task states and host filesystem free space without returning individual workspaces or objectives. The UI detects stale worker heartbeats. In-app notifications are durable per tenant, derived from actual approval and terminal events; acknowledgement never clears newer unobserved events. This is not external email, push, or infrastructure alert delivery.

Office revisions edit existing paragraphs/slide text or literal spreadsheet cells, preserve original files, and reopen and verify edited binaries. This is not pixel-perfect document layout editing; mixed inline text formatting may be simplified. Files with formulas, macros, external relationships or embedded objects are rejected by the editor.
