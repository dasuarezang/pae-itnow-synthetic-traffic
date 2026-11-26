"""The control panel of a stress test (`morfeo-lab stress`): sliders that set the load while the test runs.

It runs inside the cluster (a Deployment of the monitoring namespace, with the generator image), so it works even
when the terminal that runs the test is gone. `morfeo-lab up` mounts this file from a ConfigMap.

    GET  /                 the panel: a global slider and one per endpoint, with live figures
    GET  /state            the multipliers, for the plan in the generators (read every 2 s)
    GET  /api/status       everything the panel shows
    GET  /api/changes      every move of the sliders since the test started (the lab keeps them with the results)
    POST /api/set          {"global": x, "endpoints": {"<i>": x}}: the panel moves a slider
    POST /api/configure    the lab starts a stress test (the normal traffic of the plan, the run, the generators)
    POST /api/idle         the lab ends it: no load until the next one
    POST /api/auto         {"action": "pause" | "resume" | "back" | "set", "step": x, "hold_s": s}: the staircase
    GET  /metrics          morfeo_stress_multiplier{run, scenario, endpoint}: Grafana draws the changes
    GET  /healthz          ready

The multipliers are relative to the normal traffic of the logs (x1). The global one moves the sessions that follow the
Markov chain, so the share of every endpoint stays the one of the logs; the one of an endpoint adds users that only
call that endpoint, at the pace the logs give after it. A slider change is a POST of the panel's own page; another
website (`Sec-Fetch-Site: cross-site`) cannot move them, and kind publishes the port on 127.0.0.1 only. Only the
standard library: the generator image has Python and nothing else is needed.

The state is saved to a file (STATE_FILE, an emptyDir) after every change and read back on start: if the container
restarts during a test, the load and the history go on where they were.

The load is in USERS AT ONCE: `global` is the users that follow the sessions of the logs (the Markov chain, so
the share of every endpoint is the one of the logs) and each endpoint has its dedicated users, who only call it. Every
thread of the generators is one user, inside or waiting outside, so the most users at once is the threads of the
generators (`threads`): the slider goes up to there, and a number above it is accepted with a warning. "x1" (the
normal traffic of the logs) is `usuarios_x1` users (Little's law: sessions per second x how long a session lasts); the
panel shows what a number of users is in times the normal traffic.

The automatic staircase (`morfeo-lab stress --auto`) runs here too, so it goes on without the terminal: it starts at
`start` users, adds `step` users every `hold_s` seconds to the session users or to one endpoint, and every 2 s looks at
the last 15 s in Prometheus. The first step starts with the first requests that arrive, and a step only counts the
seconds with figures: without them (the generators still starting, Prometheus down) the staircase waits, it never
climbs blind. The server breaks when more than `max_error_pct` % of the requests are server errors, the p95 is above
`max_p95_ms`, or no answer comes back while the generators are sending, for 10 s in a row. A next step with more users
than the generators have threads stops the staircase before it: from there the generators, not the server, would set
the limit. Either way the lab stops the test. Once a stop is asked for (by a person, the time limit or the staircase
itself: the generators publish it), the staircase stands still: a test that winds down is not a server that broke.
Moving a slider hands the load over to the person.
"""
from __future__ import annotations

import base64
import json
import math
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_USERS = 10_000_000
BREAK_FOR_S = 10          # the server must fail for this long in a row
WINDOW = "15s"            # what the autopilot looks at
FAILURES = 'result=~"server_5xx|network|assertion"'


def logo_uri() -> str:
    """The MORFEO logo (deploy/brand/logo.svg), which `morfeo-lab up` mounts next to this script; "" without it."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.svg"), "rb") as fh:
            return "data:image/svg+xml;base64," + base64.b64encode(fh.read().strip()).decode("ascii")
    except OSError:
        return ""


class Control:
    def __init__(self, prometheus: str | None, clock=time.time, state_file: str | None = None):
        self.prometheus, self.clock, self.state_file = prometheus, clock, state_file
        self.lock = threading.Lock()
        self.config: dict | None = None      # what the lab sent with /api/configure
        self.global_mult = 0.0
        self.endpoints: dict[int, float] = {}
        self.version = 0
        self.changes: list[dict] = []        # every move of a slider, for the results of the test
        self.running = False
        self.auto: dict | None = None        # the automatic staircase, when there is one
        self._load()

    def _load(self):
        if not self.state_file or not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.config, self.running = saved.get("config"), bool(saved.get("running"))
            self.global_mult = _users(saved.get("global", 0))
            self.endpoints = {int(k): _users(v) for k, v in (saved.get("endpoints") or {}).items()}
            self.version, self.changes = int(saved.get("version", 0)), list(saved.get("changes") or [])
            self.auto = _restored(saved["auto"]) if saved.get("auto") else None
        except (OSError, ValueError, TypeError):
            pass   # a broken file: start empty

    def _save(self):
        if not self.state_file:
            return
        tmp = self.state_file + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"config": self.config, "running": self.running, "global": self.global_mult,
                           "endpoints": {str(k): v for k, v in self.endpoints.items()}, "version": self.version,
                           "changes": self.changes, "auto": self.auto}, fh)
            os.replace(tmp, self.state_file)
        except OSError as e:   # the change is applied anyway; only a restart would lose it
            sys.stderr.write(f"stresscontrol: could not save the state ({e})\n")

    # ---------------------------------------------------------------- the lab
    def configure(self, cfg: dict) -> dict:
        vivo = cfg.get("vivo") or {}
        if not isinstance(vivo.get("dedicadas"), list) or "sesiones_s" not in vivo:
            raise ValueError("the plan has no live section (morfeo jmeter --mode live)")
        with self.lock:
            old = (self.config, self.global_mult, self.endpoints)
            self.config = cfg
            try:
                self.global_mult = _users(cfg.get("global", 0))
                self.endpoints = {int(k): _users(v) for k, v in (cfg.get("endpoints") or {}).items()}
                auto = None
                if cfg.get("auto_state"):                   # the lab restoring a panel that lost its state
                    auto = _restored(cfg["auto_state"])
                elif cfg.get("auto"):
                    auto = self._new_auto(cfg["auto"], len(vivo["dedicadas"]))
            except (ValueError, TypeError, KeyError):
                self.config, self.global_mult, self.endpoints = old   # a refused test changes nothing
                raise
            self.running = True
            self.changes = list(cfg.get("changes") or [])
            self.auto = auto
            if auto and cfg.get("auto") and not cfg.get("auto_state"):
                self._apply(auto["level"])
            self._changed("lab")
            return self._state()

    def _new_auto(self, a: dict, n: int) -> dict:
        target = a.get("target", "global")
        if target != "global" and not (isinstance(target, int) and 0 <= target < n):
            raise ValueError(f"the staircase target must be 'global' or an endpoint from 0 to {n - 1}")
        start, step, hold = _users(a.get("start", 100)), _users(a.get("step", 100)), float(a.get("hold_s", 60))
        if step <= 0 or not 5 <= hold <= 3600:
            raise ValueError("the step must be 1 user or more and the hold between 5 and 3600 s")
        max_error = float(a.get("max_error_pct", 5.0))
        p95 = a.get("max_p95_ms")
        if not 0 <= max_error < 100 or (p95 is not None and not float(p95) > 0):
            raise ValueError("the error limit must be from 0 to less than 100 % and the p95 limit more than 0 ms")
        threads = (self.config or {}).get("threads")
        if threads and start > threads:
            raise ValueError(f"the first step, {start:,} users, is more than the {threads:,} users the generators can "
                             "have at once: start lower, or use more --generators")
        # step_started stays empty until the first requests arrive; held_s counts the seconds with figures
        return {"target": target, "start": start, "step": step, "hold_s": hold, "max_error_pct": max_error,
                "max_p95_ms": None if p95 is None else float(p95),
                "app_p95_ms": None if a.get("app_p95_ms") is None else float(a["app_p95_ms"]), "active": True, "paused": False, "level": start,
                "step_started": None, "held_s": 0.0, "tick_at": None, "steps": [], "outcome": None, "detail": None,
                "breach_since": None, "last": None, "stopping": False}

    def _apply(self, level: float):
        if self.auto["target"] == "global":
            self.global_mult = level
        else:
            self.endpoints[int(self.auto["target"])] = level

    def idle(self) -> dict:
        with self.lock:
            self.running = False
            self.global_mult, self.endpoints = 0.0, {}
            if self.auto:
                self.auto["active"] = False   # the test ended: a look of the autopilot under way changes nothing
            self._changed("lab")
            return self._state()

    # ---------------------------------------------------------------- the panel
    def set(self, body: dict) -> dict:
        with self.lock:
            if not self.running:
                raise ValueError("no stress test is running")
            n = len(self.config["vivo"]["dedicadas"])
            if "global" in body:
                self.global_mult = _users(body["global"])
            for k, v in (body.get("endpoints") or {}).items():
                i = int(k)
                if not 0 <= i < n:
                    raise ValueError(f"there is no endpoint {i}")
                self.endpoints[i] = _users(v)
            if self.auto and self.auto["active"]:   # a person takes over: the staircase stops where it was
                self.auto["active"] = False
                self.auto["outcome"] = "manual"
                self.auto["detail"] = {"at": round(self.clock(), 3), "level": self.auto["level"]}
            self._changed("panel")
            return self._state()

    # ---------------------------------------------------------------- the automatic staircase
    def auto_action(self, body: dict) -> dict:
        with self.lock:
            a = self.auto
            if not self.running or not a or not a["active"]:
                raise ValueError("no automatic staircase is running")
            action = body.get("action")
            if action == "pause":
                a["paused"] = True
            elif action == "resume":
                a["paused"] = False
            elif action == "back":
                a["level"] = max(a["start"], a["level"] - a["step"])
                a["held_s"] = 0.0
                if a["step_started"] is not None:
                    a["step_started"] = self.clock()
                self._apply(a["level"])
            elif action == "set":
                if "step" in body:
                    step = _users(body["step"])
                    if step <= 0:
                        raise ValueError("the step must be 1 user or more")
                    a["step"] = step
                if "hold_s" in body:
                    hold = float(body["hold_s"])
                    if not 5 <= hold <= 3600:
                        raise ValueError("the hold must be between 5 and 3600 s")
                    a["hold_s"] = hold
            else:
                raise ValueError("action must be pause, resume, back or set")
            self._changed(f"auto:{action}")
            return self._public_auto()

    def tick(self, measure=None) -> str | None:
        """One look of the autopilot (every 2 s): break, generator limit or the next step. Returns the outcome."""
        with self.lock:
            a = self.auto
            if not self.running or not a or not a["active"] or a["outcome"]:
                return a and a["outcome"]
            cfg = self.config
        m = (measure or self._measure)(cfg.get("run"), cfg.get("scenario"))
        now = self.clock()
        with self.lock:
            a = self.auto
            if not self.running or not a or not a["active"] or a["outcome"]:
                return a and a["outcome"]
            requested = self._requested_rps()
            last_tick, a["tick_at"] = a.get("tick_at"), now
            a["last"] = {**m, "requested_rps": requested, "t": round(now, 3)}
            if not m:
                return None   # no figures (Prometheus does not answer): wait, do not climb blind
            if m.get("stopping"):
                # a stop was asked for (a person, the time limit): the test winds down, nothing here is a break
                a["breach_since"], a["stopping"] = None, True
                return None
            if a["step_started"] is None:
                if not (m.get("rps") or 0) > 0:
                    return None   # the generators have not sent anything yet: the first step starts with the traffic
                a["step_started"], a["held_s"] = now, 0.0
                self._changed("auto:start")
                return None
            cause = self._breach(m, requested)
            if cause:
                a["breach_since"] = a.get("breach_since") or now
                if now - a["breach_since"] >= BREAK_FOR_S:
                    self._finish("break", {**m, "cause": cause}, requested, now)
                    return "break"
                return None   # failing now: no new step until it is clear whether it breaks
            a["breach_since"] = None
            if a["paused"] or not (m.get("rps") or 0) > 0:
                return None   # only the seconds with answers count towards the hold
            a["held_s"] = a.get("held_s", 0.0) + (now - last_tick if last_tick is not None else 0.0)
            if a["held_s"] < a["hold_s"]:
                return None
            self._close_step(m, requested, now)
            threads = cfg.get("threads")
            following = a["level"] + a["step"]
            needed = self._users_at(following, a["target"])
            if threads and needed > threads:
                # the next step has more users than the generators have threads (one user each): from there on the
                # generators, not the server, would set the limit
                self._finish("generator_limit", {**m, "next_level": following, "users_needed": needed,
                                                 "threads": threads}, requested, now)
                return "generator_limit"
            a["level"] = following
            a["step_started"], a["held_s"] = now, 0.0
            self._apply(a["level"])
            self._changed("auto")
            return None

    def _breach(self, m: dict, requested: float) -> str | None:
        """Why the server fails now, or None: too many server errors ("errors"), a p95 above the objective ("p95"), or
        no answer at all ("no_answers": requests are asked for, the generators have users waiting and nothing comes
        back in 15 s)."""
        a = self.auto
        if requested > 0 and not (m.get("rps") or 0) > 0 and (m.get("users") or 0) > 0:
            return "no_answers"
        if (m.get("fail_pct") or 0) > a["max_error_pct"]:
            return "errors"
        return "p95" if self._over(a, None, m.get("p95_ms")) else None

    @staticmethod
    def _over(a: dict, fail_pct, p95_ms) -> bool:
        p95_limit = a.get("max_p95_ms")
        return ((fail_pct or 0) > a["max_error_pct"]
                or (p95_limit is not None and (p95_ms or 0) > float(p95_limit)))

    def _close_step(self, m: dict, requested: float, now: float):
        a = self.auto
        a["steps"].append({"level": a["level"], "start": round(a["step_started"], 3), "end": round(now, 3),
                           "requested_rps": requested, "rps": m.get("rps"), "p95_ms": m.get("p95_ms"),
                           "fail_pct": m.get("fail_pct"), "c4xx_pct": m.get("c4xx_pct")})

    def _finish(self, outcome: str, m: dict, requested: float, now: float):
        a = self.auto
        # a healthy step had answers, and met both criteria of the break
        healthy = [s for s in a["steps"] if (s.get("rps") or 0) > 0 and s.get("fail_pct") is not None
                   and not self._over(a, s["fail_pct"], s.get("p95_ms"))]
        a["outcome"], a["active"] = outcome, False
        a["detail"] = {"at": round(now, 3), "level": a["level"], "requested_rps": requested, **m,
                       "last_healthy_level": healthy[-1]["level"] if healthy else None}
        self._changed(f"auto:{outcome}")

    def _users_at(self, level: int, target) -> int:
        """All the users at once with a level of the staircase on its target (the others as they are)."""
        g, ep = self.global_mult, dict(self.endpoints)
        if target == "global":
            g = level
        else:
            ep[int(target)] = level
        return g + sum(ep.values())

    def _requested_rps(self) -> float:
        return sum(r["requested_rps"] or 0.0 for r in _endpoint_rows(self.config["vivo"], self.global_mult,
                                                                     self.endpoints))

    def _measure(self, run: str | None, scenario: str | None) -> dict:
        """All the endpoints together, over the last 15 s: req/s, server errors, 4xx and p95."""
        if not self.prometheus or not run:
            return {}
        sel = f'run="{run}",scenario="{scenario}",stage="main"'

        def one(expr):
            rows = self._query(expr, strict=True)
            return _value(rows[0]) if rows else None
        try:
            return self._figures(one, sel, run, scenario)
        except OSError:   # Prometheus does not answer: no figures, not a healthy server
            return {}

    def _figures(self, one, sel: str, run: str, scenario: str) -> dict:
        rps = one(f"sum(rate(morfeo_requests_total{{{sel}}}[{WINDOW}]))")
        fail = one(f"sum(rate(morfeo_requests_total{{{sel},{FAILURES}}}[{WINDOW}]))")
        c4xx = one(f'sum(rate(morfeo_requests_total{{{sel},result="client_4xx"}}[{WINDOW}]))')
        p95 = one(f"histogram_quantile(0.95, sum by (le) (rate(morfeo_response_time_seconds_bucket{{{sel}}}[{WINDOW}])))")
        mean = one(f"sum(rate(morfeo_response_time_seconds_sum{{{sel}}}[{WINDOW}])) / "
                   f"sum(rate(morfeo_response_time_seconds_count{{{sel}}}[{WINDOW}]))")
        users = one(f'sum(morfeo_active_threads{{run="{run}",scenario="{scenario}"}})')
        stops = one(f'count(morfeo_stop_requested_seconds{{run="{run}",scenario="{scenario}"}})')
        return {"stopping": bool(stops), "rps": rps or 0.0, "fail_pct": 100 * (fail or 0) / rps if rps else None,
                "c4xx_pct": 100 * (c4xx or 0) / rps if rps else None, "p95_ms": p95 * 1000 if p95 is not None else None,
                "mean_ms": mean * 1000 if mean is not None else None, "users": users}

    def _public_auto(self) -> dict | None:
        a = self.auto
        if not a:
            return None
        out = {k: v for k, v in a.items() if k not in ("breach_since", "tick_at")}
        out["next_in_s"] = (max(0.0, a["hold_s"] - a.get("held_s", 0.0))
                            if a["active"] and not a["paused"] and a["step_started"] is not None else None)
        out["failing_for_s"] = round(self.clock() - a["breach_since"], 1) if a.get("breach_since") else 0
        return out

    def _changed(self, by: str):
        self.version += 1
        self.changes.append({"t": round(self.clock(), 3), "by": by, "global": self.global_mult,
                             "endpoints": {str(k): v for k, v in sorted(self.endpoints.items()) if v}})
        self._save()

    def all_changes(self) -> list[dict]:
        with self.lock:
            return list(self.changes)

    def _state(self) -> dict:
        return {"version": self.version, "running": self.running, "global": self.global_mult,
                "endpoints": {str(k): v for k, v in sorted(self.endpoints.items())}}

    def state(self) -> dict:
        with self.lock:
            return self._state()

    # ---------------------------------------------------------------- what the panel shows
    def status(self) -> dict:
        with self.lock:
            st = self._state()
            cfg = json.loads(json.dumps(self.config)) if self.config else None
            changes = list(self.changes[-50:])
            auto = json.loads(json.dumps(self._public_auto()))
        if not cfg:
            return {**st, "configured": False}
        vivo = cfg["vivo"]
        g = st["global"]
        ep = {int(k): v for k, v in st["endpoints"].items()}
        live = self._live(cfg.get("run"), cfg.get("scenario")) if st["running"] else {}
        rows = _endpoint_rows(vivo, g, ep)
        for r in rows:
            r.update(live.get("endpoints", {}).get(r["name"], {}))
        users = g + sum(ep.values())
        threads = cfg.get("threads")
        x1_users = _users_x1(vivo)
        return {**st, "configured": True, "run": cfg.get("run"), "scenario": cfg.get("scenario"),
                "mode": cfg.get("mode"), "x1": {"sessions_h": vivo["sesiones_h_x1"], "rps": vivo["rps_x1"],
                                                 "users": x1_users, "clients_h": vivo["clientes"],
                                                 "hours": vivo.get("horas")},
                "times_normal": g / x1_users if x1_users else None,
                "sessions_rps": _per_session_user_rps(vivo) * g, "requested_users": users,
                "max_users": threads, "threads": threads, "generator_limit": bool(threads and users > threads),
                "endpoints": rows, "live": live.get("total", {}), "changes": changes, "auto": auto}

    def _live(self, run: str | None, scenario: str | None) -> dict:
        """Per endpoint and in total: req/s, p95, server errors and 4xx of the last 30 s, and the users."""
        if not self.prometheus or not run:
            return {}
        sel = f'run="{run}",scenario="{scenario}",stage="main"'
        q = {
            "rps": f"sum by (endpoint) (rate(morfeo_requests_total{{{sel}}}[30s]))",
            "fail_rps": f"sum by (endpoint) (rate(morfeo_requests_total{{{sel},{FAILURES}}}[30s]))",
            "c4xx_rps": f'sum by (endpoint) (rate(morfeo_requests_total{{{sel},result="client_4xx"}}[30s]))',
            "p95_s": f"histogram_quantile(0.95, sum by (le, endpoint) "
                     f"(rate(morfeo_response_time_seconds_bucket{{{sel}}}[30s])))",
            "mean_s": f"sum by (endpoint) (rate(morfeo_response_time_seconds_sum{{{sel}}}[30s])) / "
                      f"sum by (endpoint) (rate(morfeo_response_time_seconds_count{{{sel}}}[30s]))",
        }
        per: dict[str, dict] = {}
        for key, expr in q.items():
            for row in self._query(expr):
                per.setdefault(row["metric"].get("endpoint", "?"), {})[key] = _value(row)
        total = {"rps": sum(v.get("rps") or 0 for v in per.values()),
                 "fail_rps": sum(v.get("fail_rps") or 0 for v in per.values()),
                 "c4xx_rps": sum(v.get("c4xx_rps") or 0 for v in per.values())}
        timed = [v for v in per.values() if v.get("mean_s") is not None and v.get("rps")]
        total["mean_s"] = (sum(v["mean_s"] * v["rps"] for v in timed) / sum(v["rps"] for v in timed)) if timed else None
        users = self._query(f'sum(morfeo_active_threads{{run="{run}",scenario="{scenario}"}})')
        total["users"] = _value(users[0]) if users else None
        for v in (*per.values(), total):
            rps = v.get("rps") or 0
            v["fail_pct"] = 100 * (v.get("fail_rps") or 0) / rps if rps else None
            v["c4xx_pct"] = 100 * (v.get("c4xx_rps") or 0) / rps if rps else None
        return {"endpoints": per, "total": total}

    def _query(self, expr: str, strict: bool = False) -> list[dict]:
        """The rows of a Prometheus query; when it does not answer, none (or OSError with `strict`)."""
        url = f"{self.prometheus}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                doc = json.loads(r.read())
        except Exception as e:   # the panel goes on without live figures
            if strict:
                raise OSError(str(e)) from None
            return []
        if strict and doc.get("status") != "success":
            raise OSError(doc.get("error") or "Prometheus error")
        return doc.get("data", {}).get("result", [])

    def metrics(self) -> str:
        with self.lock:
            cfg, st = self.config, self._state()
            auto = json.loads(json.dumps(self.auto)) if self.auto else None
        lines = ["# HELP morfeo_stress_multiplier Users at once set on the stress control panel (sessions, and the "
                 "dedicated users of each endpoint)",
                 "# TYPE morfeo_stress_multiplier gauge"]
        if cfg and st["running"]:
            labels = f'run="{_esc(cfg.get("run", "?"))}",scenario="{_esc(cfg.get("scenario", "?"))}"'
            lines.append(f'morfeo_stress_multiplier{{{labels},endpoint="(sessions)"}} {st["global"]}')
            for d in cfg["vivo"]["dedicadas"]:
                m = st["endpoints"].get(str(d["estado"]), 0)
                lines.append(f'morfeo_stress_multiplier{{{labels},endpoint="{_esc(d["nombre"])}"}} {m}')
        if cfg and auto:
            # the moment each step started and the moment the staircase ended: marks on the Grafana charts
            labels = f'run="{_esc(cfg.get("run", "?"))}",scenario="{_esc(cfg.get("scenario", "?"))}"'
            lines += ["# HELP morfeo_stress_step_seconds When each step of the automatic staircase started",
                      "# TYPE morfeo_stress_step_seconds gauge"]
            steps = [(s["level"], s["start"]) for s in auto["steps"]]
            if (auto["active"] or auto["outcome"]) and auto.get("step_started") is not None:
                steps.append((auto["level"], auto["step_started"]))
            seen = set()
            for level, start in reversed(steps):   # a level reached again after "back": its last start
                if level not in seen:
                    seen.add(level)
                    lines.append(f'morfeo_stress_step_seconds{{{labels},level="{_level(level)}"}} {start:.3f}')
            if auto["outcome"] and auto.get("detail"):
                lines += ["# HELP morfeo_stress_end_seconds When the automatic staircase ended, and why",
                          "# TYPE morfeo_stress_end_seconds gauge",
                          f'morfeo_stress_end_seconds{{{labels},outcome="{auto["outcome"]}",'
                          f'level="{_level(auto["level"])}"}} {auto["detail"]["at"]:.3f}']
        return "\n".join(lines) + "\n"


def _users(v) -> int:
    x = float(v)
    if not math.isfinite(x) or x < 0:
        raise ValueError("a number of users is 0 or more")
    return int(min(round(x), MAX_USERS))


def _users_x1(vivo: dict) -> float:
    """Users at once with the normal traffic of the logs (Little's law), for "x times the normal traffic"."""
    if vivo.get("usuarios_x1") is not None:
        return float(vivo["usuarios_x1"])
    return vivo.get("sesiones_s", 0.0) * vivo.get("sesion_s", 0.0)


def _per_session_user_rps(vivo: dict) -> float:
    """Requests per second of one user that follows the sessions of the logs (without the answer time)."""
    x1 = _users_x1(vivo)
    return vivo.get("rps_x1", 0.0) / x1 if x1 > 0 else 0.0


def _endpoint_rows(vivo: dict, g: int, ep: dict) -> list[dict]:
    """One row per endpoint: its normal traffic, its dedicated users and the requests per second asked of it (the
    share of the session users plus its dedicated users; None when the logs give no pace for a dedicated user)."""
    x1 = _users_x1(vivo)
    rows = []
    for d in vivo["dedicadas"]:
        users = ep.get(d["estado"], 0)
        from_sessions = d["rps_x1"] / x1 * g if x1 > 0 else 0.0
        pace = d.get("rps_usuario")
        dedicated = users * pace if pace is not None else (None if users else 0.0)
        rows.append({"index": d["estado"], "name": d["nombre"], "x1_rps": d["rps_x1"], "users": users,
                     "multiplier": users, "requested_rps": None if dedicated is None else from_sessions + dedicated,
                     "dedicated_rps": dedicated})
    return rows


def _value(row: dict) -> float | None:
    try:
        x = float(row["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _level(x: float) -> str:
    return format(int(x), "d") + " users"   # the label of a step on the Grafana marks


def _restored(saved: dict) -> dict:
    """A staircase as it was saved or shown: the count of a failure and the clock of the looks start again."""
    a = {k: v for k, v in saved.items() if k not in ("next_in_s", "failing_for_s")}
    a.update(breach_since=None, tick_at=None)
    a.setdefault("held_s", 0.0)
    a.setdefault("stopping", False)
    return a


def _esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------------------------------------- the page
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Stress control</title>
__ICON__
<style>
:root{--bg:#111418;--panel:#181c22;--ink:#e6e9ee;--muted:#98a1ae;--rule:#2a303a;--accent:#4aa3ff;--ok:#56c26a;
--warn:#f2b53a;--bad:#ff5a4f;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,"Segoe UI",sans-serif;
padding:20px max(16px,env(safe-area-inset-left,0px)) 40px}
h1{font-size:20px;margin:0 0 2px}.sub{color:var(--muted);margin:0 0 16px}
.bar{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 16px}
.tile{background:var(--panel);border:1px solid var(--rule);border-radius:8px;padding:10px 14px;min-width:140px}
.tile b{display:block;font-size:20px;font-variant-numeric:tabular-nums}.tile span{color:var(--muted);font-size:12px}
.card{background:var(--panel);border:1px solid var(--rule);border-radius:10px;padding:14px 16px;margin:0 0 14px}
.card h2{font-size:15px;margin:0 0 8px}
.ctl{display:grid;grid-template-columns:minmax(0,1fr) 120px;gap:12px;align-items:center}
input[type=range]{width:100%;accent-color:var(--accent)}
input[type=number]{width:100%;background:#0c0f13;color:var(--ink);border:1px solid var(--rule);border-radius:6px;
padding:6px 8px;font:inherit;font-variant-numeric:tabular-nums}
.scale{position:relative;height:16px;color:var(--muted);font-size:11px;margin-top:2px}
.scale span{position:absolute;transform:translateX(-50%);white-space:nowrap}
.scale span:first-child{transform:none}.scale span:last-child{transform:translateX(-100%)}
.tbl{overflow-x:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:8px 8px;border-bottom:1px solid var(--rule);vertical-align:middle}
th{color:var(--muted);font-weight:600;font-size:12px}td.name{font-family:ui-monospace,Consolas,monospace;font-size:13px}
td .ctl{grid-template-columns:minmax(160px,1fr) 96px}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}.muted{color:var(--muted)}
.note{border-left:3px solid var(--warn);padding:6px 10px;margin:8px 0;background:#201a0c;border-radius:0 6px 6px 0}
.off>*:not(.head){opacity:.5}
.auto{border-color:var(--accent)}.auto .row{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:6px 0}
.auto label{color:var(--muted);font-size:12px}.auto input[type=number]{width:90px}
button{font:inherit;background:#0c0f13;color:var(--ink);border:1px solid var(--rule);border-radius:6px;padding:6px 12px;
cursor:pointer}button:hover,button:focus-visible{border-color:var(--accent);outline:none}
.big{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.banner{border-radius:8px;padding:10px 14px;margin:8px 0;font-weight:600}
.banner.break{background:#3a1210;border:1px solid var(--bad)}.banner.gen{background:#201a0c;border:1px solid var(--warn)}
.banner.man{background:#0f1c2e;border:1px solid var(--accent)}
td.focus button{padding:4px 10px;font-size:12px}td.focus button.on{border-color:var(--accent);color:var(--accent)}
.head{display:flex;align-items:center;gap:10px;margin:0 0 2px}.head h1{margin:0}.head img{flex:none;display:block}
</style>
<div class="head">__LOGO__<h1>Stress control</h1></div>
<p class="sub" id="sub">Waiting for the lab…</p>
<div class="bar" id="tiles"></div>
<div id="notes"></div>
<div class="card auto" id="autoCard" hidden>
  <h2>Automatic staircase</h2>
  <div id="autoBanner"></div>
  <div class="row"><span class="big" id="autoLevel"></span><span class="muted" id="autoText"></span></div>
  <div class="row">
    <label for="autoStep">Step (users)</label><input type="number" id="autoStep" min="1" step="1">
    <label for="autoHold">Hold (s)</label><input type="number" id="autoHold" min="5" max="3600" step="1">
    <button id="autoApply">Apply</button><button id="autoPause">Pause</button><button id="autoBack">Step back</button>
  </div>
  <div class="tbl"><table><thead><tr><th>Step</th><th>Requested</th><th>Actual</th><th>p95</th><th>Server errors</th>
  <th>4xx</th></tr></thead><tbody id="autoRows"></tbody></table></div>
  <p class="muted" style="margin:6px 0 0">Moving any slider below hands the load over to you: the staircase stops.</p>
</div>
<div class="card" id="globalCard">
  <h2>Users at once, following the sessions of the logs (every endpoint, with the share of the logs)</h2>
  <div class="ctl"><div><input type="range" id="g" min="0" max="1000" step="1" aria-label="Users in sessions">
  <div class="scale" id="gscale"></div></div>
  <input type="number" id="gn" min="0" step="1" aria-label="Users in sessions, any number"></div>
  <p class="muted" id="gtext" style="margin:6px 0 0"></p>
</div>
<div class="card"><h2>Force one endpoint: dedicated users that only call it</h2>
<p class="muted" style="margin:0 0 8px">They come on top of the users above. <b>Focus</b> leaves only that endpoint:
the users above and the other endpoints go to 0.</p>
<div class="tbl"><table><thead><tr><th>Endpoint</th><th>Dedicated users</th><th></th>
<th>Normal (x1)</th><th>Requested</th><th>Actual</th><th>p95</th><th>Server errors</th><th>4xx</th></tr></thead>
<tbody id="rows"></tbody></table></div></div>
<script>
"use strict";
// The sliders are logarithmic from 1 user to the most users the generators can have at once (their threads): the
// top does not move. The box next to each one takes any number; above the top, a warning says the generators are
// the limit.
let hi=4, status=null, sending={};
const $=id=>document.getElementById(id);
function top_(){return Math.pow(10,hi)}
function toPos(u){if(!(u>0))return 0;return Math.max(1,Math.min(1000,Math.round(Math.log10(u)/hi*1000)))}
function toUsers(p){return p<=0?0:Math.max(1,Math.round(Math.pow(10,(p/1000)*hi)))}
function fmt(x,d=2){if(x===null||x===undefined||!isFinite(x))return "–";return x>=1000?Math.round(x).toLocaleString("en"):(+x).toFixed(d)}
function pct(x){return x===null||x===undefined?"–":fmt(x,2)+" %"}
function cls(x,a,b){return x===null||x===undefined?"muted":x>=b?"bad":x>=a?"warn":"ok"}
function users(x){return x==null?"–":Math.round(x).toLocaleString("en")}
// each label where its value is on the slider (logarithmic)
function scale(){const s=status||{},x1=s.x1&&s.x1.users;const marks=[["0",0],["1",0.1]];
  if(x1>=2&&x1<top_()/2)marks.push(["x1 = "+users(x1),toPos(x1)/10]);
  marks.push([users(top_())+(s.max_users?" (max)":""),100]);
  $("gscale").innerHTML=marks.map(t=>'<span style="left:'+t[1]+'%">'+t[0]+"</span>").join("")}
async function send(body,key){sending[key]=true;
  try{const r=await fetch("/api/set",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(r.ok){status=Object.assign(status||{},await r.json())}}catch(e){} finally{setTimeout(()=>{sending[key]=false},600)}}
let timers={};function later(key,fn){clearTimeout(timers[key]);timers[key]=setTimeout(fn,250)}
function setGlobal(u){$("g").value=toPos(u);$("gn").value=u;later("g",()=>send({global:u},"g"))}
$("g").addEventListener("input",e=>setGlobal(toUsers(+e.target.value)));
$("gn").addEventListener("change",e=>setGlobal(Math.max(0,Math.round(+e.target.value||0))));
function setEp(i,u){const s=$("s"+i),n=$("n"+i);s.value=toPos(u);n.value=u;later("e"+i,()=>send({endpoints:{[i]:u}},"e"+i))}
// Focus: only this endpoint. Its dedicated users keep their number, or take the users the test had (at least 1)
function focus(i){const s=status;if(!s)return;const r=s.endpoints.find(x=>x.index===i)||{};
  const u=Math.max(1,r.users||0,(r.users?0:s.requested_users||0));const eps={};
  s.endpoints.forEach(x=>{eps[x.index]=x.index===i?u:0});
  $("g").value=0;$("gn").value=0;s.endpoints.forEach(x=>{$("s"+x.index).value=toPos(eps[x.index]);$("n"+x.index).value=eps[x.index]});
  send({global:0,endpoints:eps},"focus")}
function render(){const s=status;if(!s)return;
  if(!s.configured||!s.running){$("sub").textContent=s.configured?"The stress test has ended. Start another one with morfeo-lab stress.":
    "No stress test is running. Start one with: morfeo-lab stress <plan.jmx>";
    document.body.classList.add("off");if(!s.configured)return}else{document.body.classList.remove("off")}
  if(s.max_users)hi=Math.max(1,Math.log10(s.max_users));
  if(s.running)$("sub").textContent="Run "+s.run+" · "+s.scenario+" · x1 = normal traffic of the logs: "+fmt(s.x1.sessions_h,1)+
    " sessions/h = "+fmt(s.x1.users,2)+" users at once, "+fmt(s.x1.rps,4)+" req/s";
  const L=s.live||{},req=s.endpoints.reduce((a,r)=>a+(r.requested_rps||0),0);
  $("tiles").innerHTML=[["Users asked for",users(s.requested_users)],["Users inside (generators)",users(L.users)],
    ["Most users at once",s.max_users?users(s.max_users):"–"],["Requested req/s (approx.)",fmt(req)],
    ["Actual req/s",fmt(L.rps)],["Server errors",'<span class="'+cls(L.fail_pct,1,5)+'">'+pct(L.fail_pct)+"</span>"],
    ["4xx",'<span class="'+cls(L.c4xx_pct,20,50)+'">'+pct(L.c4xx_pct)+"</span>"]]
    .map(t=>'<div class="tile"><b>'+t[1]+"</b><span>"+t[0]+"</span></div>").join("");
  const notes=[];if(s.generator_limit)notes.push("You asked for "+users(s.requested_users)+" users and the generators "+
    "can have "+users(s.max_users)+" at once (one per thread): the ones above that wait outside. Use more --generators "+
    "or --max-users.");
  $("notes").innerHTML=notes.map(n=>'<div class="note">'+n+"</div>").join("");
  if(!sending.g&&!sending.focus&&document.activeElement!==$("gn")&&document.activeElement!==$("g")){$("g").value=toPos(s.global);$("gn").value=s.global}
  $("gtext").textContent=users(s.global)+" users"+(s.times_normal==null?"":" = x"+fmt(s.times_normal,s.times_normal<10?2:0)+
    " of the normal traffic")+": about "+fmt(s.sessions_rps)+" req/s in sessions that follow the logs (more if the server answers fast, fewer if it is slow)";
  const tb=$("rows");if(tb.children.length!==s.endpoints.length){tb.innerHTML=s.endpoints.map(r=>
    "<tr><td class=name>"+r.name.replace(/</g,"&lt;")+"</td><td><div class=ctl><input type=range min=0 max=1000 id=s"+r.index+
    " aria-label='Dedicated users'><input type=number min=0 step=1 id=n"+r.index+"></div></td><td class=focus>"+
    "<button id=b"+r.index+" title='Only this endpoint: everything else goes to 0'>Focus</button></td><td id=x"+r.index+
    "></td><td id=q"+r.index+"></td><td id=a"+r.index+"></td><td id=p"+r.index+"></td><td id=f"+r.index+"></td><td id=c"+r.index+"></td></tr>").join("");
    s.endpoints.forEach(r=>{$("s"+r.index).addEventListener("input",e=>setEp(r.index,toUsers(+e.target.value)));
      $("n"+r.index).addEventListener("change",e=>setEp(r.index,Math.max(0,Math.round(+e.target.value||0))));
      $("b"+r.index).addEventListener("click",()=>focus(r.index))})}
  const focused=s.global===0&&s.endpoints.filter(r=>r.users>0).length===1;
  s.endpoints.forEach(r=>{const i=r.index;
    if(!sending["e"+i]&&!sending.focus&&document.activeElement!==$("n"+i)&&document.activeElement!==$("s"+i)){$("s"+i).value=toPos(r.users);$("n"+i).value=r.users}
    $("b"+i).classList.toggle("on",focused&&r.users>0);
    $("x"+i).textContent=fmt(r.x1_rps,4)+" req/s";$("q"+i).textContent=r.requested_rps==null?"as fast as it answers":fmt(r.requested_rps)+" req/s";
    $("a"+i).textContent=fmt(r.rps)+" req/s";$("p"+i).innerHTML=r.p95_s==null?"–":fmt(r.p95_s*1000,0)+" ms";
    $("f"+i).innerHTML='<span class="'+cls(r.fail_pct,1,5)+'">'+pct(r.fail_pct)+"</span>";
    $("c"+i).innerHTML='<span class="'+cls(r.c4xx_pct,20,50)+'">'+pct(r.c4xx_pct)+"</span>"});scale()}
async function auto(body){try{const r=await fetch("/api/auto",{method:"POST",headers:{"Content-Type":"application/json"},
  body:JSON.stringify(body)});if(r.ok)poll(true)}catch(e){}}
$("autoPause").addEventListener("click",()=>auto({action:status&&status.auto&&status.auto.paused?"resume":"pause"}));
$("autoBack").addEventListener("click",()=>auto({action:"back"}));
$("autoApply").addEventListener("click",()=>auto({action:"set",step:+$("autoStep").value,hold_s:+$("autoHold").value}));
function renderAuto(s){const a=s.auto,card=$("autoCard");card.hidden=!a;if(!a)return;
  const target=a.target==="global"?"in sessions (share of the logs)":"only on "+(s.endpoints.find(r=>r.index===a.target)||{}).name;
  $("autoLevel").textContent=users(a.level)+" users";
  const last=a.last||{};$("autoText").textContent=" "+target+
    (a.active?(a.paused?" · paused":a.step_started==null?" · waiting for the first requests":
      " · next step in "+fmt(a.next_in_s,0)+" s"):"")+
    (a.failing_for_s?" · failing for "+fmt(a.failing_for_s,0)+" s":"");
  if(document.activeElement!==$("autoStep"))$("autoStep").value=a.step;
  if(document.activeElement!==$("autoHold"))$("autoHold").value=a.hold_s;
  $("autoPause").textContent=a.paused?"Resume":"Pause";
  ["autoPause","autoBack","autoApply"].forEach(id=>$(id).disabled=!a.active);
  const d=a.detail||{};let b="";
  if(a.outcome==="break")b='<div class="banner break">The server broke with '+users(a.level)+" users: "+
    (d.cause==="no_answers"?"no answers while "+users(d.users)+" users waited":
     pct(d.fail_pct)+" server errors, p95 "+(d.p95_ms==null?"–":fmt(d.p95_ms,0)+" ms"))+". Last healthy step: "+
    (d.last_healthy_level==null?"none":users(d.last_healthy_level)+" users")+". The lab stops the test.</div>";
  else if(a.outcome==="generator_limit")b='<div class="banner gen">The generators are the limit: the next step ('+
    users(d.next_level)+" users) needs "+users(d.users_needed)+" users at once and they can have "+users(d.threads)+
    ". The server was healthy with "+users(a.level)+" users. Use more --generators.</div>";
  else if(a.outcome==="manual")b='<div class="banner man">You took over at '+users(d.level)+" users: the staircase stopped.</div>";
  $("autoBanner").innerHTML=b;
  $("autoRows").innerHTML=a.steps.map(t=>"<tr><td>"+users(t.level)+" users</td><td>"+fmt(t.requested_rps)+" req/s</td><td>"+
    fmt(t.rps)+" req/s</td><td>"+(t.p95_ms==null?"–":fmt(t.p95_ms,0)+" ms")+'</td><td class="'+cls(t.fail_pct,1,5)+'">'+
    pct(t.fail_pct)+"</td><td>"+pct(t.c4xx_pct)+"</td></tr>").join("")}
async function poll(once){try{const r=await fetch("/api/status",{cache:"no-store"});status=await r.json();render();
  renderAuto(status)}catch(e){}
  if(once!==true)setTimeout(poll,2000)}
scale();poll();
</script></html>"""


def page() -> str:
    """The panel, with the MORFEO logo when the lab mounted it next to this script."""
    uri = logo_uri()
    icon = f'<link rel="icon" type="image/svg+xml" href="{uri}">' if uri else ""
    logo = f'<img src="{uri}" width="32" height="32" alt="MORFEO">' if uri else ""
    return PAGE.replace("__ICON__", icon, 1).replace("__LOGO__", logo, 1)


class Handler(BaseHTTPRequestHandler):
    control: Control

    def _send(self, code: int, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, doc):
        self._send(code, json.dumps(doc).encode())

    def _body(self) -> dict:
        length = max(0, min(int(self.headers.get("Content-Length") or 0), 1_000_000))
        raw = self.rfile.read(length)
        return json.loads(raw or b"{}")

    def _trusted(self) -> bool:
        """The panel's own page (same origin) or a tool without browser headers (the lab, curl), addressed by a name
        of this machine or of the service (no DNS rebinding). Never another website."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("localhost", "127.0.0.1", "::1"):   # the lab posts from inside the pod, to 127.0.0.1
            return False
        return (self.headers.get("Sec-Fetch-Site") or "none").lower() in ("same-origin", "none")

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            self._send(200, b"ok", "text/plain")
        elif path == "/state":
            self._json(200, self.control.state())
        elif path == "/api/status":
            self._json(200, self.control.status())
        elif path == "/api/changes":
            self._json(200, self.control.all_changes())
        elif path == "/metrics":
            self._send(200, self.control.metrics().encode(), "text/plain; version=0.0.4")
        elif path in ("/", "/stress"):
            self._send(200, page().encode(), "text/html; charset=utf-8")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        try:
            body = self._body()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "the body is not JSON"})
            return
        if not self._trusted():
            self._json(403, {"error": "only the panel itself can change the load"})
            return
        try:
            if path == "/api/set":
                self._json(200, self.control.set(body))
            elif path == "/api/configure":
                self._json(200, self.control.configure(body))
            elif path == "/api/idle":
                self._json(200, self.control.idle())
            elif path == "/api/auto":
                self._json(200, self.control.auto_action(body))
            else:
                self._send(404, b"not found", "text/plain")
        except (ValueError, TypeError, KeyError) as e:
            self._json(400, {"error": str(e)})

    def log_message(self, fmt, *args):
        if "/state" not in (args[0] if args else ""):   # the generators read it every 2 s
            sys.stderr.write("stresscontrol: " + (fmt % args) + "\n")


def main():
    Handler.control = Control(os.environ.get("PROMETHEUS_URL") or None, state_file=os.environ.get("STATE_FILE") or None)
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler)

    def autopilot():
        while True:
            time.sleep(2)
            try:
                Handler.control.tick()
            except Exception as e:   # the panel must stay up
                sys.stderr.write(f"stresscontrol: autopilot: {e}\n")
    threading.Thread(target=autopilot, daemon=True).start()
    sys.stderr.write("stresscontrol: ready\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
