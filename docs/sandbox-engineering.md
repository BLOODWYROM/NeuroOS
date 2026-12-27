# Phase 2 — scoped engineering workspaces and offline OCI execution

**Later implementation:** see [release readiness](release-readiness.md) for hosted authentication, additional provider integrations, parallel workers, manual browser control, PDF/Office reading and current remaining release gates.

## Using the engineering agent

Start the dashboard with an explicitly authorized local Git repository:

```bash
python -m neuroos dashboard --repo /absolute/path/to/your/repository
```

The Work composer offers **Snapshot authorized repository**. Checking it imports
the committed HEAD tree for that job, not working-tree changes, untracked files,
Git configuration, symlinks or submodules. It does not edit the original checkout.
The operator chooses the path at process startup; neither the model nor the HTTP
client can provide an arbitrary host path. Common credential filename patterns
are excluded, but committed source can still contain secrets. Never attach a
repository containing credentials or confidential data.

Alternatively, select **New source project** to create an empty job-local
workspace. The model can inspect the tree, read source ranges, make exact
SHA-guarded edits, create new source files, list changes, and export a real
Git-compatible patch or verified ZIP (2 MB output limit). Existing source
must be inspected before editing. Full file replacements require reading all
current lines; a targeted edit requires a uniquely matching observed text span.
The original source and job edits are kept separately. To use a patch:

```bash
git apply --check /path/to/change.patch
git apply /path/to/change.patch
```

Review the patch before applying. The tool does not create commits, push, deploy,
install dependencies, delete source files or apply patches to the real repository.

## Optional actual execution

Install and configure Docker on a supported host separately. Use a trusted local
Linux image containing `/bin/sh`, `tar`, `timeout` (coreutils) and the project
runtime/dependencies required by your task. Provision and pin your own image;
NeuroOS never downloads images. Obtain its immutable locally installed repository digest:

```bash
IMAGE=$(docker image inspect --format '{{index .RepoDigests 0}}' your-trusted-image)
python -m neuroos worker --model YOUR_LOCAL_MODEL --sandbox-image "$IMAGE"
```

If Docker uses a different local Unix socket, pass its absolute path with
`--docker-socket`. For example, a Docker Desktop installation may use
`"$HOME/.docker/run/docker.sock"`. The worker checks that the configured socket
exists, the exact image is locally available and it declares no writable volumes.
No remote Docker host, model-specified image or host-shell fallback is supported.

The model can propose a real argument vector such as
`["python", "-m", "unittest", "discover"]` for a project. All sandbox commands
require exact user approval regardless of the general file-write approval setting.
Approvals are bound to the current source fingerprint. The runtime makes a stopped
named container first, sends a bounded tar snapshot over stdin, executes only
inside that container, reads actual output and inspects the container exit status.
An exit failure, timeout or cancellation is not a successful receipt. Editing
source invalidates stale test receipts. Output is capped; completed subprocess
status is not evidence that a particular test suite was actually run correctly.

Container policy: no network, no mounts of the host or Docker socket, read-only
image, no Linux capabilities, non-root UID, no-new-privileges, PID/CPU/memory/file
limits, bounded temporary writable filesystems, health checks disabled, no
automatic image pull or restart, host-side timeouts and in-container command
timeout, and cleanup by exact container name. Crash recovery records names
locally and requires the original socket before removing unconfirmed containers.
The worker refuses more executions when cleanup is unconfirmed. On host/daemon
failure there is no absolute cleanup guarantee. The operator must inspect Docker
if recovery fails. A trusted image and trusted local Docker daemon are required;
a container is not a proven VM-strength boundary.

Workspace changes inside an execution container are intentionally disposable.
Use source-edit tools to persist changes. No dependency download or external
network access is available. Prepare dependencies in the trusted image before
running work. Do not expose Docker or this dashboard to untrusted users.

## Optional offline browser preview

With a trusted image that contains Python Playwright and compatible Chromium
with a functioning Chromium sandbox, additionally enable:

```bash
python -m neuroos worker --model YOUR_LOCAL_MODEL --sandbox-image "$IMAGE" --browser-preview
```

Ask for a screenshot of a repository HTML file. The approved operation renders
the file in an offline, ephemeral Chromium, verifies a 1280×800 PNG and offers
the actual screenshot as a downloadable/previewable artifact. There is no
live external URL navigation, persistent browser session, form submission,
network egress, host desktop access, or user takeover yet. Chromium sandbox
support is required; the adapter does not disable the browser sandbox to make
a preview work. Browser and true container execution are infrastructure-gated.

## Validated in this development workspace

- Real committed Git snapshot and credential-like path/symlink exclusions.
- Actual source editing, revision checks, inspection-before-edit enforcement.
- Patch generated, checked and applied in a separate clean Git checkout, including
  added empty file and missing trailing newline. Original repository unchanged.
- New source project and actual ZIP export; archive reopened and contents checked.
- HTTP permission boundary for operator-selected repository; no API host paths.
- Mandatory sandbox approval and stale-source rejection, failure receipts and
  durable cleanup registry (Docker transport is mocked only for targeted tests).
- Existing phase-1 tests continue to pass.
- Real Docker integration test is separately gated via
  `NEUROOS_TEST_SANDBOX_IMAGE` and included in CI. It was skipped locally because
  no Docker daemon is present; unprivileged Linux namespaces were also denied.
  Chromium executable and Ollama were unavailable locally. Do not claim live
  model, OCI or browser behavior until those integration checks run successfully.

Next: isolated live browser control and research with egress controls and
source attribution; semantic verification of engineering outcomes, project
history and user-authorized Git branch/PR integration.

For Docker containerd image stores, prefer a trusted, already pulled repository digest (`repository@sha256:…`). Local image IDs are accepted when the daemon resolves them; mutable tags are never accepted. For custom builds, publish to your controlled registry and pull by digest before enabling the worker.

## Portable Git branch delivery

Ask Floki to inspect the source, modify it and export a Git bundle.
`repo_export_branch` requires a source workspace and exact approval tied to
its fingerprint. It writes a local `.bundle` with a `floki/<label>` branch
and a real commit. An imported project has a reconstructed baseline parent
from the authorized files. It does not include the upstream Git graph,
uncommitted host edits or excluded files. A new project starts with one commit.
The exporter uses temporary bare Git repositories, verifies the bundle and
tree, and never checks out the project or publishes a ref. The 2 MB artifact
limit applies. Tests clone the resulting branch and compare both revisions.
Use patch export to apply changes to a project with upstream history.
Review downloaded code before running it. Remote pushes and PR creation remain
separate capabilities.

## Cold container startup

A stopped Docker container can take longer to prepare on a cold runner. The
terminal and browser now give this step a separate 45-second deadline with
cancellation checks every 250 ms. No command is launched if creation fails,
times out or is cancelled. The approved command timeout starts at dispatch.
The user-visible duration includes creation. The named cleanup and recovery
policy applies on all paths. The workflow never replays an uncertain start.

## Reviewed GitHub drafts

A delivered repository job must cite a successful patch export matching
the current workspace. Review the full patch and target offline first.

```sh
neuroos draft-pr --work-dir memory/work --job JOB_ID --repo OWNER/REPO --base main --title "Update report"
```

To authorize, repeat the exact command with `--approve DIGEST` from that
review. Supply a dedicated repository-scoped `FLOKI_GITHUB_PUBLISH_TOKEN`
to that operator process only. Keep it out of worker and model environments.
Review target automation before authorizing. A push or draft can trigger CI.

Floki checks the pinned base commit and file hashes, creates a single commit
on a new `floki/JOB_ID` branch, and reads back the tree, commit, branch and
draft. It never force-pushes or merges. A timeout can leave a branch or draft
on GitHub. Inspect GitHub and the job log manually after an uncertain outcome.
A durable dispatch event prevents automatic replay for that job.

This path accepts up to 50 added or modified UTF-8 files totaling 500 KB.
It excludes GitHub workflow directories, root Git control files, deletions,
and incomplete or oversized tree responses. The operator must review code
and secrets. Tests exercise real local Git and a GitHub API contract fixture.
Live publication in a designated test repository remains a release gate.
