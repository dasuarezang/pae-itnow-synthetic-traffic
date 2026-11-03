"""The lab inside the MORFEO tools image (container.py), the state that works on both sides (state.py) and the list of
images of a bundle (bundle.py)."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from morfeo_lab import bundle, config, container, state
from morfeo_lab.paths import ROOT


def lab(provider="kind"):
    with mock.patch.object(config, "read_resources", return_value={}):
        cfg = config.load_lab(str(ROOT / "config" / "lab.yaml"))
    cfg["cluster"]["provider"] = provider
    return cfg


class Container(unittest.TestCase):
    def setUp(self):
        container._kubeconfig_done.clear()

    def test_outside_the_image_nothing_changes(self):
        with mock.patch.dict(os.environ, {"MORFEO_CONTAINER": ""}):
            self.assertIsNone(container.node_host(lab()))
            self.assertEqual(container.prometheus_urls(lab()), ["http://localhost:9090"])
            self.assertEqual(container.listen_address(), "127.0.0.1")
            with mock.patch.object(container, "run") as run:
                container.ensure_kubeconfig(lab())
            run.assert_not_called()

    def test_inside_the_image_the_cluster_is_reached_by_its_node(self):
        with mock.patch.dict(os.environ, {"MORFEO_CONTAINER": "1"}):
            self.assertEqual(container.node_host(lab()), "morfeo-control-plane")
            self.assertEqual(container.prometheus_urls(lab()), ["http://morfeo-control-plane:30090"])
            self.assertEqual(container.listen_address(), "0.0.0.0")
            self.assertIsNone(container.node_host(lab("existing")))   # another cluster: its own kubeconfig

    def test_the_internal_kubeconfig_is_written_once_and_only_for_an_existing_cluster(self):
        with mock.patch.dict(os.environ, {"MORFEO_CONTAINER": "1"}), \
                mock.patch.object(container, "out", return_value="other\n"), \
                mock.patch.object(container, "run") as run:
            container.ensure_kubeconfig(lab())
            run.assert_not_called()   # not created yet
        with mock.patch.dict(os.environ, {"MORFEO_CONTAINER": "1"}), \
                mock.patch.object(container, "out", return_value="morfeo\n"), \
                mock.patch.object(container, "run") as run:
            container.ensure_kubeconfig(lab())
            container.ensure_kubeconfig(lab())
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args[0][0], ["kind", "export", "kubeconfig", "--internal", "--name", "morfeo"])
            container.ensure_kubeconfig(lab(), force=True)   # right after up created it
            self.assertEqual(run.call_count, 2)


class PortableState(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="morfeo-state-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.object(state, "STATE_FILE", self.tmp / "state.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_paths_below_the_repository_are_relative_to_the_lab(self):
        self.assertEqual(state.portable(ROOT / "targets" / "bank-api.yaml"), "targets/bank-api.yaml")
        self.assertEqual(state.portable(ROOT.parent / "backend-java" / "target" / "x.jar"),
                         "../backend-java/target/x.jar")
        self.assertEqual(state.stored_path("targets/bank-api.yaml"), (ROOT / "targets" / "bank-api.yaml").resolve())

    def test_a_state_of_another_machine_falls_back_to_the_name(self):
        """An old state written on Windows, read inside the image (or the other way round)."""
        cfg = lab()
        state.save(cfg, {"target": r"C:\nowhere\targets\bank-api.yaml", "target_name": "bank-api"})
        self.assertEqual(state.current_target(cfg, None, check_files=False).name, "bank-api")

    def test_the_state_written_now_is_read_back(self):
        cfg = lab()
        state.save(cfg, {"target": state.portable(ROOT / "targets" / "bank-api.yaml"), "target_name": "bank-api"})
        saved = json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(next(iter(saved["clusters"].values()))["target"], "targets/bank-api.yaml")
        self.assertEqual(state.current_target(cfg, None, check_files=False).name, "bank-api")


class Bundle(unittest.TestCase):
    def test_every_image_the_lab_runs_is_in_the_bundle(self):
        cfg = lab()
        images = [i for i, _ in bundle.wanted(cfg)]
        for image in (cfg["cluster"]["node_image"], cfg["monitoring"]["prometheus_image"],
                      cfg["monitoring"]["grafana_image"], cfg["monitoring"]["postgres_exporter_image"],
                      "postgres:16", "eclipse-temurin:21-jre"):
            self.assertIn(image, images)
        self.assertTrue(any(i.startswith("morfeo/generator:") for i in images))
        self.assertTrue(any(i.startswith("morfeo/app-agents:") for i in images))
        self.assertIn(bundle.tools_image(), images)
        self.assertEqual(len(images), len(set(images)))

    def test_file_names_are_safe(self):
        self.assertEqual(bundle._file_name("quay.io/x/y:v1"), "quay.io_x_y_v1.tar.gz")


if __name__ == "__main__":
    unittest.main()
