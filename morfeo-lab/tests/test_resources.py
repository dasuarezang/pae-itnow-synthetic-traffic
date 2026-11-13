"""`morfeo-lab resources`: CPU and memory chosen on this machine, applied on top of lab.yaml and the application files."""
from __future__ import annotations

import argparse
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from morfeo_lab import config, resources
from morfeo_lab.errors import LabError

ROOT = Path(__file__).resolve().parent.parent


class Lab(unittest.TestCase):
    """A lab configuration in a temporary folder: resources.yaml goes next to it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="morfeo-resources-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.lab_file = self.tmp / "lab.yaml"
        self.lab_file.write_text("{}\n", encoding="utf-8")
        self.addCleanup(setattr, config, "_resources_path", config._resources_path)

    def resources(self, data) -> Path:
        p = self.tmp / "resources.yaml"
        p.write_text(yaml.safe_dump(data), encoding="utf-8")
        return p

    def lab(self) -> dict:
        return config.load_lab(str(self.lab_file))


class Generators(Lab):
    def test_without_the_file_the_lab_is_as_configured(self):
        lab = self.lab()
        self.assertEqual((lab["generators"]["cpu"], lab["generators"]["memory"]), ("2", "2Gi"))
        self.assertEqual(lab["_resources"], {})

    def test_the_file_is_applied_on_top_of_lab_yaml(self):
        self.lab_file.write_text(yaml.safe_dump({"generators": {"cpu": "3"}}), encoding="utf-8")
        self.resources({"generators": {"cpu": "4", "memory": "4Gi", "jvm_heap": "3g"}})
        gen = self.lab()["generators"]
        self.assertEqual((gen["cpu"], gen["memory"], gen["jvm_heap"]), ("4", "4Gi", "3g"))

    def test_the_heap_must_fit_in_the_memory_of_the_generator(self):
        self.resources({"generators": {"jvm_heap": "2g"}})   # lab.yaml: 2Gi
        with self.assertRaises(LabError) as cm:
            self.lab()
        self.assertIn("jvm_heap 2g does not fit", str(cm.exception))

    def test_less_memory_than_the_heap_of_lab_yaml_is_refused_too(self):
        self.resources({"generators": {"memory": "1Gi"}})   # lab.yaml heap: 1g
        with self.assertRaises(LabError):
            self.lab()

    def test_bad_values_and_typos_are_reported(self):
        self.resources({"generators": {"cpu": "lots", "memmory": "2Gi"}})
        with self.assertRaises(LabError) as cm:
            self.lab()
        self.assertIn("generators.cpu", str(cm.exception))
        self.assertIn("did you mean 'generators.memory'", str(cm.exception))


class Application(Lab):
    def test_app_and_database_get_exactly_what_was_chosen(self):
        self.lab()
        self.resources({"applications": {"bank-api": {"app": {"cpu": "2", "memory": "2Gi"},
                                                      "database": {"memory": "2Gi"}}}})
        t = config.load_target("bank-api", check_files=False)
        app = t.data["runtime"]["resources"]
        self.assertEqual(app["requests"], {"cpu": "2", "memory": "2Gi"})
        self.assertEqual(app["limits"], {"cpu": "2", "memory": "2Gi"})
        db = t.postgres["resources"]
        self.assertEqual((db["requests"]["memory"], db["limits"]["memory"]), ("2Gi", "2Gi"))
        self.assertEqual(db["limits"]["cpu"], "1")   # not chosen: as in the application file

    def test_other_applications_are_not_touched(self):
        self.lab()
        self.resources({"applications": {"other-app": {"app": {"cpu": "4"}}}})
        t = config.load_target("bank-api", check_files=False)
        self.assertEqual(t.data["runtime"]["resources"]["limits"]["cpu"], "1")


class Values(unittest.TestCase):
    def test_quantities(self):
        for kind, good, bad in (("cpu", ["2", "1.5", "500m"], ["two", "1m"]),
                                ("memory", ["768Mi", "2Gi", "3G"], ["2GB", "lots", "10Mi"]),
                                ("jvm_heap", ["1g", "1536m"], ["1.5g", "1G B", "2Gi"])):
            for v in good:
                self.assertIsNone(config.check_quantity(kind, v), f"{kind} {v}")
            for v in bad:
                self.assertIsNotNone(config.check_quantity(kind, v), f"{kind} {v}")

    def test_docker_memory_is_written_in_gb(self):
        self.assertEqual(resources.docker_memory_arg("12"), "12GB")
        self.assertEqual(resources.docker_memory_arg("12Gi"), "12GB")
        self.assertEqual(resources.docker_memory_arg("8192MB"), "8192MB")
        for bad in ("4GB", "lots"):
            with self.assertRaises(LabError):
                resources.docker_memory_arg(bad)


class WslConfig(unittest.TestCase):
    def test_existing_lines_change_and_the_rest_stays(self):
        text = "[wsl2]\nmemory=8GB\nswap=0\n\n[experimental]\nautoMemoryReclaim=dropcache\n"
        out = resources.set_wslconfig(text, memory="12GB", processors=6)
        self.assertIn("memory=12GB", out)
        self.assertIn("processors=6", out)
        self.assertNotIn("memory=8GB", out)
        self.assertIn("swap=0", out)
        self.assertIn("[experimental]\nautoMemoryReclaim=dropcache", out)
        self.assertLess(out.index("processors=6"), out.index("[experimental]"))   # inside [wsl2]

    def test_a_missing_section_is_added(self):
        out = resources.set_wslconfig("[experimental]\nsparseVhd=true\n", memory="10GB")
        self.assertTrue(out.startswith("[wsl2]\nmemory=10GB\n"))
        self.assertIn("sparseVhd=true", out)
        self.assertEqual(resources.set_wslconfig("", memory="10GB"), "[wsl2]\nmemory=10GB\n")

    def test_comments_are_left_alone(self):
        out = resources.set_wslconfig("[wsl2]\n# memory=4GB\n", memory="10GB")
        self.assertIn("# memory=4GB", out)
        self.assertIn("memory=10GB", out)


class DockerInsideTheImage(Lab):
    def test_the_wslconfig_of_a_windows_machine_is_set_from_the_container(self):
        """Inside the MORFEO image the system is Linux; morfeo.ps1 says the machine is Windows and mounts its file."""
        wsl = self.tmp / "wslconfig"
        wsl.write_text("[wsl2]\nmemory=8GB\n", encoding="utf-8")
        env = {"MORFEO_HOST_OS": "windows", "MORFEO_WSLCONFIG": str(wsl), "MORFEO_HOST_CPUS": "4"}
        with mock.patch.dict(resources.os.environ, env), mock.patch.object(resources.os, "name", "posix"):
            self.assertTrue(resources.windows_host())
            resources._set_docker("12GB", 2)
            with self.assertRaises(LabError):
                resources._set_docker(None, 8)   # more CPUs than the machine
        lines = wsl.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "[wsl2]")
        self.assertEqual(sorted(lines[1:]), ["memory=12GB", "processors=2"])

    def test_elsewhere_docker_is_not_touched(self):
        with mock.patch.dict(resources.os.environ, {"MORFEO_HOST_OS": ""}), \
                mock.patch.object(resources.os, "name", "posix"):
            with self.assertRaises(LabError):
                resources._set_docker("12GB", None)


class Saving(Lab):
    def test_values_are_saved_and_reset(self):
        lab = self.lab()
        p = config.resources_path()
        resources.set_values(p, "bank-api", {"app_cpu": "2", "gen_memory": "4Gi"}, reset=False,
                             generator_memory="2Gi")
        saved = yaml.safe_load(p.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"applications": {"bank-api": {"app": {"cpu": "2"}}}, "generators": {"memory": "4Gi"}})
        self.assertEqual(self.lab()["generators"]["memory"], "4Gi")
        resources.set_values(p, "bank-api", {}, reset=True, generator_memory="2Gi")
        self.assertEqual(yaml.safe_load(p.read_text(encoding="utf-8")), {})
        self.assertEqual(self.lab()["generators"], lab["generators"])

    def test_nothing_invalid_is_saved(self):
        self.lab()
        p = config.resources_path()
        with self.assertRaises(LabError):
            resources.set_values(p, "bank-api", {"gen_heap": "3g"}, reset=False, generator_memory="2Gi")
        self.assertFalse(p.exists())

    def test_application_values_need_an_application(self):
        self.lab()
        with self.assertRaises(LabError) as cm:
            resources.set_values(config.resources_path(), None, {"app_cpu": "2"}, reset=False, generator_memory="2Gi")
        self.assertIn("--application", str(cm.exception))

    def test_the_command_saves_and_shows(self):
        lab = self.lab()
        args = argparse.Namespace(application="bank-api", reset=False, docker_memory=None, docker_cpus=None,
                                  **{f: None for f in resources.FLAGS})
        args.gen_cpu, args.gen_memory = "3", "3Gi"
        with mock.patch.object(resources, "which", return_value=None):   # no Docker: nothing to measure
            self.assertEqual(resources.command(lab, args), 0)
        self.assertEqual(self.lab()["generators"]["cpu"], "3")
        args.gen_heap = "3g"   # 3g of 3Gi: more than 80 %
        with self.assertRaises(LabError):
            resources.command(lab, args)


class Capacity(Lab):
    def test_how_many_generators_fit(self):
        lab = self.lab()
        t = config.load_target("bank-api", check_files=False)
        notes = resources.capacity(lab, t, docker_bytes=16 * resources.GIB, docker_cpus=8)
        line = next(n for n in notes if n.startswith("Memory"))
        fixed = (resources.KUBERNETES_MEMORY + sum(resources.LAB_SERVICES_MEMORY.values()) + 768 * 2**20 + 2**30)
        self.assertIn(f"room for {int((16 * resources.GIB - fixed) // (2 * 2**30))} generators", line)
        # 8 CPUs minus the 0.1 of kindnet: three generators of 2 CPUs (four would ask for 8.1)
        self.assertTrue(any(n.startswith("CPU: Docker has 8 CPUs; 3 generators") for n in notes), notes)

    def test_generators_that_fit_count_the_cpu_kind_already_uses(self):
        # measured in kind with 8 CPUs: eight generators of 1 CPU left one Pending ("Insufficient cpu"), eight of
        # 900m all started
        lab, t = self.lab(), config.load_target("bank-api", check_files=False)
        for cpu, fit in (("1", 7), ("900m", 8), ("2", 3), ("7900m", 1)):
            lab["generators"]["cpu"] = cpu
            notes = resources.capacity(lab, t, docker_bytes=None, docker_cpus=8)
            self.assertTrue(any(n.startswith(f"CPU: Docker has 8 CPUs; {fit} generator") for n in notes), (cpu, notes))
        lab["generators"]["cpu"] = "8"   # every CPU of Docker: nothing is left for it on the node
        notes = resources.capacity(lab, t, docker_bytes=None, docker_cpus=8)
        self.assertTrue(any(n.startswith("! A generator asks for 8.0 CPUs") for n in notes), notes)

    def test_a_lab_that_does_not_fit_is_reported(self):
        lab = self.lab()
        t = config.load_target("bank-api", check_files=False)
        notes = resources.capacity(lab, t, docker_bytes=4 * resources.GIB, docker_cpus=1)
        self.assertTrue(any(n.startswith("! Docker has 4.0 GB") for n in notes), notes)
        self.assertTrue(any("A generator asks for 2.0 CPUs and Docker has 1" in n for n in notes), notes)

    def test_the_memory_of_the_lab_services_matches_the_manifests(self):
        """LAB_SERVICES_MEMORY is a copy of the limits in deploy/: it must follow them."""
        def limit(path: str, after: str) -> int:
            text = (ROOT / "deploy" / path).read_text(encoding="utf-8")
            block = text[text.index(after):]
            return config.parse_memory(re.search(r"limits:\s*\{[^}]*memory:\s*([\w.]+)", block).group(1))

        monitoring = (limit("monitoring/stack.yaml.j2", "- name: prometheus") +
                      limit("monitoring/stack.yaml.j2", "GF_AUTH_ANONYMOUS_ENABLED"))
        self.assertEqual(monitoring, resources.LAB_SERVICES_MEMORY["monitoring"])
        always = (limit("k8s/killswitch.yaml.j2", "containers:") + limit("k8s/stresscontrol.yaml.j2", "containers:") +
                  limit("k8s/postgres.yaml.j2", "- name: exporter") + sum(
                      config.parse_memory(m) for m in re.findall(
                          r"limits:\s*\{[^}]*memory:\s*([\w.]+)", (ROOT / "deploy/k8s/app.yaml.j2").read_text("utf-8"))))
        self.assertEqual(always, resources.LAB_SERVICES_MEMORY["always"])


if __name__ == "__main__":
    unittest.main()
