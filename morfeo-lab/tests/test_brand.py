"""The MORFEO logo on the pages of the lab: results, history, breaking point, the stress panel and Grafana."""
from __future__ import annotations

import base64
import importlib.util
import json
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from morfeo_lab import brand, breaking, config, dashboard, kube, report, stresscontrol

LAB = config.load_lab()


class Logo(unittest.TestCase):
    def test_the_logo_is_a_valid_svg_without_anything_from_outside(self):
        root = ET.fromstring(brand.logo_svg())
        self.assertTrue(root.tag.endswith("svg"))
        self.assertNotIn("href", brand.logo_svg())          # no external images, fonts or links
        self.assertNotIn("<script", brand.logo_svg())

    def test_the_data_uri_holds_the_svg(self):
        uri = brand.logo_uri()
        self.assertTrue(uri.startswith("data:image/svg+xml;base64,"))
        self.assertEqual(base64.b64decode(uri.split(",", 1)[1]).decode("utf-8"), brand.logo_svg())


class Pages(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="morfeo-brand-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_the_results_and_the_history_show_it(self):
        (self.tmp / "20261116-120000-demo").mkdir()
        report.write_run_index(self.tmp / "20261116-120000-demo" / "index.html", "20261116-120000", "demo", [])
        report.write_history(self.tmp)
        for page in ("20261116-120000-demo/index.html", "index.html"):
            text = (self.tmp / page).read_text(encoding="utf-8")
            self.assertIn(brand.logo_uri(), text)
            self.assertIn('rel="icon"', text)

    def test_breaking_point_shows_it(self):
        text = breaking.page({"run": "r", "scenario": "s", "outcome": "manual", "steps": [], "criteria": {},
                              "resources": []})
        self.assertIn(brand.logo_uri(), text)


class StressPanel(unittest.TestCase):
    def test_the_lab_mounts_the_logo_next_to_the_script(self):
        cm, rest = stresscontrol.manifests(LAB, kube.Kube(LAB), "gen:1")
        self.assertEqual(json.loads(cm)["data"]["logo.svg"], brand.logo_svg())

    def test_the_panel_shows_it_and_works_without_it(self):
        folder = Path(tempfile.mkdtemp(prefix="morfeo-panel-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        shutil.copy(stresscontrol.SCRIPT, folder / "stresscontrol.py")
        spec = importlib.util.spec_from_file_location("panel_without_logo", folder / "stresscontrol.py")
        panel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(panel)
        self.assertNotIn("__LOGO__", panel.page())
        self.assertNotIn("<img", panel.page())
        (folder / "logo.svg").write_text(brand.logo_svg() + "\n", encoding="utf-8")
        self.assertIn(f'<img src="{brand.logo_uri()}"', panel.page())
        self.assertNotIn("__ICON__", panel.page())


class Grafana(unittest.TestCase):
    def test_the_row_of_buttons_starts_with_the_logo(self):
        content = dashboard.controls_panel("http://stop", "http://kill")["options"]["content"]
        self.assertLess(content.index(brand.logo_uri()), content.index("Stress control"))


if __name__ == "__main__":
    unittest.main()
