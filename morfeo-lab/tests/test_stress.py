"""Stress tests regulated live: the control panel in the cluster, what the lab prepares and how Grafana shows it."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import yaml

from morfeo_lab import config, dashboard, kube, stresscontrol
from morfeo_lab.errors import LabError

LAB = config.load_lab()
NS = LAB["namespaces"]

_spec = importlib.util.spec_from_file_location("stresscontrol_script", stresscontrol.SCRIPT)
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)

VIVO = {
    "version": 1, "horas": [9, 10, 11], "sesiones_h_x1": 36.0, "sesiones_s": 0.01, "rps_x1": 0.035,
    "peticiones_sesion": 3.5, "sesion_s": 60.0, "usuarios_x1": 0.6, "clientes": 40, "pool": 40000, "pool_ancho": 5,
    "ricos": 1000, "rico_ancho": 4,
    "dedicadas": [
        {"estado": 0, "nombre": "GET /api/saldo/{id}", "rps_x1": 0.02, "sesiones_s": 0.0067, "pasos": 3, "sesion_s": 40.0,
         "rps_usuario": 0.05},
        {"estado": 1, "nombre": "POST /api/retirada", "rps_x1": 0.015, "sesiones_s": 0.005, "pasos": 3, "sesion_s": 50.0,
         "rps_usuario": 0.04},
    ],
}


def configured(**over) -> "script.Control":
    c = script.Control(None, clock=lambda: 1000.0)
    c.configure({"vivo": VIVO, "run": "r1", "scenario": "stress", "mode": "manual", "global": 1.0, "endpoints": {},
                 "threads": 1000, **over})
    return c


class Control(unittest.TestCase):
    def test_the_lab_starts_and_ends_a_test(self):
        c = configured()
        self.assertEqual(c.state()["global"], 1.0)
        v = c.state()["version"]
        c.idle()
        st = c.state()
        self.assertEqual((st["running"], st["global"], st["endpoints"]), (False, 0.0, {}))
        self.assertGreater(st["version"], v)   # the generators see the change and stop arriving
        with self.assertRaises(ValueError):
            c.set({"global": 2})               # no test: nothing to move
        with self.assertRaises(ValueError):
            script.Control(None).configure({"vivo": {}})   # not a live plan

    def test_the_sliders_and_their_limits(self):
        c = configured()
        st = c.set({"global": 5, "endpoints": {"1": 20.4}})
        self.assertEqual((st["global"], st["endpoints"]["1"]), (5, 20))   # whole users
        for bad in ({"global": -1}, {"global": "nan"}, {"endpoints": {"7": 1}}):
            with self.assertRaises(ValueError):
                c.set(bad)
        self.assertEqual(c.set({"global": 1e12})["global"], script.MAX_USERS)
        self.assertEqual([ch["by"] for ch in c.changes], ["lab", "panel", "panel"])   # kept with the results

    def test_what_the_panel_shows_follows_the_logs(self):
        c = configured()
        c.set({"global": 6, "endpoints": {"1": 100}})
        st = c.status()
        rows = {r["name"]: r for r in st["endpoints"]}
        # x1 is 0.6 users at once (0.01 sessions/s x 60 s): 6 users in sessions are x10 of the normal traffic, with the
        # share of the logs, and the 100 dedicated users add 0.04 req/s each to their endpoint
        self.assertAlmostEqual(st["times_normal"], 10)
        self.assertAlmostEqual(rows["GET /api/saldo/{id}"]["requested_rps"], 0.02 * 10)
        self.assertAlmostEqual(rows["POST /api/retirada"]["requested_rps"], 0.015 * 10 + 100 * 0.04)
        self.assertEqual((st["requested_users"], st["max_users"]), (106, 1000))
        self.assertFalse(st["generator_limit"])
        c.set({"global": 950})
        self.assertTrue(c.status()["generator_limit"])     # 1050 users asked for, 1000 threads (one user each)

    def test_the_top_of_the_slider_is_the_users_the_generators_can_have(self):
        st = configured(threads=2400).status()
        self.assertEqual(st["max_users"], 2400)
        self.assertEqual(st["x1"]["users"], 0.6)

    def test_a_dedicated_user_without_a_pace_in_the_logs(self):
        vivo = {**VIVO, "dedicadas": [{**VIVO["dedicadas"][0], "rps_usuario": None}, VIVO["dedicadas"][1]]}
        c = configured(vivo=vivo)
        c.set({"global": 0, "endpoints": {"0": 5}})
        row = c.status()["endpoints"][0]
        self.assertIsNone(row["requested_rps"])            # as fast as the server answers: the panel says so

    def test_a_restart_during_a_test_goes_on_where_it_was(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = str(Path(tmp) / "control.json")
            c = script.Control(None, state_file=f)
            c.configure({"vivo": VIVO, "run": "r1", "scenario": "s", "global": 1.0})
            for i in range(60):
                c.set({"global": i + 2})
            again = script.Control(None, state_file=f)   # a new container with the same emptyDir
            self.assertEqual((again.state()["running"], again.state()["global"]), (True, 61))
            self.assertEqual(len(again.all_changes()), 61)   # every move, not only the last 50 of the page
            self.assertEqual(again.all_changes()[0]["by"], "lab")

    def test_grafana_gets_the_multipliers(self):
        c = configured()
        c.set({"endpoints": {"1": 3}})
        m = c.metrics()
        self.assertIn('morfeo_stress_multiplier{run="r1",scenario="stress",endpoint="(sessions)"} 1', m)
        self.assertIn('endpoint="POST /api/retirada"} 3', m)
        c.idle()
        self.assertNotIn("morfeo_stress_multiplier{", c.metrics())


class Panel(unittest.TestCase):
    def setUp(self):
        handler = type("H", (script.Handler,), {"control": configured(), "log_message": lambda *a: None})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def call(self, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json",
                                                                          **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_the_generators_read_the_state_and_the_page_loads(self):
        code, body = self.call("/state")
        self.assertEqual((code, json.loads(body)["global"]), (200, 1.0))
        code, body = self.call("/")
        self.assertIn("Stress control", body)
        self.assertIn("/api/set", body)

    def test_another_name_for_this_machine_cannot_move_them(self):   # DNS rebinding
        self.assertEqual(self.call("/api/set", {"global": 9}, {"Host": "evil.example:7073"})[0], 403)

    def test_only_the_panel_itself_moves_the_sliders(self):
        self.assertEqual(self.call("/api/set", {"global": 9}, {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.call("/api/set", {"global": 9}, {"Sec-Fetch-Site": "same-site"})[0], 403)
        code, body = self.call("/api/set", {"global": 9}, {"Sec-Fetch-Site": "same-origin"})
        self.assertEqual((code, json.loads(body)["global"]), (200, 9.0))
        self.assertEqual(self.call("/api/set", {"global": -3})[0], 400)


class Lab(unittest.TestCase):
    def test_the_accounts_come_from_the_template_of_the_application(self):
        t = config.load_target("bank-api", check_files=False)
        sql = stresscontrol.seed_sql(t.postgres, VIVO, t.name)
        self.assertIn("generate_series(1, 40000)", sql)
        self.assertIn("lpad(g::text, 5, '0')", sql)              # the width the plan uses for the ids
        self.assertIn("'mjrich_p'", sql)
        self.assertIn("generate_series(1, 1000)", sql)
        with self.assertRaises(LabError):
            stresscontrol.seed_sql({}, VIVO, "other")            # an application without a template says so
        with self.assertRaises(LabError):
            stresscontrol.seed_sql({"stress_seed_sql": "INSERT {nope}"}, VIVO, "other")

    def test_endpoint_by_name_or_a_unique_part_of_it(self):
        self.assertEqual(stresscontrol.endpoint_index(VIVO, "POST /api/retirada"), 1)
        self.assertEqual(stresscontrol.endpoint_index(VIVO, "retirada"), 1)
        self.assertEqual(stresscontrol.endpoint_index(VIVO, "get  /api/SALDO/{id}"), 0)
        with self.assertRaises(LabError):
            stresscontrol.endpoint_index(VIVO, "/api/")           # ambiguous
        with self.assertRaises(LabError):
            stresscontrol.endpoint_index(VIVO, "transfer")

    def test_the_live_section_is_read_from_the_plan(self):
        model = json.dumps({"estados": [], "vivo": VIVO})
        jmx = ("<jmeterTestPlan><hashTree><TestPlan><elementProp name='TestPlan.user_defined_variables'>"
               "<collectionProp name='Arguments.arguments'><elementProp name='morfeo_modelo' elementType='Argument'>"
               f"<stringProp name='Argument.value'>{model}</stringProp></elementProp></collectionProp></elementProp>"
               "</TestPlan><hashTree><ThreadGroup><intProp name='ThreadGroup.num_threads'>700</intProp></ThreadGroup>"
               "</hashTree></hashTree></jmeterTestPlan>")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "live.jmx"
            p.write_text(jmx, encoding="utf-8")
            vivo = stresscontrol.live_section(p)
            self.assertEqual((vivo["pool"], vivo["_threads"]), (40000, 700))
            p.write_text(jmx.replace(model, json.dumps({"estados": []})), encoding="utf-8")
            with self.assertRaises(LabError) as cm:
                stresscontrol.live_section(p)
            self.assertIn("--mode live", str(cm.exception))

    def test_the_panel_lives_apart_and_only_this_machine_reaches_it(self):
        cm, rest = stresscontrol.manifests(LAB, kube.Kube(LAB), "gen:1")
        self.assertIn("class Control", json.loads(cm)["data"]["stresscontrol.py"])
        docs = {d["kind"]: d for d in yaml.safe_load_all(rest) if d}
        self.assertEqual(docs["Deployment"]["metadata"]["namespace"], NS["monitoring"])
        spec = docs["Deployment"]["spec"]["template"]["spec"]
        self.assertFalse(spec["automountServiceAccountToken"])      # it needs no Kubernetes permissions
        env = {e["name"]: e["value"] for e in spec["containers"][0]["env"]}
        self.assertIn(f"prometheus.{NS['monitoring']}", env["PROMETHEUS_URL"])
        self.assertEqual(docs["Service"]["spec"]["ports"][0]["nodePort"], stresscontrol.NODE_PORT)
        kind = yaml.safe_load(kube.render("kind/cluster.yaml.j2", cluster=LAB["cluster"]))
        ports = {m["containerPort"]: m for m in kind["nodes"][0]["extraPortMappings"]}
        self.assertEqual((ports[stresscontrol.NODE_PORT]["hostPort"], ports[stresscontrol.NODE_PORT]["listenAddress"]),
                         (LAB["cluster"]["ports"]["control"], "127.0.0.1"))
        self.assertTrue(stresscontrol.mapped("30073/tcp -> 127.0.0.1:7073\n"))
        self.assertFalse(stresscontrol.mapped("30073/tcp -> 0.0.0.0:7073\n"))
        self.assertTrue(stresscontrol.control_url(LAB).startswith("http://stress-control."))

    def test_stress_starts_at_the_normal_traffic_or_at_one_endpoint(self):
        from morfeo_lab import run as run_mod
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "live.jmx"
            plan.write_text("<x/>", encoding="utf-8")
            with mock.patch.object(run_mod.stresscontrol, "live_section", return_value=VIVO), \
                    mock.patch.object(run_mod, "run", return_value=0) as run:
                kw = {"target": None, "generators": None, "tag": None, "keep_job": False, "open_page": False,
                      "jmeter_report": False, "properties": {}, "autostop": False}
                run_mod.stress(LAB, str(plan), endpoint=None, **kw)
                st = run.call_args.kwargs["stress"]
                # the users of the normal traffic (0.6), at least 1
                self.assertEqual((st["mode"], st["global"], st["endpoints"], st["max_users"]), ("manual", 1, {}, None))
                self.assertEqual(run.call_args.kwargs["properties"]["control_url"], stresscontrol.control_url(LAB))
                run_mod.stress(LAB, str(plan), endpoint="retirada", **kw)
                st = run.call_args.kwargs["stress"]
                self.assertEqual((st["mode"], st["global"], st["endpoints"]), ("endpoint", 0.0, {1: 1}))
                run_mod.stress(LAB, str(plan), endpoint=None, max_users=300, **kw)
                self.assertEqual(run.call_args.kwargs["stress"]["max_users"], 300)
                with self.assertRaises(LabError):
                    run_mod.stress(LAB, str(plan), endpoint=None, max_users=0, **kw)

    def test_the_threads_of_a_generator_come_from_its_memory(self):
        lab = {**LAB, "generators": {**LAB["generators"], "memory": "2Gi"}}
        per = stresscontrol.live_threads(lab, 1)
        self.assertEqual(per, int((2 * 2**30 * stresscontrol.MEMORY_SHARE - stresscontrol.JVM_MEMORY)
                                  // stresscontrol.USER_MEMORY))
        more = stresscontrol.live_threads({**LAB, "generators": {**LAB["generators"], "memory": "5Gi"}}, 1)
        self.assertGreater(more, per * 2)                      # more memory, more users
        self.assertEqual(stresscontrol.live_threads(lab, 4, max_users=1000), 250)   # --max-users, shared out
        self.assertEqual(stresscontrol.live_threads(lab, 3, max_users=10), 4)       # rounded up: at least 10 in all


class Keeper(unittest.TestCase):
    def test_a_panel_that_comes_back_empty_is_configured_again(self):
        cfg = dict(vivo=VIVO, run_id="r1", scenario="s", mode="manual", global_mult=1.0, endpoints={}, threads=1000)
        # the real shape of /api/status: the panel's rows, not the dict of /state
        live = script.Control(None)
        live.configure({"vivo": VIVO, "run": "r1", "scenario": "s", "global": 300.0, "endpoints": {"1": 50.0}})
        live = json.loads(json.dumps(live.status()))
        history = [{"by": "lab"}, {"by": "panel"}]
        answers = {"/api/status": live, "/api/changes": history}
        with mock.patch.object(stresscontrol, "status", side_effect=lambda lab, kube, path="/api/status": answers[path]), \
                mock.patch.object(stresscontrol, "configure") as configure:
            k = stresscontrol.Keeper(LAB, mock.Mock(), **cfg)
            k.check()
            configure.assert_not_called()
            answers["/api/status"] = {"configured": False, "running": False}   # a new pod
            k.check()
        kw = configure.call_args.kwargs
        self.assertEqual((kw["global_mult"], kw["endpoints"], kw["changes"], kw["run_id"]), (300.0, {1: 50.0}, history, "r1"))
        self.assertEqual(k.restored, 1)

    def test_a_person_taking_over_the_staircase_is_told_once(self):
        cfg = dict(vivo=VIVO, run_id="r1", scenario="s", mode="manual", global_mult=1.0, endpoints={}, threads=1000)
        st = {"configured": True, "running": True, "run": "r1", "global": 300.0, "endpoints": [],
              "auto": {"outcome": "manual", "level": 4000, "detail": {"level": 4000}}}
        with mock.patch.object(stresscontrol, "status", return_value=st),                 mock.patch.object(stresscontrol, "warn") as warned:
            k = stresscontrol.Keeper(LAB, mock.Mock(), **cfg)
            k.check()
            k.check()
        warned.assert_called_once()
        self.assertIn("4,000 users", warned.call_args[0][0])


class Guards(unittest.TestCase):
    def test_run_refuses_a_stress_plan(self):
        from morfeo_lab import run as run_mod
        with mock.patch.object(run_mod, "prepare", return_value=(mock.Mock(), mock.Mock())), \
                mock.patch.object(run_mod, "expand_scenarios", return_value=[Path("estres.jmx")]), \
                mock.patch.object(run_mod.stresscontrol, "is_live", return_value=True):
            with self.assertRaises(LabError) as cm:
                run_mod.run(LAB, ["estres.jmx"], target=None, generators=None, tag=None, reset=True, fresh=False,
                            keep_job=False, open_page=False, baseline=None, jmeter_report=False, properties={})
        self.assertIn("morfeo-lab stress", str(cm.exception).replace("python -m morfeo_lab", "morfeo-lab"))

    def test_stress_does_not_let_the_account_prefixes_drift(self):
        from morfeo_lab import run as run_mod
        with mock.patch.object(run_mod.stresscontrol, "live_section", return_value=VIVO), \
                mock.patch.object(run_mod, "expand_scenarios", return_value=[Path("estres.jmx")]):
            with self.assertRaises(LabError):
                run_mod.stress(LAB, "estres.jmx", target=None, generators=None, tag=None, endpoint=None, keep_job=False,
                               open_page=False, jmeter_report=False, properties={"pool_prefix": "x"}, autostop=False)


class Grafana(unittest.TestCase):
    def test_three_buttons_and_the_multipliers(self):
        files = dashboard.render_all(LAB)
        for d in (json.loads(files["load-tests.json"]), json.loads(files["injected-load.json"])):
            html = next(p for p in d["panels"] if p["type"] == "text")["options"]["content"]
            stress_at = html.index(f"localhost:{LAB['cluster']['ports']['control']}/")
            self.assertLess(stress_at, html.index("Stop the test"))
            self.assertIn(dashboard.STRESS_COLOR, html[:html.index("Stop the test")])
            self.assertIn("Stress control", {link["title"] for link in d["links"]})
        jm = json.loads(files["injected-load.json"])
        exprs = [t["expr"] for p in jm["panels"] for t in p.get("targets", [])]
        self.assertTrue(any("morfeo_stress_multiplier" in e for e in exprs))
        # the users asked for: those of the panel in a stress test, else those of the plan
        stats = [p for f in files.values() for p in json.loads(f)["panels"] if p.get("title") == "Requested users now"]
        self.assertTrue(stats)
        for stat in stats:
            self.assertIn("morfeo_stress_multiplier", stat["targets"][0]["expr"])
            self.assertIn("or sum(morfeo_planned_users", stat["targets"][0]["expr"])

    def test_the_load_of_a_stress_test_is_the_panel(self):
        from morfeo_lab.scenario import load_text
        self.assertEqual(load_text({"live": True, "thread_groups": []}), "users at once set on the stress control panel")


if __name__ == "__main__":
    unittest.main()
