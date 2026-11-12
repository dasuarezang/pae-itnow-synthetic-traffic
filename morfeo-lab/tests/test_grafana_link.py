"""The Grafana links that `run` prints (live) and writes in the results (fixed range)."""
from __future__ import annotations

import unittest

from morfeo_lab.dashboard import JMETER, SERVER
from morfeo_lab.run.execute import grafana_link

LAB = {"monitoring": {"enabled": True, "grafana": True, "grafana_url": None}, "cluster": {"ports": {"grafana": 3000}}}


class GrafanaLink(unittest.TestCase):
    def test_live_view_ends_now_and_refreshes(self):
        # Grafana evaluates the 'now' figures at the end of the range: a planned end in the future has no data
        url = grafana_link(LAB, "r1", "plan", 1000.0, None)
        self.assertTrue(url.startswith("http://localhost:3000/d/morfeo-load-tests/load-tests?orgId=1"))
        self.assertIn("&var-run=r1&var-scenario=plan", url)
        self.assertTrue(url.endswith("&from=1000000&to=now&refresh=5s"))

    def test_jmeter_view_live(self):
        url = grafana_link(LAB, "r1", "plan", 1000.0, None, view=JMETER)
        self.assertIn(f"/d/{JMETER[0]}/{JMETER[1]}?", url)
        self.assertTrue(url.endswith("&to=now&refresh=5s"))

    def test_finished_run_keeps_its_fixed_range(self):
        url = grafana_link(LAB, "r1", "plan", 1000.0, 1600.5, view=SERVER)
        self.assertTrue(url.endswith("&from=1000000&to=1600500"))
        self.assertNotIn("refresh", url)

    def test_own_grafana_url(self):
        lab = {**LAB, "monitoring": {"enabled": True, "grafana": True, "grafana_url": "http://grafana.example:3000/"}}
        url = grafana_link(lab, "r1", "plan", 1000.0, None)
        self.assertTrue(url.startswith("http://grafana.example:3000/d/morfeo-load-tests/load-tests?"))

    def test_no_grafana_no_link(self):
        lab = {**LAB, "monitoring": {"enabled": True, "grafana": False}}
        self.assertIsNone(grafana_link(lab, "r1", "plan", 1000.0, None))


if __name__ == "__main__":
    unittest.main()
