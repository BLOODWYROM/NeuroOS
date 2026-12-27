# Floki portable staging deployment — Linux, AWS, GCP and Azure

This is a private single-host staging package. It is **not** a cloud computer
fleet, managed multi-tenant service or authorization to incur cloud charges.
No provider credentials or cloud resources are required for the syntax and
provider-schema validation. The cloud templates deliberately use existing
reviewed private networks and operator-selected Linux images; they do not
create public IPs, open inbound ports, provision models or install secrets.
Review the network, boot image, encryption, quotas, region and cost before
any plan/apply. Actual provider provisioning and security acceptance require
authorized accounts and an infrastructure operator.

| Target | Definition | Boundary |
|---|---|---|
| Existing Linux host | `deployment/systemd/` and `deployment/cloud/bootstrap.sh` | Private direct TLS and per-account supervised process |
| AWS | `deployment/cloud/aws/main.tf.json` | Private EC2, reviewed existing security groups, encrypted EBS, IMDSv2 |
| Google Cloud | `deployment/cloud/gcp/main.tf.json` | Private Shielded VM, existing subnet, OS Login, no external IP |
| Azure | `deployment/cloud/azure/main.tf.json` | Private NIC and existing NSG, SSH keys only, Trusted Launch-compatible image |

## Validate without cloud credentials

Install a supported Terraform 1.x CLI and execute only schema validation:

```sh
for target in aws gcp azure; do
  terraform -chdir="deployment/cloud/$target" init -backend=false -input=false
  terraform -chdir="deployment/cloud/$target" validate
done
```

The provider plugins may be downloaded. Nothing is planned or provisioned.
The new CI job performs these commands and verifies the service units.
Provider version constraints resolve a compatible version; review and retain
the generated provider lockfile for a real deployment. Keep Terraform state
in a separate encrypted, permission-controlled backend; never commit state,
variable values or secrets. Cloud resources can incur ongoing costs. Do not
apply without explicit approval. Private VMs require operator-provisioned
VPN/bastion or private access and permitted egress; AWS/GCP/Azure access rules
and organization policy can affect reachability. The templates do not
provision NAT, firewall policies, DNS, certificates, identity roles, GPU
capacity, container daemon, persistent external storage or alerts.

## CI-verified release bundle for Linux x86_64 / Python 3.12

The `cloud-release` CI job builds a dependency-complete wheelhouse from the
exact checked-out commit, verifies all manifest entries, installs the wheel
without package-index access into a new virtual environment, and launches
actual private HTTPS and worker processes. The authenticated smoke test
checks account isolation, CSRF, durable queue delivery and a downloaded Word
document. The separate live-model job runs the hosted smoke with actual
Ollama inference. CI publishes the bundle as the push-run artifact
`floki-linux-x86_64-py312-COMMIT`; the bundle contains no cloud credentials,
workspace data, TLS keys or Terraform state.

Build it locally on a trusted Linux x86_64 build host with Python 3.12 and
package-index access:

```sh
bash deployment/cloud/build-release.sh /private/new-floki-release
python /private/new-floki-release/verify-release.py /private/new-floki-release
```

Use the artifact from the reviewed successful CI run for the intended commit.
The checksum manifest detects missing, added, or changed files but is not a
signature or independent guarantee of provenance. Review the CI run and
verify the embedded REVISION against the intended commit before transfer.
The release bundle is specific to Linux x86_64/Python 3.12; build compatible
wheels separately for other hosts. It does not include model weights, Docker
images, Chromium guests or VM guest kernels.

For a **fresh authorized Linux server**, transfer the extracted bundle via
the approved private connection, copy it into private root-owned storage with
no symlinks or group/world-writable ancestors (for example a dedicated
directory in /root), and verify the manifest before privileged installation.
As the server operator:

```sh
sudo python3 /root/floki-release/verify-release.py /root/floki-release
sudo bash /root/floki-release/install-release.sh
```

This creates the service identity, installs the exact offline wheelhouse
into /opt/floki/venv, records REVISION and installs the service units. It
refuses an existing installation and does not overwrite a live service,
start a public endpoint, create accounts, pull a model or provision cloud
resources. A failed install may leave partial files for operator review.
On a prepared host continue with steps 3–6 below; do not mistake installed
units for a running authenticated deployment. For an existing deployment,
stop workers, take and rehearse an encrypted backup, then stage an operator-
reviewed upgrade and rerun all live acceptance checks. No automatic destructive
upgrade or rollback of user data is performed.

## Install the same release on any prepared Linux host

1. Require modern systemd, Python 3.10+, encrypted live storage and swap, an
   operator-reviewed rootless container daemon with resource limits, and
   Ollama running privately. Use the reviewed cloud VM image or a pre-existing
   Linux server. Run `sudo sh deployment/cloud/bootstrap.sh` if the cloud
   bootstrap has not run. This only creates the Floki service user/directories.
2. Build a wheel from the reviewed Git commit on a trusted build machine.
   Prepare an offline wheelhouse of that exact wheel and pinned, verified
   dependencies. Transfer the wheelhouse via approved private access; verify
   its SHA-256 manifest on the host. As the operator, install to a root-owned
   virtual environment:

   ```sh
   sudo python3 -m venv /opt/floki/venv
   sudo /opt/floki/venv/bin/pip install --no-index \
     --find-links /secure/reviewed-wheelhouse 'neuroos-agent[documents]==1.0.0'
   ```

3. Securely provision a certificate/key for the exact HTTPS origin. Place the
   full chain and the private key in `/etc/floki/tls/` with the private key
   owned by `floki` and mode 0600. Never use a self-signed certificate as a
   substitute for externally trusted TLS. Copy and edit
   `hosted.env.example` as `/etc/floki/hosted.env` (root-owned 0600);
   select the actual origin and port. The included unit binds **loopback
   only**; use an authorized private tunnel whose hostname and port match
   the certificate. No public listener is enabled by the example.
4. Provision an admin account as the service user from an interactive terminal
   (choose the actual origin; password is prompted, not passed in argv):

   ```sh
   sudo -u floki /opt/floki/venv/bin/neuroos account --root /srv/floki \
     --origin https://YOUR_PRIVATE_HOST:8443 create admin --role admin
   sudo -u floki /opt/floki/venv/bin/neuroos account --root /srv/floki \
     --origin https://YOUR_PRIVATE_HOST:8443 worker-dir admin
   ```

   The printed directory includes a 32-character tenant ID. For each
   authorized tenant copy `worker.env.example` as
   `/etc/floki/workers/TENANT_ID.env`, root-owned 0600. Set the real model,
   immutable existing code/browser image references and dedicated rootless
   Docker socket. Install the reviewed deny-default browser seccomp profile
   as `/etc/floki/browser-seccomp.json`. Do not reuse the CI browser fixture
   as a hardened production browser. Restrict/deny the chosen socket to the
   API service; its included inaccessible-path policy covers conventional
   rootful/rootless socket locations, not arbitrary operator paths.
5. Install the two reviewed unit files in `/etc/systemd/system/`, then:

   ```sh
   sudo systemctl daemon-reload
   sudo systemctl enable --now floki-hosted.service
   sudo systemctl enable --now floki-worker@TENANT_ID.service
   sudo systemctl status floki-hosted.service floki-worker@TENANT_ID.service
   ```

   The worker starts with real configured runtimes or fails closed.
   OAuth, paid models and MCP are optional and require separately reviewed
   root-owned service overrides/secret configuration. Do not put API secrets
   in unit argv, Terraform, or a shared env example. See [hosted](hosted.md)
   and [operations](operations.md).

6. Run the `neuroos release-check` command described in [operations](operations.md)
   using the exact deployment parameters and `--require-workers`. Validate
   live TLS, model inference, container isolation, browser and provider tasks,
   backup/restore drill and monitoring. Perform an independent security
   assessment. A passing staging preflight is **not** certification.

**Limitations:** server and worker share the service UID because the current
single-host SQLite/workspace architecture requires access to private data.
Service hardening is defense in depth, not isolation from a compromised
same-UID process, Docker daemon or host administrator. Cloud templates
provision a staging VM after operator approval, not per-session VM isolation,
distributed storage, database leases, managed connectors or public deployment.

## Private cloud computer option

The same worker and dashboard run on a prepared Linux host on any of the
three providers. The worker owns each session. No additional network listener
is needed. Review [computer controls and limits](computer.md) before enabling.
Use a reviewed image ID and a supported, configured Kata runtime on a host
where nested or hardware virtualization has been verified. The cloud templates
alone do not establish this. Confirm the actual hypervisor, kernel separation
and resource accounting before offering desktop access to other users.

Set FLOKI_COMPUTER_OPTIONS in the root-owned tenant environment file using
the example in deployment/systemd/worker.env.example. The worker launches
a temporary guest, checks the selected explicit runtime, obtains a real
screenshot and removes the guest before publishing desktop capability.
A failed check stops startup. Systemd retries according to the service unit.
Each objective permits three allocation attempts and the worker supports
two simultaneous active desktops. Turn off the option on unsuitable hosts.

For a uniform fleet, add --require-workers, --computer-image, --computer-runtime
and optionally --vision-model to the existing release-check arguments.
The read-only check compares the requested image, runtime and model against
each online worker and checks the Unix socket type and permissions. A passing
check does not establish VM isolation or validate model quality. Backups
require workers to be stopped and all desktop recovery markers cleared
through the original worker and Docker daemon.

## KVM-only desktop worker

On an authorized host with working virtualization, use the
[VM image build instructions](computer.md) and verify the reviewed digest.
Run the smoke test as the worker identity with access to KVM.

    neuroos vm-check --vm-bundle /opt/floki/vm --computer-image sha256:DIGEST

This explicitly boots two local VMs, verifies different kernel boot IDs,
screens and separate files using the same name, and closes both guests.
It neither calls a cloud API nor certifies the hypervisor. Reserve at least
4 GiB for guest RAM plus overhead, model and worker memory. The service
definition floki-vm-worker@.service restricts device access to KVM and
does not require the Docker daemon. It is an alternative to floki-worker@
for that work directory. Configure FLOKI_VM_DIGEST, FLOKI_VISION_MODEL,
FLOKI_MODEL, FLOKI_OLLAMA_PORT and FLOKI_CONCURRENCY in the per-tenant
environment. The dedicated unit only exposes the offline desktop and
local model. The standard worker supports additional services.

Cloud templates describe the outer host. VM instances are created inside
that host on demand, without provider credentials in Floki. Verify hardware
virtualization availability on the actual host. A passing Terraform check
does not validate nested virtualization or establish a running deployment.

## Prepare a private VM host template

For a separate staging project, generate an independent Terraform directory
for a selected provider. Existing templates, state and infrastructure stay
untouched. Example for Google Cloud on a trusted build machine with Terraform installed:

    python deployment/cloud/prepare_vm_host.py gcp /tmp/floki-vm-host
    terraform -chdir=/tmp/floki-vm-host/gcp init -backend=false -input=false
    terraform -chdir=/tmp/floki-vm-host/gcp validate

Use aws, gcp or azure with a new destination per target. AWS uses a separate
v6 provider constraint and a launch template requesting nested virtualization.
Google Cloud enables nested virtualization on the private compute instance.
Azure retains secure boot and vTPM and requires the operator to select a
compatible host. Support can vary with region, machine and security type.
The generated startup script checks for KVM, the kvm group and QEMU on
the supplied machine image. Check the startup logs and run vm-check before
directing any work to it. Startup script failure alone may leave a billable
instance running. Review costs, network, plan and provider policy separately.
No provider commands that create, resize or delete machines are run in CI.

## Worker validation

With `--require-workers`, preflight compares each enabled workspace's
heartbeat against the requested model and loopback port, configured sandbox
and browser images, browser policy digest and optional desktop and vision
settings. Restart old workers before relying on this check. A matching
heartbeat reports configuration. Exercise actual tasks on the staging host.

The worker units mount an empty read-only tenant directory and bind only
the selected workspace writable. Bootstrap also creates a shared maintenance
lock file. Preserve its inode across upgrades. The identity database remains
readable for account checks. The CI mount probe uses two disposable workspaces
and an unprivileged process. Shared service identity, access to runtime
sockets and shared host resources still require a trusted host. Validate
the complete service and private storage on each deployment before rollout.


## Mac and hosted acceptance are separate

The native Mac app continues to use its loopback services and locally
authorized Accessibility, speech and screen permissions. A private hosted
workspace is a separate authenticated workspace accessible from the Mac's
browser; it cannot silently operate the physical Mac or synchronize local
history. Do not tunnel the unauthenticated loopback API or expose the Mac's
Accessibility controller. For native Mac updates and live tests see
[macOS](macos.md). Provisioning, domain/TLS trust, remote workers and provider
consent must be checked on the chosen authorized host; an ephemeral CI
runner is not a persistent cloud deployment.
