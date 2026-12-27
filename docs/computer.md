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
The push workflow also exercises a local Gemma 3 4B model in Ollama against
a real guest. Its test approves only an exact calculator launch, checks
the image changed, and requires the model to report the result with evidence.
This is a narrow acceptance case. General visual accuracy remains unmeasured.
Qwen3-VL 2B returned repeated truncated actions on this CPU test, including
with schema constraints. It has not passed this gate. Repeated malformed
visual responses pause the job so the owner can take control.

## Verification and file retention

Agent input is bound to the current frame. Before delivery the worker captures
another frame and compares its revision. A change requires the model to
reconsider the result. A disconnected or expired guest cannot be replaced
automatically on the agent's behalf. File output and screenshots remain
subject to the job's 24-artifact quota. Saving a guest text file as an
artifact requires an exact computer_export approval. It accepts a simple
filename in /workspace, decodes UTF-8, applies the existing text and CSV
checks, and verifies the stored bytes. Download other files before the
session ends. There is no continuous filesystem synchronization.

The hosted test starts an authenticated TLS server, a worker and a real
computer. It checks that a different account cannot see the frame, that
disabling the owner stops access, and that the guest is cleaned up.
This runs on a CI runner with a local test certificate. Production TLS and
a real cloud host still require separate verification.

## Dedicated VM desktops

A Linux x86-64 worker can boot a fresh kernel and memory-only filesystem for
each desktop. QEMU has no network adapter, writable host disk, host directory,
monitor or display server. The worker uses the same bounded input and image
protocol over a dedicated virtio serial port. Each VM has one vCPU, 2048 MiB
RAM and a 15-minute lifetime. Closing the guest discards its filesystem.
The worker checks the bundle digest before boot, verifies a real screen
at startup and kills the guest on shutdown. Linux parent-death signaling
ties each VM to the thread that launched it.

Build on a trusted x86-64 machine. Record a reviewed manifest digest outside
the bundle and install the three files read-only under an operator-owned
directory. The build uses distribution packages. Pin and review these for
the intended release and rebuild regularly for updates.

    docker build -f deployment/Dockerfile.vm --output type=local,dest=/tmp/floki-vm .
    sha256sum /tmp/floki-vm/SHA256SUMS

Use the following options on the worker and in release-check. Replace
DIGEST with the approved 64-digit value.

    --computer-runtime qemu-kvm --vm-bundle /opt/floki/vm --computer-image sha256:DIGEST

Install qemu-system-x86_64 with seccomp support on the non-root worker host.
Grant the service user access to /dev/kvm only on a dedicated host with a
reviewed virtualization policy. For cloud hosts confirm the selected machine
type, zone, nested virtualization and quotas. Choosing qemu-kvm requires
KVM and will never fall back. qemu-tcg is an explicit software test mode.
The image uses Debian amd64. It does not run a VM on a user's Mac.

For acceptance, set NEUROOS_TEST_VM_BUNDLE to the installed path and
NEUROOS_TEST_VM_RUNTIME to qemu-kvm. Run the virtual machine unittest module
to verify two simultaneous independent boot IDs, GUI input, file isolation
and process cleanup. This does not create or pay for a provider instance.
