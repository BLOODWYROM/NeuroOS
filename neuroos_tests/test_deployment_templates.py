import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]/"deployment"

class DeploymentTemplateTests(unittest.TestCase):
    def test_provider_templates_private_by_construction(self):
        def read(name):
            return json.loads((ROOT/"cloud"/name/"main.tf.json").read_text())
        aws,gcp,azure=[read(n) for n in ("aws","gcp","azure")]
        vm=aws["resource"]["aws_instance"]["floki"]
        self.assertIs(vm["associate_public_ip_address"],False)
        self.assertIs(vm["root_block_device"]["encrypted"],True)
        self.assertEqual(vm["metadata_options"]["http_tokens"],"required")
        vm=gcp["resource"]["google_compute_instance"]["floki"]
        self.assertNotIn("access_config",vm["network_interface"])
        self.assertTrue(vm["shielded_instance_config"]["enable_vtpm"])
        self.assertNotIn("service_account",vm)
        vm=azure["resource"]["azurerm_linux_virtual_machine"]["floki"]
        nic=azure["resource"]["azurerm_network_interface"]["floki"]
        self.assertNotIn("public_ip_address_id",nic["ip_configuration"])
        self.assertTrue(vm["disable_password_authentication"])
        self.assertTrue(vm["secure_boot_enabled"])
        self.assertIn("azurerm_network_interface_security_group_association",azure["resource"])
        for spec in (aws,gcp,azure):
            serialized=json.dumps(spec)
            self.assertLessEqual(set(re.findall(r"var\.([A-Za-z_][A-Za-z0-9_]*)",serialized)),set(spec["variable"]))
            self.assertNotIn("0.0.0.0/0",serialized)
            self.assertNotIn("private_key",serialized)
            self.assertNotIn("secret_access_key",serialized)

    def test_bootstrap_and_supervisor_security(self):
        subprocess.run(["sh","-n",str(ROOT/"cloud"/"bootstrap.sh")],check=True)
        hosted=(ROOT/"systemd"/"floki-hosted.service").read_text()
        worker=(ROOT/"systemd"/"floki-worker@.service").read_text()
        for unit in (hosted,worker):
            self.assertIn("User=floki",unit);self.assertIn("UMask=0077",unit)
            self.assertIn("NoNewPrivileges=true",unit);self.assertIn("ProtectSystem=strict",unit)
        self.assertIn("--host 127.0.0.1",hosted)
        self.assertIn("InaccessiblePaths=-/run/docker.sock",hosted)
        self.assertIn("--work-dir /srv/floki/tenants/%i/work",worker)
        self.assertIn("--docker-socket",worker)
        vm=(ROOT/"systemd"/"floki-vm-worker@.service").read_text()
        for unit in (worker,vm):
            self.assertIn("BindReadOnlyPaths=/srv/floki/identity.sqlite3",unit)
            self.assertIn("TemporaryFileSystem=/srv/floki/tenants:ro",unit)
            self.assertIn("BindPaths=/srv/floki/tenants/%i/work",unit)
            self.assertIn("ReadWritePaths=/srv/floki/.maintenance.lock",unit)
            self.assertNotIn(" /srv/floki\n",unit)
            self.assertIn("-/etc/floki/tls",unit)


class PrivateHostTests(unittest.TestCase):
    def test_dedicated_templates_are_separate_and_fail_closed(self):
        import sys,tempfile
        with tempfile.TemporaryDirectory() as root:
            for target in ("gcp","aws","azure"):
                output=Path(root)/("staging-"+target)
                subprocess.run([sys.executable,str(ROOT/"cloud"/"prepare_vm_host.py"),target,str(output)],check=True)
                self.assertIn("test -c /dev/kvm",(output/"bootstrap.sh").read_text())
                subprocess.run(["sh","-n",str(output/"bootstrap.sh")],check=True)
                template=json.loads((output/target/"main.tf.json").read_text())
                resources=template["resource"]
                if target=="aws":
                    self.assertFalse(resources["aws_instance"]["floki"]["associate_public_ip_address"])
                    self.assertEqual(resources["aws_launch_template"]["floki_vm"]["cpu_options"]["nested_virtualization"],"enabled")
                if target=="gcp":
                    vm=resources["google_compute_instance"]["floki"]
                    self.assertTrue(vm["advanced_machine_features"]["enable_nested_virtualization"])
                    self.assertNotIn("access_config",vm["network_interface"])
                if target=="azure":
                    self.assertTrue(resources["azurerm_linux_virtual_machine"]["floki"]["secure_boot_enabled"])
