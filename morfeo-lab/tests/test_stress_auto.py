"""The automatic staircase of stress tests: the autopilot of the panel, the lab that stops at its end, the report."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from morfeo_lab import breaking, config, dashboard, stresscontrol
from morfeo_lab.errors import LabError

from test_stress import VIVO, script

LAB = config.load_lab()


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def auto_panel(start_traffic=True, **auto):
    clock = Clock()
    c = script.Control(None, clock=clock)
    c.configure({"vivo": VIVO, "run": "r1", "scenario": "s", "mode": "auto", "global": 1.0, "endpoints": {},
                 "threads": 1000, "auto": {"start": 1.0, "step": 0.5, "hold_s": 60, "max_error_pct": 5.0, "max_p95_ms": 300, **auto}})
    if start_traffic:
        c.tick(healthy(c))   # the first requests arrive: the first step starts now
    return c, clock


def healthy(c):   # what arrives is what was asked for, fast and without errors
    return lambda run, scenario: {"rps": c._requested_rps(), "fail_pct": 0.0, "p95_ms": 20.0, "c4xx_pct": 0.0}


class Autopilot(unittest.TestCase):
    def test_steps_every_hold_seconds_and_records_them(self):
        c, clock = auto_panel()
        clock.t += 30
        self.assertIsNone(c.tick(healthy(c)))
        self.assertEqual(c.state()["global"], 1.0)        # still holding the first step
        clock.t += 31
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 1.5)        # +0.5 of x1
        clock.t += 61
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 2.0)
        self.assertEqual([s["level"] for s in c.auto["steps"]], [1.0, 1.5])
        self.assertAlmostEqual(c.auto["steps"][1]["requested_rps"], VIVO["rps_x1"] * 1.5)

    def test_breaks_after_ten_seconds_of_server_errors_or_slow_answers(self):
        c, clock = auto_panel()
        clock.t += 61
        c.tick(healthy(c))                                 # x1 healthy, now at x1.5
        failing = lambda run, scenario: {"rps": 1.0, "fail_pct": 12.0, "p95_ms": 50.0}
        self.assertIsNone(c.tick(failing))
        clock.t += 6
        self.assertIsNone(c.tick(failing))                  # only 6 s
        clock.t += 5
        self.assertEqual(c.tick(failing), "break")
        d = c.auto["detail"]
        self.assertEqual((d["level"], d["last_healthy_level"], d["fail_pct"]), (1.5, 1.0, 12.0))
        slow, clock2 = auto_panel()
        slow_m = lambda run, scenario: {"rps": 1.0, "fail_pct": 0.0, "p95_ms": 900.0}
        slow.tick(slow_m)
        clock2.t += 10
        self.assertEqual(slow.tick(slow_m), "break")      # p95 above the objective

    def test_a_short_spike_does_not_break(self):
        c, clock = auto_panel()
        c.tick(lambda run, scenario: {"rps": 1.0, "fail_pct": 50.0, "p95_ms": 10.0})
        clock.t += 4
        c.tick(healthy(c))                                  # back to normal: the count starts again
        clock.t += 8
        self.assertIsNone(c.tick(lambda run, scenario: {"rps": 1.0, "fail_pct": 50.0, "p95_ms": 10.0}))

    def test_the_generators_as_the_limit_are_not_a_break(self):
        # 1000 threads, 90 % usable; at xL a session lasts 60 s of thinking + 3.5 answers of 20 ms, so the sessions
        # need 0.01 x L x 60.07 users at once: x1450 (871) fits, x1500 (901) does not
        c, clock = auto_panel(start=1400, step=50)
        clock.t += 61
        self.assertIsNone(c.tick(healthy(c)))
        clock.t += 61
        self.assertEqual(c.tick(healthy(c)), "generator_limit")
        d = c.auto["detail"]
        self.assertEqual((c.auto["level"], d["next_level"], d["threads"]), (1450.0, 1500.0, 1000))
        self.assertAlmostEqual(d["users_needed"], 0.01 * 1500 * 60.07)
        self.assertEqual(c.state()["global"], 1450.0)    # it never asks for more than the generators can send
        slow = auto_panel()[0]
        clock2 = slow.clock
        clock2.t += 61
        late = lambda run, scenario: {"rps": 0.0001, "fail_pct": 0.0, "p95_ms": 10.0}   # requests still ramping up
        self.assertIsNone(slow.tick(late))                 # not a limit: the next step fits in the threads

    def test_one_endpoint_alone(self):
        c, clock = auto_panel(target=1, start=10, step=10)
        self.assertEqual((c.state()["global"], c.state()["endpoints"]), (1.0, {"1": 10.0}))
        clock.t += 61
        c.tick(healthy(c))
        self.assertEqual(c.state()["endpoints"]["1"], 20.0)

    def test_pause_back_and_new_step_and_hold(self):
        c, clock = auto_panel()
        clock.t += 61
        c.tick(healthy(c))                                  # x1.5
        c.auto_action({"action": "pause"})
        clock.t += 300
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 1.5)        # paused: no new step
        c.auto_action({"action": "back"})
        self.assertEqual(c.state()["global"], 1.0)
        c.auto_action({"action": "resume"})
        c.auto_action({"action": "set", "step": 2, "hold_s": 30})
        clock.t += 31
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 3.0)
        for bad in ({"action": "set", "hold_s": 1}, {"action": "set", "step": 0}, {"action": "jump"}):
            with self.assertRaises(ValueError):
                c.auto_action(bad)

    def test_a_slider_hands_the_load_over_to_the_person(self):
        c, clock = auto_panel()
        c.set({"global": 40})
        self.assertEqual((c.auto["active"], c.auto["outcome"]), (False, "manual"))
        clock.t += 120
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 40.0)        # the staircase does not touch it any more
        with self.assertRaises(ValueError):
            c.auto_action({"action": "pause"})

    def test_grafana_marks_the_steps_and_the_end(self):
        c, clock = auto_panel()
        clock.t += 61
        c.tick(healthy(c))
        m = c.metrics()
        self.assertIn('morfeo_stress_step_seconds{run="r1",scenario="s",level="x1"} 1000.000', m)
        self.assertIn('level="x1.5"} 1061.000', m)
        c.set({"global": 2})
        self.assertIn('morfeo_stress_end_seconds{run="r1",scenario="s",outcome="manual",level="x1.5"}', c.metrics())
        names = {a["name"] for a in json.loads(dashboard.render_all(LAB)["injected-load.json"])["annotations"]["list"]}
        self.assertTrue({"Stress step", "Stress end"} <= names)

    def test_a_restored_panel_keeps_its_staircase(self):
        c, clock = auto_panel()
        clock.t += 61
        c.tick(healthy(c))
        state = json.loads(json.dumps(c.status()["auto"]))
        again = script.Control(None, clock=clock)
        again.configure({"vivo": VIVO, "run": "r1", "scenario": "s", "global": 1.5, "auto_state": state})
        self.assertEqual((again.auto["level"], len(again.auto["steps"])), (1.5, 1))
        # restored while the server fails: the count of the failure starts again and it still breaks
        failing = lambda run, scenario: {"rps": 1.0, "fail_pct": 30.0, "p95_ms": 50.0}
        self.assertIsNone(again.tick(failing))
        clock.t += 10
        self.assertEqual(again.tick(failing), "break")

    def test_no_traffic_yet_no_step(self):
        c, clock = auto_panel(start_traffic=False)
        for m in ({}, {"rps": 0.0, "fail_pct": None, "p95_ms": None, "users": 0}):
            clock.t += 120
            self.assertIsNone(c.tick(lambda run, scenario, m=m: m))
        self.assertEqual((c.auto["level"], c.auto["steps"], c.auto["step_started"]), (1.0, [], None))
        self.assertIsNone(c.status()["auto"]["next_in_s"])
        clock.t += 5
        c.tick(healthy(c))                                  # the first requests: the hold starts here
        self.assertEqual(c.auto["step_started"], clock.t)
        clock.t += 59
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 1.0)
        clock.t += 2
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 1.5)

    def test_without_figures_the_hold_waits(self):
        c, clock = auto_panel()
        clock.t += 30
        c.tick(healthy(c))
        clock.t += 100
        self.assertIsNone(c.tick(lambda run, scenario: {}))   # Prometheus does not answer: these 100 s do not count
        clock.t += 20
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 1.0)
        clock.t += 11
        c.tick(healthy(c))
        self.assertEqual(c.state()["global"], 1.5)

    def test_a_server_that_does_not_answer_breaks(self):
        c, clock = auto_panel()
        hung = lambda run, scenario: {"rps": 0.0, "fail_pct": None, "p95_ms": None, "users": 300}
        self.assertIsNone(c.tick(hung))
        clock.t += 10
        self.assertEqual(c.tick(hung), "break")
        gone, clock2 = auto_panel()       # no users either: the generators stopped, not the server
        stopped = lambda run, scenario: {"rps": 0.0, "fail_pct": None, "p95_ms": None, "users": 0}
        gone.tick(stopped)
        clock2.t += 30
        self.assertIsNone(gone.tick(stopped))

    def test_the_last_healthy_step_meets_the_p95_too(self):
        c, clock = auto_panel()
        clock.t += 61
        c.tick(healthy(c))                                  # x1 healthy
        slowish = lambda run, scenario: {"rps": 1.0, "fail_pct": 0.0, "p95_ms": 450.0}
        clock.t += 52
        c.tick(healthy(c))
        clock.t += 8
        c.tick(slowish)                                     # x1.5 ends slow, 0 s into the breach
        clock.t += 10
        self.assertEqual(c.tick(slowish), "break")
        self.assertEqual(c.auto["detail"]["last_healthy_level"], 1.0)

    def test_the_end_of_the_test_wins_over_a_look_under_way(self):
        c, clock = auto_panel()
        clock.t += 61

        def measure_while_the_lab_ends(run, scenario):
            c.idle()
            return {"rps": 1.0, "fail_pct": 0.0, "p95_ms": 20.0}
        c.tick(measure_while_the_lab_ends)
        self.assertEqual((c.state()["global"], c.auto["level"], c.auto["active"]), (0.0, 1.0, False))

    def test_wrong_staircases_are_refused(self):
        with self.assertRaises(ValueError):
            auto_panel(start=2000)             # 1200 users at once for 1000 threads
        for bad in ({"max_error_pct": -1}, {"max_error_pct": 100}, {"max_p95_ms": 0}):
            with self.assertRaises(ValueError):
                auto_panel(**bad)

    def test_a_test_that_winds_down_is_not_a_break(self):
        c, clock = auto_panel()
        stopping = lambda run, scenario: {"rps": 0.0, "fail_pct": None, "p95_ms": None, "users": 300, "stopping": True}
        for _ in range(10):
            clock.t += 10
            self.assertIsNone(c.tick(stopping))             # stopped by hand with slow requests still in flight
        self.assertEqual((c.auto["outcome"], c.auto["level"], c.auto["steps"]), (None, 1.0, []))

    def test_a_hung_server_does_not_get_more_steps(self):
        c, clock = auto_panel()
        silent = lambda run, scenario: {"rps": 0.0, "fail_pct": None, "p95_ms": None, "users": 0}
        for _ in range(10):
            clock.t += 10
            c.tick(silent)                                   # no answers and no users counted: the hold does not run
        self.assertEqual((c.state()["global"], c.auto["steps"]), (1.0, []))

    def test_no_new_step_while_failing(self):
        c, clock = auto_panel()
        clock.t += 55
        c.tick(healthy(c))
        clock.t += 6
        self.assertIsNone(c.tick(lambda run, scenario: {"rps": 1.0, "fail_pct": 50.0, "p95_ms": 10.0}))
        self.assertEqual(c.state()["global"], 1.0)        # the hold is over, but it may be breaking: wait

    def test_a_slower_server_is_its_breaking_point_not_the_generators(self):
        # 90 % of 1000 threads: x1400 needs 0.01 x 1400 x (60 + 3.5 x 0.002) = 840 users at ease, but 987 with 3 s
        # per answer
        c, clock = auto_panel(start=1300, step=50, max_p95_ms=None)
        clock.t += 61
        c.tick(lambda run, scenario: {"rps": 50.0, "fail_pct": 0.0, "p95_ms": 4.0, "mean_ms": 2.0})
        slow = lambda run, scenario: {"rps": 50.0, "fail_pct": 0.0, "p95_ms": 6000.0, "mean_ms": 3000.0}
        clock.t += 61
        self.assertEqual(c.tick(slow), "break")
        d = c.auto["detail"]
        self.assertEqual((d["cause"], c.auto["level"], d["next_level"]), ("slow", 1350.0, 1400.0))
        self.assertIn("slowing down: 3000 ms per answer against 2 ms", stresscontrol.outcome_reason(c.auto))
        # the same with the answer time of the start: the generators are the limit
        g, clock2 = auto_panel(start=1300, step=50, max_p95_ms=None)
        fast = lambda run, scenario: {"rps": 50.0, "fail_pct": 0.0, "p95_ms": 4.0, "mean_ms": 2.0}
        for _ in range(4):
            clock2.t += 61
            g.tick(fast)
        self.assertEqual((g.auto["outcome"], g.auto["level"]), ("generator_limit", 1450.0))   # x1500: 900.1

    def test_a_restarted_panel_does_not_jump_a_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock = Clock()
            state = str(Path(tmp) / "control.json")
            c = script.Control(None, clock=clock, state_file=state)
            c.configure({"vivo": VIVO, "run": "r1", "scenario": "s", "mode": "auto", "global": 1.0, "endpoints": {},
                         "threads": 1000, "auto": {"start": 1.0, "step": 0.5, "hold_s": 60}})
            c.tick(healthy(c))
            clock.t += 10
            c.tick(healthy(c))
            clock.t += 600                                     # the pod was away for 10 minutes
            again = script.Control(None, clock=clock, state_file=state)
            again.tick(healthy(again))
            # the hold goes on from what was saved; the 10 minutes away do not count
            self.assertEqual((again.state()["global"], again.auto["held_s"]), (1.0, 0.0))

    def test_a_refused_staircase_changes_nothing(self):
        c, _ = auto_panel()
        before = c.state()
        with self.assertRaises(ValueError):
            c.configure({"vivo": VIVO, "run": "r2", "scenario": "s", "global": 9, "threads": 1000,
                         "auto": {"start": 5000, "step": 1, "hold_s": 60}})
        self.assertEqual((c.state(), c.config["run"]), (before, "r1"))

    def test_the_panel_warns_with_the_answer_time_too(self):
        c, clock = auto_panel(start=1400, step=50, max_p95_ms=None)   # 840 users at once with fast answers
        self.assertFalse(c.status()["generator_limit"])
        c.tick(lambda run, scenario: {"rps": 50.0, "fail_pct": 0.0, "p95_ms": 6000.0, "mean_ms": 3000.0})
        st = c.status()
        self.assertAlmostEqual(st["requested_users"], 0.01 * 1400 * (60 + 3.5 * 3.0))   # 987 > 900
        self.assertTrue(st["generator_limit"])

    def test_big_levels_in_grafana(self):
        self.assertEqual((script._level(1_000_000), script._level(2.5)), ("x1000000", "x2.5"))   # not x1e+06


class LabSide(unittest.TestCase):
    def test_the_keeper_stops_the_test_once_at_the_end_of_the_staircase(self):
        c, clock = auto_panel()
        clock.t += 61
        c.auto["level"] = 1700   # the next step would need more users than the 1000 threads
        c.tick(healthy(c))
        st = json.loads(json.dumps(c.status()))
        stops = []
        cfg = dict(vivo=VIVO, run_id="r1", scenario="s", mode="auto", global_mult=1.0, endpoints={}, threads=1000)
        accepted = iter([False, True])   # the scenario is not running yet the first time

        def stop(auto):
            stops.append(auto)
            return next(accepted)
        with mock.patch.object(stresscontrol, "status", side_effect=lambda lab, kube, path="/api/status":
                               st if path == "/api/status" else []):
            k = stresscontrol.Keeper(LAB, mock.Mock(), on_outcome=stop, **cfg)
            for _ in range(3):
                k.check()
        self.assertEqual(len(stops), 2)                     # tried again until accepted, then never more
        self.assertIn("generators are the limit", stresscontrol.outcome_reason(stops[0]))

    def test_the_keeper_spaces_its_tries(self):
        c, clock = auto_panel()
        clock.t += 61
        c.auto["level"] = 1700
        c.tick(healthy(c))
        st = json.loads(json.dumps(c.status()))
        calls = []
        cfg = dict(vivo=VIVO, run_id="r1", scenario="s", mode="auto", global_mult=1.0, endpoints={}, threads=1000)
        with mock.patch.object(stresscontrol, "status", side_effect=lambda lab, kube, path="/api/status":
                               st if path == "/api/status" else []):
            k = stresscontrol.Keeper(LAB, mock.Mock(), on_outcome=lambda auto: calls.append(k.looks) or False, **cfg)
            for _ in range(20):
                k.check()
        self.assertEqual(calls, [1, 2, 4, 8, 16])           # every 3 s, 6 s, 12 s, then every 24 s
        self.assertIsNone(k.outcome)

    def test_a_stop_before_the_scenario_runs_is_not_accepted(self):
        from morfeo_lab.run.stop import StopServer
        page = StopServer(0)
        self.assertFalse(page.request("stress", "x"))
        page.running("s")
        self.assertTrue(page.request("stress", "x"))
        self.assertEqual(page.take().by, "stress")

    def test_a_broken_report_does_not_take_the_run_down(self):
        from morfeo_lab import run as run_mod
        st = {"configured": True, "run": "r1", "scenario": "s", "auto": None}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(run_mod.stresscontrol, "status", return_value=st), \
                mock.patch.object(run_mod.stresscontrol, "idle"), \
                mock.patch.object(run_mod.breaking, "analyse", side_effect=ValueError("broken")):
            run_mod._end_stress(LAB, mock.Mock(), Path(tmp))
            self.assertTrue((Path(tmp) / "stress.json").exists())

    def test_the_reason_of_a_break(self):
        reason = stresscontrol.outcome_reason({"outcome": "break", "level": 7.5, "detail": {
            "fail_pct": 9.5, "p95_ms": 812.0, "last_healthy_level": 7.0}})
        self.assertEqual(reason, "Breaking point at x7.5 of the normal traffic: 9.50 % server errors, p95 812 ms; "
                                 "last healthy step x7")

    def test_stress_auto_starts_where_the_staircase_starts(self):
        from morfeo_lab import run as run_mod
        with mock.patch.object(run_mod.stresscontrol, "live_section", return_value=VIVO), \
                mock.patch.object(run_mod, "expand_scenarios", return_value=[Path("estres.jmx")]), \
                mock.patch.object(run_mod, "run", return_value=0) as run:
            kw = {"target": None, "generators": None, "tag": None, "keep_job": False, "open_page": False,
                  "jmeter_report": False, "properties": {}, "autostop": False}
            run_mod.stress(LAB, "estres.jmx", endpoint="retirada", auto={"start": 20, "step": 10, "hold_s": 30}, **kw)
            st = run.call_args.kwargs["stress"]
            self.assertEqual((st["mode"], st["global"], st["endpoints"], st["auto"]["target"]),
                             ("auto-endpoint", 0.0, {1: 20.0}, 1))
            run_mod.stress(LAB, "estres.jmx", endpoint=None, auto={"start": 2, "step": 1, "hold_s": 30}, **kw)
            st = run.call_args.kwargs["stress"]
            self.assertEqual((st["mode"], st["global"], st["auto"]["target"]), ("auto", 2.0, "global"))

    def test_staircase_options_need_auto(self):
        from morfeo_lab import cli
        args = cli.build_parser().parse_args(["stress", "p.jmx", "--step", "2"])
        with self.assertRaises(LabError):
            cli._auto_args(args)
        args = cli.build_parser().parse_args(["stress", "p.jmx", "--auto", "--hold", "2"])
        with self.assertRaises(LabError):
            cli._auto_args(args)
        for bad in (["--max-error-pct", "100"], ["--max-error-pct", "-1"], ["--max-p95-ms", "0"]):
            with self.assertRaises(LabError):
                cli._auto_args(cli.build_parser().parse_args(["stress", "p.jmx", "--auto", *bad]))
        args = cli.build_parser().parse_args(["stress", "p.jmx", "--auto"])
        self.assertEqual(cli._auto_args(args), {"start": 1.0, "step": 0.5, "hold_s": 60, "max_error_pct": 5.0})


class Report(unittest.TestCase):
    def test_what_saturated_first_and_at_which_step(self):
        steps = [{"level": 1.0, "start": 1000, "end": 1060, "requested_rps": 5, "rps": 5, "p95_ms": 20, "fail_pct": 0},
                 {"level": 1.5, "start": 1060, "end": 1120, "requested_rps": 7.5, "rps": 7.4, "p95_ms": 40,
                  "fail_pct": 0}]
        stress = {"run": "r1", "scenario": "s", "mode": "auto", "x1": {"rps": 0.05}, "changes": [{"t": 1000}],
                  "auto": {"outcome": "break", "level": 2.0, "step_started": 1120, "steps": steps, "start": 1, "step": 0.5,
                           "hold_s": 60, "max_error_pct": 5, "max_p95_ms": 300,
                           "detail": {"level": 2.0, "requested_rps": 10, "fail_pct": 8, "last_healthy_level": 1.5}}}
        ts = [1000 + 5 * i for i in range(30)]
        metrics = {
            # Tomcat full from t=1070 (during x1.5); the database pool queues from t=1125 (x2); CPU never full
            "web_threads_busy": [[t, 200 if t >= 1070 else 50] for t in ts], "web_threads_max": [[t, 200] for t in ts],
            "db_pool_waiting": [[t, 3 if t >= 1125 else 0] for t in ts],
            "app_cpu_cores": [[t, 0.5] for t in ts], "app_cpu_limit_cores": [[t, 1.0] for t in ts],
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "stress.json").write_text(json.dumps(stress), encoding="utf-8")
            (folder / "app-metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
            report = breaking.analyse(folder)
            self.assertEqual([r["key"] for r in report["resources"]], ["web_threads", "db_pool_wait", "app_cpu"])
            first = report["first_saturated"]
            self.assertEqual((first["key"], first["at_s"], first["at_level"]), ("web_threads", 70.0, 1.5))
            self.assertEqual(report["resources"][1]["at_level"], 2.0)   # the step still running when it broke
            self.assertIsNone(report["resources"][2]["first_at"])        # CPU never reached 90 %
            v = breaking.verdict(report)
            self.assertIn("The server broke at x2", v)
            self.assertIn("last healthy step x1.5", v)
            self.assertIn("web threads (tomcat) at x1.5", v)
            page = (folder / "breaking-point.html").read_text(encoding="utf-8")
            self.assertIn("What saturated first", page)
            self.assertTrue((folder / "breaking-point.json").exists())


    def test_after_a_person_takes_over_no_step_is_blamed(self):
        manual = {"outcome": "manual", "level": 3.0, "step_started": 1200, "detail": {"at": 1250, "level": 3.0}}
        steps = [{"level": 2.0, "start": 1100, "end": 1200}]
        self.assertEqual(breaking._step_at(steps, manual, 1150), 2.0)
        self.assertEqual(breaking._step_at(steps, manual, 1220), 3.0)
        self.assertIsNone(breaking._step_at(steps, manual, 1300))   # the sliders set the load by then

    def test_a_generator_out_of_cpu_first_is_said(self):
        ts = [1000 + 5 * i for i in range(10)]
        stress = {"run": "r1", "scenario": "s", "changes": [{"t": 1000}],
                  "auto": {"outcome": "generator_limit", "level": 4.0, "step_started": 1000, "steps": [],
                           "detail": {"level": 4.0, "users_needed": 2000, "threads": 1000}}}
        metrics = {"generator_cpu_cores_max": [[t, 1.0 if t >= 1010 else 0.2] for t in ts],
                   "generator_cpu_limit_cores": [[t, 1.0] for t in ts],
                   "app_cpu_cores": [[t, 1.0 if t >= 1030 else 0.2] for t in ts],
                   "app_cpu_limit_cores": [[t, 1.0] for t in ts]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "stress.json").write_text(json.dumps(stress), encoding="utf-8")
            (folder / "app-metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
            report = breaking.analyse(folder)
        self.assertTrue(report["generator_first"])
        self.assertIn("A load generator ran out of CPU before that", breaking.verdict(report))


if __name__ == "__main__":
    unittest.main()
