"""Generate isolated Terraform staging directories. No provider calls or apply."""
import argparse
import json
from pathlib import Path

BASE=Path(__file__).resolve().parent
TARGETS=("aws","gcp","azure")
HOST_CHECK="""
# The operator-supplied image must already provide the hypervisor.
test -c /dev/kvm || { echo 'KVM unavailable on this host' >&2; exit 1; }
command -v qemu-system-x86_64 >/dev/null
getent group kvm >/dev/null
"""


def prepare(target,output):
    if target not in TARGETS:
        raise ValueError("Unknown cloud target")
    template=json.loads((BASE/target/"main.tf.json").read_text())
    resources=template["resource"]
    if target=="aws":
        # Keep the existing standard deployment on its original provider.
        template["terraform"]["required_providers"]["aws"]["version"]="~> 6.0"
        resources["aws_launch_template"]={"floki_vm":{
            "name_prefix":"floki-vm-","cpu_options":{"nested_virtualization":"enabled"}}}
        resources["aws_instance"]["floki"]["launch_template"]={
            "id":"$"+"{aws_launch_template.floki_vm.id}",
            "version":"$"+"{aws_launch_template.floki_vm.latest_version}"}
    elif target=="gcp":
        resources["google_compute_instance"]["floki"]["advanced_machine_features"]={
            "enable_nested_virtualization":True}
    else:
        # Azure capability depends on the actual SKU, region and image.
        # Do not automatically disable Trusted Launch to obtain it.
        template["variable"]["vm_size"]["description"]="Approved Azure size supporting the required virtualization and security settings"
    output=Path(output)
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    (output/"bootstrap.sh").write_text((BASE/"bootstrap.sh").read_text()+HOST_CHECK)
    directory=output/target
    directory.mkdir(mode=0o700)
    (directory/"main.tf.json").write_text(json.dumps(template,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target",choices=TARGETS)
    parser.add_argument("output",type=Path,help="New staging directory")
    args=parser.parse_args()
    prepare(args.target,args.output)
