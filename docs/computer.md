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
