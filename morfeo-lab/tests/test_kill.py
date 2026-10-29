"""The emergency button: the service that kills the generators, the run that notices it, and how Grafana shows it."""
from __future__ import annotations

import importlib.util
import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import yaml

from morfeo_lab import config, dashboard, killswitch, kube
from morfeo_lab.errors import LabError
from morfeo_lab.run import generators

LAB = config.load_lab()
NS = LAB["namespaces"]

_spec = importlib.util.spec_from_file_location("killswitch_script", killswitch.SCRIPT)
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)


def gen_pod(name, phase="Running", run="r1", scenario="demo", job="morfeo-r1-demo", deleting=False):
    meta = {"name": name, "labels": {"morfeo.io/run": run, "morfeo.io/scenario": scenario, "job-name": job}}
    if deleting:
        meta["deletionTimestamp"] = "2026-10-29T12:00:00Z"
    return {"metadata": meta, "status": {"phase": phase}}


class FakeApi:
    """Answers like the Kubernetes API and remembers every call, in order."""

    def __init__(self, pods, configmap_exists=False):
        self.pods, self.configmap_exists, self.calls = list(pods), configmap_exists, []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and "/pods" in path:
            return 200, {"items": self.pods}
        if method == "POST" and path.endswith("/configmaps"):
            return (409, {}) if self.configmap_exists else (201, {})
        if method == "DELETE" and "/pods/" in path:
            name = path.rsplit("/", 1)[1]
            self.pods = [p for p in self.pods if p["metadata"]["name"] != name]
            return 200, {}
        return 200, {}


class Killer(unittest.TestCase):
    def test_a_job_that_could_not_be_deleted_is_reported(self):
        api = FakeApi([gen_pod("g0")])
        real = api.call
        api.call = lambda m, p, b=None: (403, {}) if "/jobs/" in p else real(m, p, b)
        res = script.Killer(api, "gens").kill()
        self.assertEqual(res["jobs_failed"], ["morfeo-r1-demo"])
        self.assertIn("may start generators again", script.done_page(res).decode())

    def test_marks_then_orphans_the_jobs_then_kills_the_pods_without_grace(self):
        api = FakeApi([gen_pod("g0"), gen_pod("g1")])
        res = script.Killer(api, "gens", clock=lambda: 100.0).kill("grafana")
        self.assertEqual((res["killed"], res["failed"], res["tests"]), (2, 0, [["r1", "demo"]]))
        methods = [(m, p.split("/")[-1] if m == "DELETE" else p.rsplit("/", 1)[-1].split("?")[0]) for m, p, _ in api.calls]
        self.assertEqual(methods[:3], [("GET", "pods"), ("POST", "configmaps"), ("DELETE", "morfeo-r1-demo")])
        self.assertEqual(sorted(methods[3:]), [("DELETE", "g0"), ("DELETE", "g1")])
        bodies = {p.rsplit("/", 1)[1]: b for m, p, b in api.calls if m == "DELETE"}
        self.assertEqual(bodies["morfeo-r1-demo"], {"propagationPolicy": "Orphan"})   # no controller restarts a pod
        self.assertEqual(bodies["g0"], {"gracePeriodSeconds": 0})                     # SIGKILL, nothing waited for
        marker = next(b for m, p, b in api.calls if m == "POST")
        self.assertEqual((marker["metadata"]["name"], marker["data"]["by"], marker["data"]["at"]),
                         ("morfeo-kill", "grafana", "100.000"))

    def test_a_marker_left_by_an_earlier_kill_is_replaced(self):
        api = FakeApi([gen_pod("g0")], configmap_exists=True)
        script.Killer(api, "gens").kill()
        self.assertIn("PUT", [m for m, _, _ in api.calls])

    def test_nothing_running_kills_nothing(self):
        api = FakeApi([gen_pod("g0", phase="Succeeded"), gen_pod("g1", deleting=True)])
        res = script.Killer(api, "gens").kill()
        self.assertEqual(res["killed"], 0)
        self.assertEqual([m for m, _, _ in api.calls], ["GET"])   # no marker: there was no test to kill

    def test_the_metric_marks_each_killed_test(self):
        k = script.Killer(FakeApi([gen_pod("g0", run="r9", scenario='a"b')]), "gens", clock=lambda: 1700000000.5)
        self.assertNotIn("morfeo_kill_requested_seconds{", k.metrics())
        k.kill("grafana")
        self.assertIn('morfeo_kill_requested_seconds{run="r9",scenario="a\\"b",by="grafana"} 1700000000.500',
                      k.metrics())


class Page(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi([gen_pod("g0")])
        handler = type("H", (script.Handler,), {"killer": script.Killer(self.api, "gens"),
                                                "log_message": lambda *a: None})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def get(self, path, data=None):
        with urllib.request.urlopen(self.base + path, data=data, timeout=10) as r:
            return r.status, r.read().decode()

    def deleted(self):
        return [p for m, p, _ in self.api.calls if m == "DELETE" and "/pods/" in p]

    def test_the_grafana_button_kills_with_one_click(self):
        code, body = self.get("/kill?now=1")
        self.assertEqual(code, 200)
        self.assertIn("JMeter killed", body)
        self.assertEqual(len(self.deleted()), 1)

    def test_the_page_alone_asks_first(self):
        code, body = self.get("/kill")
        self.assertIn("KILL JMETER NOW", body)
        self.assertIn("results of this test are lost", body)
        self.assertEqual(self.deleted(), [])
        code, body = self.get("/kill", data=b"")   # its button
        self.assertIn("JMeter killed", body)
        self.assertEqual(len(self.deleted()), 1)

    def request(self, path, headers):
        req = urllib.request.Request(self.base + path, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read().decode()

    def test_only_a_navigation_from_grafana_or_by_hand_kills_with_one_click(self):
        for headers in ({"Sec-Fetch-Site": "cross-site"},            # another website (an <img> or a link)
                        {"Sec-Purpose": "prefetch;prerender"},          # the browser guessing the next page
                        {"Purpose": "prefetch"}):
            body = self.request("/kill?now=1", headers)
            self.assertIn("KILL JMETER NOW", body, headers)            # the page that asks first
            self.assertEqual(self.deleted(), [], headers)
        self.assertIn("JMeter killed", self.request("/kill?now=1", {"Sec-Fetch-Site": "same-site"}))
        self.assertEqual(len(self.deleted()), 1)

    def test_health_and_metrics(self):
        self.assertEqual(self.get("/healthz"), (200, "ok"))
        self.assertIn("morfeo_kill_requested_seconds", self.get("/metrics")[1])


class RunNotices(unittest.TestCase):
    def roster(self, pods, marker):
        k = mock.Mock()
        k.try_json.side_effect = lambda *a: {"items": pods} if a[0] == "pods" else marker
        return generators.Roster(k, "ns", "job", {"g0", "g1"})

    def test_a_killed_pod_is_a_kill_at_once_not_a_crash(self):
        marker = {"data": {"at": "100.5", "by": "grafana"}}
        with self.assertRaises(killswitch.Killed) as cm:
            self.roster([gen_pod("g0")], marker).check()   # g1 already gone: no three misses needed
        self.assertEqual((cm.exception.by, cm.exception.at), ("grafana", 100.5))
        self.assertIn("results of this test are lost", str(cm.exception))
        with self.assertRaises(killswitch.Killed):         # still terminating
            self.roster([gen_pod("g0"), gen_pod("g1", deleting=True)], marker).check()

    def test_without_the_marker_a_failed_pod_is_still_a_crash(self):
        with self.assertRaises(LabError) as cm:
            self.roster([gen_pod("g0"), gen_pod("g1", phase="Failed")], None).check()
        self.assertNotIsInstance(cm.exception, killswitch.Killed)

    def test_healthy_pods_do_not_look_for_the_marker(self):
        r = self.roster([gen_pod("g0"), gen_pod("g1")], {"data": {"by": "grafana"}})
        r.check()
        self.assertEqual([c.args[0] for c in r.kube.try_json.call_args_list], ["pods"])


class KilledWhileStartingOrCollecting(unittest.TestCase):
    def test_generators_killed_while_starting_do_not_wait_for_the_start_timeout(self):
        k = mock.Mock()
        k.try_json.side_effect = lambda *a: {"items": []} if a[0] == "pods" else {"data": {"by": "grafana"}}
        with self.assertRaises(killswitch.Killed):
            generators.wait_generators(k, "ns", "job", 2, 300, mock.Mock())

    def test_an_error_while_the_marker_exists_is_a_kill(self):
        from morfeo_lab.run import as_kill
        k = mock.Mock()
        k.try_json.return_value = {"data": {"by": "terminal", "at": "5"}}
        kill = as_kill(LabError("exec failed: pod not found"), k, "ns")
        self.assertIsInstance(kill, killswitch.Killed)
        self.assertEqual(kill.by, "terminal")
        k.try_json.return_value = None   # no marker: a real error stays an error
        self.assertIsNone(as_kill(LabError("exec failed"), k, "ns"))


class Deployed(unittest.TestCase):
    def test_the_button_lives_apart_and_may_only_touch_the_generators(self):
        cm, rest = killswitch.manifests(LAB, kube.Kube(LAB), "gen:1")
        cm = json.loads(cm)
        self.assertEqual(cm["metadata"]["namespace"], NS["monitoring"])
        self.assertIn("class Killer", cm["data"]["killswitch.py"])
        docs = {d["kind"]: d for d in yaml.safe_load_all(rest) if d}
        self.assertEqual(docs["Role"]["metadata"]["namespace"], NS["generators"])
        self.assertEqual(docs["RoleBinding"]["subjects"][0]["namespace"], NS["monitoring"])
        self.assertEqual(docs["Deployment"]["metadata"]["namespace"], NS["monitoring"])   # never among what it kills
        spec = docs["Deployment"]["spec"]["template"]["spec"]
        self.assertEqual(spec["containers"][0]["image"], "gen:1")
        if spec.get("nodeSelector"):   # the system pool is the tainted control-plane node on kind
            self.assertEqual(spec["tolerations"][0]["key"], "node-role.kubernetes.io/control-plane")
        self.assertEqual(spec["containers"][0]["env"][0]["value"], NS["generators"])
        self.assertEqual(docs["Service"]["spec"]["ports"][0]["nodePort"], killswitch.NODE_PORT)
        verbs = {(tuple(r["apiGroups"]), tuple(r["resources"])): r["verbs"] for r in docs["Role"]["rules"]}
        self.assertEqual(verbs[(("",), ("pods",))], ["get", "list", "delete"])

    def test_kind_publishes_the_button_and_prometheus_scrapes_it(self):
        kind = yaml.safe_load(kube.render("kind/cluster.yaml.j2", cluster=LAB["cluster"]))
        ports = {m["containerPort"]: m for m in kind["nodes"][0]["extraPortMappings"]}
        self.assertEqual(ports[killswitch.NODE_PORT]["hostPort"], LAB["cluster"]["ports"]["kill"])
        self.assertEqual(ports[killswitch.NODE_PORT]["listenAddress"], "127.0.0.1")   # not the LAN
        stack = kube.render("monitoring/stack.yaml.j2", ns=NS, mon=LAB["monitoring"], pools=True, persistent=False,
                            dashboards_hash="x", config_hash="y")
        self.assertIn(f"{NS['app']}, {NS['generators']}, {NS['monitoring']}", stack)
        self.assertTrue(killswitch.mapped("30072/tcp -> 127.0.0.1:7072\n"))
        self.assertFalse(killswitch.mapped("30072/tcp -> 0.0.0.0:7072\n"))   # open to the network: recreate
        self.assertFalse(killswitch.mapped("30300/tcp -> 0.0.0.0:3000\n"))


class Grafana(unittest.TestCase):
    def setUp(self):
        files = dashboard.render_all(LAB)
        self.both = (json.loads(files["load-tests.json"]), json.loads(files["injected-load.json"]))

    def test_both_buttons_on_top_of_both_views_and_impossible_to_confuse(self):
        kill = killswitch.kill_url(LAB, now=True)
        for d in self.both:
            first = next(p for p in d["panels"] if p["type"] != "row")
            self.assertEqual((first["type"], first["gridPos"]["y"], first["gridPos"]["w"]), ("text", 1, 24))
            html = first["options"]["content"]
            stop_at, kill_at = html.index(f"localhost:{LAB['cluster']['ports']['stop']}/stop"), html.index(kill)
            self.assertLess(stop_at, kill_at)   # Stop on the left, KILL on the right
            self.assertIn(dashboard.STOP_COLOR, html[:kill_at])
            self.assertIn(dashboard.KILL_COLOR, html[kill_at:])
            self.assertNotIn(dashboard.KILL_COLOR, html[:kill_at])
            self.assertIn("KILL JMETER", html)
            self.assertIn("results are kept", html)
            self.assertIn("results of this test are lost", html)
            links = {link["title"]: link["url"] for link in d["links"]}
            self.assertEqual(links["KILL JMeter (emergency)"], killswitch.kill_url(LAB))   # the page that asks first
            marks = {a["name"]: a for a in d["annotations"]["list"]}
            self.assertIn("morfeo_kill_requested_seconds", marks["JMeter killed"]["expr"])
            self.assertNotEqual(marks["JMeter killed"]["iconColor"], marks["Test stopped"]["iconColor"])


class Terminal(unittest.TestCase):
    def test_kill_from_a_terminal(self):
        k = mock.Mock()
        k.try_json.return_value = {"items": [gen_pod("g0"), gen_pod("g1", phase="Succeeded")]}
        k.kubectl.return_value = mock.Mock(returncode=0, stderr="")
        with mock.patch.object(killswitch, "Kube", return_value=k):
            self.assertEqual(killswitch.kill_running(LAB), 0)
        marker = json.loads(k.apply.call_args.args[0])
        self.assertEqual((marker["metadata"]["name"], marker["data"]["by"]), ("morfeo-kill", "terminal"))
        calls = [c.args for c in k.kubectl.call_args_list]
        self.assertIn("--cascade=orphan", calls[0])
        self.assertEqual(calls[1][:3], ("delete", "pod", "g0"))   # only the one still running
        self.assertIn("--grace-period=0", calls[1])
        self.assertIn("--force", calls[1])


if __name__ == "__main__":
    unittest.main()
