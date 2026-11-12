"""Stopping a test: the automatic stop, the stop page, the request the pods hold and the loop that waits for them."""
from __future__ import annotations

import http.client
import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from morfeo_lab.errors import LabError
from morfeo_lab.run import generators
from morfeo_lab.run.stop import BY_TEXT, AutoStop, StopRequest, StopServer

CFG = {"enabled": True, "window": "10s", "server_error_pct": 1.0, "min_errors": 3}


def totals(req, fail, by=None):
    return {"req": float(req), "fail": float(fail), "fail_by": {k: float(v) for k, v in (by or {}).items()},
            "le": {}, "users": 0.0, "setup": 0.0}


class Auto(unittest.TestCase):
    def test_stops_when_the_window_passes_the_limit(self):
        a = AutoStop(CFG)
        self.assertIsNone(a.check(totals(0, 0), 0.0))
        self.assertIsNone(a.check(totals(500, 0), 5.0))   # not a full window yet
        req = a.check(totals(1000, 20, {("POST /api/retirada", "503"): 15, ("GET /api/saldo/{id}", "503"): 5}), 10.0)
        self.assertIsNotNone(req)
        self.assertEqual((req.by, req.endpoint, req.code), ("autostop", "POST /api/retirada", "503"))
        self.assertEqual(req.window["server_errors"], 20)
        self.assertIn("POST /api/retirada", req.reason)

    def test_one_error_alone_does_not_stop(self):
        a = AutoStop(CFG)   # 2 % of 50 requests, but only 1 error: below min_errors
        a.check(totals(0, 0), 0.0)
        self.assertIsNone(a.check(totals(50, 1, {("GET /a", "503"): 1}), 10.0))

    def test_below_the_limit_does_not_stop(self):
        a = AutoStop(CFG)
        a.check(totals(0, 0), 0.0)
        self.assertIsNone(a.check(totals(1000, 5, {("GET /a", "503"): 5}), 10.0))   # 0.5 %

    def test_only_the_last_window_counts(self):
        a = AutoStop(CFG)
        a.check(totals(0, 0), 0.0)
        a.check(totals(100, 50, {("GET /a", "503"): 50}), 5.0)    # an early burst ...
        self.assertIsNotNone(a.check(totals(200, 50, {("GET /a", "503"): 50}), 10.0))   # 25 % of the window
        b = AutoStop(CFG)
        b.check(totals(100, 50, {("GET /a", "503"): 50}), 0.0)
        b.check(totals(1100, 50, {("GET /a", "503"): 50}), 10.0)
        self.assertIsNone(b.check(totals(2100, 50, {("GET /a", "503"): 50}), 20.0))   # the burst is older than 10 s


class Request(unittest.TestCase):
    def test_round_trip(self):
        req = StopRequest("grafana", "by hand", at=123.5)
        back = StopRequest.parse(req.payload())
        self.assertEqual((back.by, back.reason, back.at), ("grafana", "by hand", 123.5))

    def test_a_bare_file_is_a_stop(self):
        self.assertEqual(StopRequest.parse("{}").by, "terminal")
        self.assertEqual(StopRequest.parse("not json").by, "terminal")
        self.assertIsNone(StopRequest.parse(None))


class Page(unittest.TestCase):
    def setUp(self):
        self.page = StopServer(0)
        self.assertTrue(self.page.start())
        self.page.port = self.page.httpd.server_address[1]
        self.addCleanup(self.page.close)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.page.port}{path}", timeout=5) as r:
            return r.read().decode()

    def post(self, data: bytes, headers: dict | None = None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.page.port}/stop", data=data, headers=headers or {})
        return urllib.request.urlopen(req, timeout=5).read().decode()

    def test_get_never_stops(self):
        self.page.running("Demo")
        self.assertIn("Stop the test now", self.get("/stop"))
        self.assertIsNone(self.page.take())
        self.assertEqual(json.loads(self.get("/status"))["scenario"], "Demo")

    def test_post_stops_the_running_scenario(self):
        self.page.running("Demo")
        self.assertIn("Stop requested", self.post(b"confirm=1"))
        self.assertEqual(self.page.take().by, "grafana")

    def test_post_without_confirmation_is_refused(self):
        self.page.running("Demo")
        with self.assertRaises(urllib.error.HTTPError):
            self.post(b"")
        self.assertIsNone(self.page.take())

    def test_the_page_itself_may_stop(self):
        self.page.running("Demo")
        self.post(b"confirm=1", {"Origin": f"http://localhost:{self.page.port}", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(self.page.take().by, "grafana")

    def test_another_web_page_may_not(self):
        self.page.running("Demo")
        for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Origin": "http://localhost:3000"}):   # not even Grafana itself: the button opens the page
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.post(b"confirm=1", headers)
            self.assertEqual(err.exception.code, 403)
        self.assertIsNone(self.page.take())

    def test_nothing_running(self):
        self.assertIn("No test is running", self.post(b"confirm=1"))
        self.assertIsNone(self.page.take())

    def test_a_port_in_use_is_reported(self):
        # on Windows SO_REUSEADDR would let a second server take the same port: run must warn instead
        other = StopServer(self.page.port)
        self.assertFalse(other.start())
        other.close()

    def test_a_wrong_content_length_does_not_hang_the_page(self):
        self.page.running("Demo")
        for length in ("-1", "abc"):
            conn = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=5)
            conn.putrequest("POST", "/stop")
            conn.putheader("Content-Length", length)
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 400)
            conn.close()
        self.assertIsNone(self.page.take())


# ---------------------------------------------------------------- the waiting loop, with fake pods
def metrics(req, fail, endpoint="POST /api/retirada"):
    return (f'morfeo_requests_total{{run="r",stage="main",endpoint="GET /a",code="200",result="ok"}} {req - fail}\n'
            f'morfeo_requests_total{{run="r",stage="main",endpoint="{endpoint}",code="503",result="server_5xx"}} {fail}\n')


class FakeGen:
    def __init__(self, script):
        self.script, self.i, self.stop, self.pod = script, 0, None, "gen-0"

    def poll(self):
        req, fail = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        done = self.stop is not None and self.i > 3
        return done, True, metrics(req, fail), self.stop

    def request_stop(self, payload):
        self.stop = self.stop or payload


class FakeKube:
    def try_json(self, *a):
        return None


class Watch(unittest.TestCase):
    def setUp(self):
        sleep = generators.time.sleep
        generators.time.sleep = lambda s: None
        self.addCleanup(setattr, generators.time, "sleep", sleep)
        self.clock = [1000.0]
        real = generators.time.time
        generators.time.time = lambda: self.clock[0]
        self.addCleanup(setattr, generators.time, "time", real)

    def run_watch(self, *gens, **kw):
        def tick(_):   # every second of the loop advances the fake clock
            self.clock[0] += 1
        generators.time.sleep = tick
        return generators.watch(FakeKube(), None, "job", "ns", list(gens), self.clock[0], 600, 0, 1.0, 7200,
                                quiet=True, **kw)

    def test_a_stop_that_did_not_reach_a_pod_is_sent_again(self):
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        sent = gen.request_stop
        calls = []

        def flaky(payload):   # the first `kubectl exec` fails: nothing is written
            calls.append(payload)
            if len(calls) > 1:
                sent(payload)
        gen.request_stop = flaky
        page = StopServer(0)
        page.running("Demo")
        page.request("grafana", "by hand")
        stop = self.run_watch(gen, stop_page=page)
        self.assertEqual(stop.by, "grafana")
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(StopRequest.parse(gen.stop).by, "grafana")

    def test_generators_that_do_not_stop_are_collected_anyway(self):
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        stuck = gen.poll
        gen.poll = lambda: (False, *stuck()[1:])   # JMeter never ends
        page = StopServer(0)
        page.running("Demo")
        page.request("grafana", "by hand")
        stop = self.run_watch(gen, stop_page=page)   # returns, no LabError: the results get collected
        self.assertEqual(stop.by, "grafana")
        self.assertGreaterEqual(self.clock[0] - 1000.0, generators.STOP_TIMEOUT)

    def test_after_ctrl_c_generators_that_do_not_stop_are_collected_anyway(self):
        # the second watch of the Ctrl+C path (execute.py): the stop was already sent, JMeter never ends
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        stuck = gen.poll
        gen.poll = lambda: (False, *stuck()[1:])
        ctrl_c = StopRequest("ctrl_c", "Stopped by hand with Ctrl+C in the terminal")
        gen.request_stop(ctrl_c.payload())
        stop = self.run_watch(gen, stopped=ctrl_c)   # returns, no LabError: the results get collected
        self.assertEqual(stop.by, "ctrl_c")
        self.assertGreaterEqual(self.clock[0] - 1000.0, generators.STOP_TIMEOUT)
        call = Path(generators.__file__).with_name("execute.py").read_text(encoding="utf-8")
        second_watch = call[call.index("except KeyboardInterrupt"):call.index("finally:", call.index("except KeyboardInterrupt"))]
        self.assertNotIn("timeout=", second_watch)   # a shorter timeout there would raise before the stop deadline

    def test_a_failed_poll_does_not_stop_the_test(self):
        # generator b has 40 old errors (1.2 % of its requests) and no new ones; one failed poll of b must not make
        # the next sample count its whole history as errors of the last 10 s
        a = FakeGen([(i * 100, 0) for i in range(40)])
        b = FakeGen([(3400 + i * 10, 40) for i in range(40)])

        def polled(gen, fail_at=None):
            base = gen.poll

            def poll():
                _, s, txt, st = base()
                return gen.i > 12, s, ("" if gen.i == fail_at else txt), st   # "" = the exec failed
            return poll
        a.poll, b.poll = polled(a), polled(b, fail_at=2)
        self.assertIsNone(self.run_watch(a, b, autostop=AutoStop(CFG)))
        self.assertIsNone(a.stop)

    def test_client_errors_never_stop_the_test(self):
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        base = gen.poll

        def with_400s():   # half of the answers are 400 (insufficient funds): client errors, not server errors
            done, s, txt, st = base()
            n = gen.i * 50
            txt += f'morfeo_requests_total{{run="r",stage="main",endpoint="POST /x",code="400",result="client_4xx"}} {n}\n'
            return gen.i > 20, s, txt, st
        gen.poll = with_400s
        self.assertIsNone(self.run_watch(gen, autostop=AutoStop(CFG)))
        self.assertEqual(generators.parse_exporter([with_400s()[2]])["fail"], 0)

    def test_autostop_writes_the_reason_in_the_pods(self):
        gen = FakeGen([(i * 100, 0 if i < 3 else (i - 2) * 30) for i in range(40)])
        stop = self.run_watch(gen, autostop=AutoStop(CFG))
        self.assertEqual(stop.by, "autostop")
        self.assertEqual(StopRequest.parse(gen.stop).endpoint, "POST /api/retirada")

    def test_no_failures_no_stop(self):
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        gen_done = gen.poll

        def poll():
            done, s, txt, st = gen_done()
            return gen.i > 20, s, txt, st
        gen.poll = poll
        self.assertIsNone(self.run_watch(gen, autostop=AutoStop(CFG)))
        self.assertIsNone(gen.stop)

    def test_a_request_held_by_the_pods_is_reported(self):
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        gen.stop = StopRequest("terminal", "from another terminal").payload()
        stop = self.run_watch(gen)
        self.assertEqual((stop.by, stop.reason), ("terminal", "from another terminal"))

    def test_the_stop_page(self):
        page = StopServer(0)
        page.running("Demo")
        page.request("grafana", "by hand")
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        stop = self.run_watch(gen, stop_page=page)
        self.assertEqual(stop.by, "grafana")
        self.assertEqual(StopRequest.parse(gen.stop).by, "grafana")

    def test_a_poll_that_cannot_even_start_does_not_end_the_test(self):
        # a run with 30,000 users once got "can't start new thread" while polling: the test must go on
        gen = FakeGen([(i * 100, 0) for i in range(40)])
        base, calls = gen.poll, []

        def poll():
            calls.append(1)
            if len(calls) in (2, 3):
                raise RuntimeError("can't start new thread")
            done, s, txt, st = base()
            return gen.i > 10, s, txt, st
        gen.poll = poll
        self.assertIsNone(self.run_watch(gen))   # finished by itself, no exception
        self.assertGreater(len(calls), 3)

    def test_polls_that_keep_failing_give_up(self):
        gen = FakeGen([(0, 0)])

        def poll():
            raise RuntimeError("can't start new thread")
        gen.poll = poll
        with self.assertRaises(generators.PollFailed):
            self.run_watch(gen)
        self.assertGreater(self.clock[0] - 1000.0, generators.POLL_GIVE_UP)

    def test_watch_starts_no_threads_while_the_test_runs(self):
        import threading
        gens = [FakeGen([(i * 100, 0) for i in range(30)]) for _ in range(4)]
        for g in gens:
            base = g.poll
            g.poll = (lambda b, gen: lambda: (gen.i > 12, *b()[1:]))(base, g)
        started, real_start = [], threading.Thread.start

        def counting(self_):
            started.append(self_)
            real_start(self_)
        threading.Thread.start = counting
        self.addCleanup(setattr, threading.Thread, "start", real_start)
        self.assertIsNone(self.run_watch(*gens))
        self.assertLessEqual(len(started), len(gens))   # the pool's own workers only, never new ones per poll

    def test_a_generator_that_died_is_not_taken_for_a_lab_that_cannot_follow(self):
        # LabError is a RuntimeError: a dead generator pod (Roster) or the emergency button must still end the test
        # as before, at once, and never be retried as "could not ask the generators"
        gen = FakeGen([(0, 0)])
        calls = []

        def poll():
            calls.append(1)
            raise LabError("The generator gen-0 stopped before the end of the test")
        gen.poll = poll
        with self.assertRaises(LabError) as caught:
            self.run_watch(gen)
        self.assertNotIsInstance(caught.exception, generators.PollFailed)
        self.assertEqual(len(calls), 1)

    def test_giving_up_keeps_a_stop_already_requested(self):
        gen = FakeGen([(i * 100, 0) for i in range(30)])
        base, n = gen.poll, [0]

        def poll():   # works once (so the stop page request is sent), then never again
            n[0] += 1
            if n[0] > 1:
                raise OSError(11, "Resource temporarily unavailable")
            return base()
        gen.poll = poll
        page = StopServer(0)
        page.running("Demo")
        page.request("grafana", "by hand")
        with self.assertRaises(generators.PollFailed) as caught:
            self.run_watch(gen, stop_page=page)
        self.assertEqual(caught.exception.stop.by, "grafana")


class LabError_(unittest.TestCase):
    """execute.stop_after_lab_error and in_parallel when the machine is short of threads or processes."""

    def test_a_previous_stop_keeps_its_reason_and_a_stop_that_cannot_be_sent_does_not_abort(self):
        from morfeo_lab.run.execute import stop_after_lab_error
        sent, waited = [], []

        class Gen:
            def __init__(self, fails):
                self.fails = fails

            def request_stop(self, payload):
                if self.fails:
                    raise OSError(11, "Resource temporarily unavailable")
                sent.append(payload)
        before = StopRequest("grafana", "by hand")
        stop = stop_after_lab_error(generators.PollFailed("could not ask", stop=before), waited.append,
                                    [Gen(True), Gen(False)])
        self.assertIs(stop, before)                 # not relabelled as lab_error
        self.assertEqual(len(sent), 1)              # the generator that could be reached got it
        self.assertEqual(waited, [before])          # and the wait (watch) still ran: it resends to the others

    def test_without_a_previous_stop_it_is_a_lab_error(self):
        from morfeo_lab.run.execute import stop_after_lab_error

        def wait(_):
            raise generators.PollFailed("still nothing")   # tolerated: collect what there is
        stop = stop_after_lab_error(generators.PollFailed("can't start new thread"), wait, [])
        self.assertEqual(stop.by, "lab_error")
        self.assertIn("lab_error", BY_TEXT)

    def test_a_lab_error_while_stopping_is_not_hidden(self):
        from morfeo_lab.run.execute import stop_after_lab_error

        class Gen:
            def request_stop(self, payload):
                raise LabError("Program not found: 'kubectl'")
        with self.assertRaises(LabError):
            stop_after_lab_error(generators.PollFailed("x"), lambda s: None, [Gen()])

    def test_in_parallel_goes_one_by_one_when_no_thread_can_start(self):
        real = generators.ThreadPoolExecutor

        class NoThreads:
            def __init__(self, *a, **k):
                raise RuntimeError("can't start new thread")
        generators.ThreadPoolExecutor = NoThreads
        self.addCleanup(setattr, generators, "ThreadPoolExecutor", real)
        self.assertEqual(generators.in_parallel(lambda x: x * 2, [1, 2, 3]), [2, 4, 6])

    def test_in_parallel_does_not_hide_a_lab_error(self):
        def fn(x):
            raise LabError("The generator gen-0 stopped before the end of the test")
        with self.assertRaises(LabError):
            generators.in_parallel(fn, [1, 2])


class Exporter(unittest.TestCase):
    def test_failures_by_endpoint(self):
        t = generators.parse_exporter([metrics(100, 7)])
        self.assertEqual(t["fail"], 7)
        self.assertEqual(t["fail_by"], {("POST /api/retirada", "503"): 7.0})


if __name__ == "__main__":
    unittest.main()
