"""Stopping a running test, by hand or by itself, and remembering why.

Every way of stopping ends in the same place: a `/work/.stop` file in each generator pod with the reason as one line
of JSON. The entry point of the pod turns it into a clean JMeter shutdown (the requests in progress finish and the
results are kept) and the exporter publishes it, so Grafana marks the moment on its charts.

  Ctrl+C          in the terminal that runs `morfeo-lab run`
  terminal        `morfeo-lab stop` from any other terminal (writes the file in the pods directly)
  grafana         the stop page http://localhost:<cluster.ports.stop>/stop, linked from the Grafana dashboard;
                  served by `morfeo-lab run` while it runs
  autostop        more than `autostop.server_error_pct` % of the requests of the last `autostop.window` are server
                  errors, and at least `autostop.min_errors` of them
  time_limit      the scenario reached generators.max_duration
"""
from __future__ import annotations

import html
import json
import socket
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import container
from ..units import num, parse_duration

BY_TEXT = {"autostop": "stopped automatically", "terminal": "stopped with morfeo-lab stop",
           "grafana": "stopped from the stop page (Grafana)", "ctrl_c": "stopped with Ctrl+C",
           "time_limit": "stopped at the lab time limit", "stress": "stopped by the automatic staircase",
           "lab_error": "stopped because the lab could not follow it"}
BY_HAND = ("ctrl_c", "terminal", "grafana")   # a person stopped it: the rest of the run is skipped too


@dataclass
class StopRequest:
    by: str                                # autostop | terminal | grafana | ctrl_c | time_limit | stress | lab_error
    reason: str                            # one sentence a person reads
    at: float = field(default_factory=time.time)
    endpoint: str | None = None            # autostop: the endpoint with most server errors in the window
    code: str | None = None                # ... and its most frequent code
    window: dict | None = None             # autostop: the figures of the window that triggered it

    def payload(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def parse(cls, text: str | None, default_by: str = "terminal") -> StopRequest | None:
        """The request a pod holds. A bare `.stop` (an older lab, or `touch` by hand) still counts as a stop."""
        if text is None:
            return None
        try:
            d = json.loads(text)
        except ValueError:
            d = {}
        if not isinstance(d, dict):
            d = {}
        return cls(by=str(d.get("by") or default_by), reason=str(d.get("reason") or "Stop requested"),
                   at=float(d.get("at") or time.time()), endpoint=d.get("endpoint"), code=d.get("code"),
                   window=d.get("window"))


# ====================================================================== stopping by itself
class AutoStop:
    """Watches the totals of the exporters (see generators.parse_exporter) and asks for a stop when the share of server
    errors in the last `window` seconds passes the limit. Only the load stage counts: a failed setUp has its own
    criterion."""

    def __init__(self, cfg: dict):
        self.window = parse_duration(cfg["window"])
        self.limit = float(cfg["server_error_pct"]) / 100.0
        self.min_errors = int(cfg["min_errors"])
        self.samples: deque[tuple[float, dict]] = deque()

    def describe(self) -> str:
        return (f"more than {num(self.limit * 100, 2, '%')} server errors in {num(self.window)} s "
                f"(at least {self.min_errors})")

    def check(self, totals: dict, now: float) -> StopRequest | None:
        self.samples.append((now, totals))
        # keep the newest sample that is at least `window` old, and nothing older
        while len(self.samples) > 2 and now - self.samples[1][0] >= self.window:
            self.samples.popleft()
        t_old, old = self.samples[0]
        span = now - t_old
        if span < self.window * 0.9:   # the generators are polled every ~5 s: allow some jitter
            return None
        req, fail = totals["req"] - old["req"], totals["fail"] - old["fail"]
        if req <= 0 or fail < max(1, self.min_errors) or fail / req <= self.limit:
            return None
        by = {k: v - old["fail_by"].get(k, 0.0) for k, v in totals["fail_by"].items()}
        (endpoint, code), worst = max(by.items(), key=lambda kv: kv[1]) if by else (("?", "?"), 0.0)
        code_text = code if len(code) <= 40 else code[:39] + "…"
        reason = (f"Server errors were {num(fail / req * 100, 1, '%')} of the requests of the last {num(span)} s "
                  f"({int(fail)} of {int(req)}); most of them in {endpoint} ({code_text}, {int(worst)})")
        return StopRequest("autostop", reason, at=now, endpoint=endpoint, code=code,
                           window={"seconds": round(span, 1), "requests": int(req), "server_errors": int(fail),
                                   "server_error_rate": round(fail / req, 6), "limit": self.limit,
                                   "by_endpoint": [{"endpoint": e, "code": c, "count": int(n)}
                                                   for (e, c), n in sorted(by.items(), key=lambda kv: -kv[1]) if n > 0]})


# ====================================================================== the stop page
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Stop the test · MORFEO lab</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 0; padding: 40px 16px; background: #f4f5f7; color: #181b1a; }}
main {{ max-width: 560px; margin: 0 auto; background: #fff; border-radius: 8px; padding: 28px; }}
h1 {{ font-size: 22px; margin: 0 0 8px; }} p {{ line-height: 1.5; }} .muted {{ color: #6b6f73; }}
button {{ font-size: 18px; font-weight: 600; padding: 14px 28px; border: 0; border-radius: 6px;
         background: #c62828; color: #fff; cursor: pointer; }}
button:hover {{ background: #a91f1f; }}
@media (prefers-color-scheme: dark) {{ body {{ background: #111315; color: #e8eaed; }} main {{ background: #1c1f22; }}
  .muted {{ color: #9aa0a6; }} }}
</style></head><body><main>{body}</main></body></html>"""


class _OwnPortServer(ThreadingHTTPServer):
    """A port in use must fail the bind. On Windows SO_REUSEADDR lets a second socket take a port that is in use, so
    there the port is taken exclusively instead; elsewhere SO_REUSEADDR only allows reusing it right after a run."""
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")
    allow_reuse_port = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class StopServer:
    """http://localhost:<port>/stop while `morfeo-lab run` runs: GET shows what is running and a button, POST asks for
    the stop. It listens on 127.0.0.1 only (inside the MORFEO image, on the container, whose port the launcher
    publishes on 127.0.0.1 of the machine only). GET never stops anything, so a link preview cannot stop a test, and a
    POST from another web page (another Origin) is refused."""

    def __init__(self, port: int):
        self.port = port
        self.lock = threading.Lock()
        self.scenario: str | None = None
        self.requested: StopRequest | None = None
        self.httpd: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}/stop"

    def start(self) -> bool:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/status"):
                    with server.lock:
                        body = json.dumps({"running": server.scenario is not None, "scenario": server.scenario,
                                           "stop_requested": server.requested is not None}).encode()
                    self._send(200, body, "application/json")
                elif self.path.startswith("/stop") or self.path == "/":
                    self._send(200, server.page().encode(), "text/html; charset=utf-8")
                else:
                    self._send(404, b"not found", "text/plain")

            def do_POST(self):
                if not self.path.startswith("/stop"):
                    self._send(404, b"not found", "text/plain")
                    return
                # read the form before any answer: closing the connection with the body unread resets it on
                # Windows, and the browser would show a connection error instead of the answer
                try:
                    length = max(0, min(int(self.headers.get("Content-Length") or 0), 4096))
                except ValueError:
                    length = 0
                form = self.rfile.read(length).decode(errors="replace")
                if not server.same_origin(self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site")):
                    self._send(403, b"the stop request must come from the stop page itself", "text/plain")
                    return
                if "confirm=1" not in form:
                    self._send(400, b"missing confirm=1", "text/plain")
                    return
                server.request("grafana", "Stopped by hand from the stop page (Grafana)")
                self._send(200, server.page().encode(), "text/html; charset=utf-8")

            def _send(self, code: int, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        try:
            self.httpd = _OwnPortServer((container.listen_address(), self.port), Handler)
        except OSError:
            return False
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return True

    def close(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def same_origin(self, origin: str | None, fetch_site: str | None) -> bool:
        """A browser sends Origin with every POST: only the stop page itself may stop the test, not another web page
        open on this machine. Without Origin the request does not come from a page (curl, a script): allowed."""
        if fetch_site and fetch_site not in ("same-origin", "none"):
            return False
        if not origin:
            return True
        return origin.rstrip("/") in (f"http://localhost:{self.port}", f"http://127.0.0.1:{self.port}")

    # -------------------------------------------------------------- state
    def running(self, scenario: str | None):
        """The scenario that is running now (None between scenarios and at the end)."""
        with self.lock:
            self.scenario, self.requested = scenario, None

    def request(self, by: str, reason: str) -> bool:
        """Ask the running scenario to stop; False when no scenario is running yet (the caller may try again)."""
        with self.lock:
            if self.scenario is None:
                return False
            if self.requested is None:
                self.requested = StopRequest(by, reason)
            return True

    def take(self) -> StopRequest | None:
        with self.lock:
            return self.requested

    def page(self) -> str:
        with self.lock:
            scenario, req = self.scenario, self.requested
        e = html.escape
        if scenario is None:
            body = ("<h1>No test is running</h1><p class=\"muted\">This page stops the test that "
                    "<code>morfeo-lab run</code> is running on this machine. Nothing is running right now.</p>")
        elif req is not None:
            when = datetime.fromtimestamp(req.at).strftime("%H:%M:%S")
            body = (f"<h1>Stop requested at {when}</h1><p>Scenario <b>{e(scenario)}</b>. The load generators finish "
                    "the requests in progress and stop; the results so far are kept and analysed.</p>"
                    "<p class=\"muted\">You can close this tab. The moment of the stop is marked in Grafana.</p>")
        else:
            body = (f"<h1>Stop the test</h1><p>Running now: <b>{e(scenario)}</b></p>"
                    "<p class=\"muted\">The generators stop at once after the requests in progress. The results so "
                    "far are kept, and the report shows the first server error and the endpoints that failed.</p>"
                    "<form method=\"post\" action=\"/stop\"><input type=\"hidden\" name=\"confirm\" value=\"1\">"
                    "<button type=\"submit\">Stop the test now</button></form>")
        return PAGE.format(body=body)
