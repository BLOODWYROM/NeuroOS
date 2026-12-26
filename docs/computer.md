# Floki isolated computer

The evaluation image runs Xvfb, Openbox, a terminal, editor and calculator
on a 1120 × 700 display inside a dedicated OCI guest. Screen and input use
a bounded JSON channel on the attached container process. No VNC server,
shared host directories, host desktop access, Docker socket inside the guest
or external network access are required. The worker uses the same local
immutable image and cleanup checks as the existing command sandbox.

For an isolated integration test on a Docker host, build the evaluation image
and run the graphical tests from the repository root.

```sh
docker build --provenance=false -t floki-computer - < deployment/Dockerfile.computer
export NEUROOS_TEST_COMPUTER_IMAGE="$(docker image inspect --format '{{.Id}}' floki-computer)"
python -m unittest neuroos_tests.test_computer -v
```

The operator must review, patch and pin the image before use. Each computer
has a 15-minute hard lifetime, 600 actions and a 64 MB temporary workspace.
The default Docker container shares its host kernel. The optional Kata runtime
requires a configured virtualization-capable Linux worker. No public deployment,
provider subscription or VM activation follows from running tests.

## Control and model handoff

Add the following arguments to the existing worker for a single tenant.
The dashboard uses its existing authenticated endpoint. Only the worker
receives Docker access. Both processes require the same private work root
and service identity, with a short enough path for a Unix socket.

    --computer-image sha256:<locally-inspected-image-id>

The default runtime shares the worker kernel. An operator can instead specify
`--computer-runtime io.containerd.kata.v2` or `--computer-runtime kata-runtime`
on a host with that VM runtime installed. Container creation fails if the
selected runtime is unavailable. Confirm virtualization on each target host.

Manual objectives start paused and use no model. Enabling
`--vision-model <installed-local-vision-model>` also allows agent objectives
and resuming from a manual session. The agent receives screenshots, saves PNG
receipts, and requests approval for every input. Screen text is untrusted.
Approval is bound to an observed receipt and its current pixel fingerprint.
Paused input requires the latest per-tab control token and screen revision.
Manual frames and typed text are transient. Content still visible at handoff
can appear in stored screenshots. Do not enter secrets. Public research,
connectors and remote models are disabled on these objectives.

At most two computers per worker can be open. A session ends on cancellation,
completion, worker shutdown or expiry. Files vanish when the guest stops.
The worker reclaims abandoned guests from recovery markers before serving.
A restart never restores a guest's RAM or replays inputs.

## Workspace

When the worker advertises Computer, choose **I’ll control it** in the
composer, submit an objective and select **Take control**. For an agent
objective, first pause and wait for a safe boundary. **Resume Floki** passes
the desktop to the configured vision model. **Cancel** ends the job.
Returning to a paused desktop from another tab requires taking control again.

Click, Shift-click for double click, right-click, drag, scroll, or focus
the desktop to send individual keys. Use **Type text** for fast typing,
then **Enter** to submit. Tab and Esc are also available on the toolbar.
The view samples screenshots about every 1.25 seconds while visible.
Wait for confirmation after each input. Upload and download use simple
filenames in /workspace only. Uploaded copies cannot overwrite existing files.

The isolated-computer CI job uses a real worker, Docker, Chromium and X11.
It checks a file round trip through the dashboard and termination on Cancel.

## Local vision test

Dedicated desktop objectives with automatic, medium or instant effort use
a compact visual action format. Mixed objectives with required artifacts,
project inputs, planning or previous context use the general tool registry.
Both paths enforce the same validation, approvals and screenshot checks.
The push workflow also exercises a local Qwen3-VL 2B model in Ollama against
a real guest. Its test approves only an exact calculator launch, checks
the image changed, and requires the model to report the result with evidence.
This is a narrow acceptance case. General visual accuracy remains unmeasured.
