"""The emergency button of the lab: kills the load generators at once.

It runs inside the cluster (a Deployment of the monitoring namespace, with the generator image), so it works even
when the `morfeo-lab run` that started the test is gone. `morfeo-lab up` mounts this file from a ConfigMap.

    GET  /kill?now=1   kill now (the red button of the Grafana dashboards: one click)
    GET  /kill         the page of the button: what is running and a button to kill it
    POST /kill         kill now (the button of that page)
    GET  /metrics      morfeo_kill_requested_seconds{run, scenario, by}: when each test was killed (Grafana marks it)
    GET  /healthz      ready

Killing, in this order and without waiting for anything:
  1. the ConfigMap `morfeo-kill` in the generators namespace says who killed what and when: the `morfeo-lab run` that
     follows the test reads it to tell a kill from a crash;
  2. the Jobs of the generators are deleted leaving their pods (orphan): no controller starts a new one;
  3. every generator pod is deleted with a grace period of 0: the pod object goes at once and the kubelet stops
     JMeter within about 2 s (its shortest grace).
Unlike `Stop the test`, no request in progress is waited for, and the results of the test are lost: they live inside
the pods. Only the standard library: the generator image has Python and nothing else is needed.

A kill is a GET with a side effect (one click from Grafana), so it is only done for a browser navigation from the
same site (Grafana on localhost) or typed by hand, never for another website (`Sec-Fetch-Site: cross-site`) or a
browser prefetch or prerender (`Sec-Purpose`/`Purpose`): those get the page that asks first. kind publishes the port
on 127.0.0.1 only.
"""
from __future__ import annotations

import html
import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SA = "/var/run/secrets/kubernetes.io/serviceaccount"
SELECTOR = "app.kubernetes.io/name=morfeo-generator"
MARKER = "morfeo-kill"


class Api:
    """The Kubernetes API with the token of the pod's service account."""

    def __init__(self, host: str | None = None, token: str | None = None, ctx: ssl.SSLContext | None = None):
        self.base = host or f"https://{os.environ['KUBERNETES_SERVICE_HOST']}:{os.environ['KUBERNETES_SERVICE_PORT']}"
        self.token = token if token is not None else open(f"{SA}/token", encoding="utf-8").read().strip()
        self.ctx = ctx or ssl.create_default_context(cafile=f"{SA}/ca.crt")

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self.token}",
                                              "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}


class Killer:
    def __init__(self, api, ns: str, clock=time.time):
        self.api, self.ns, self.clock = api, ns, clock
        self.kills: dict[tuple[str, str, str], float] = {}   # (run, scenario, by) -> when
        self.lock = threading.Lock()

    def running(self) -> list[dict]:
        """The generator pods that are not finished yet."""
        q = urllib.parse.urlencode({"labelSelector": SELECTOR})
        code, body = self.api.call("GET", f"/api/v1/namespaces/{self.ns}/pods?{q}")
        if code != 200:
            raise RuntimeError(f"could not list the generators (HTTP {code}): {body.get('message', '')}")
        return [p for p in body.get("items", [])
                if p.get("status", {}).get("phase") not in ("Succeeded", "Failed")
                and not p["metadata"].get("deletionTimestamp")]

    def kill(self, by: str = "grafana") -> dict:
        t0 = self.clock()
        with self.lock:   # two clicks at once: the second finds nothing left to kill
            pods = self.running()
            if not pods:
                return {"killed": 0, "tests": [], "ms": round((self.clock() - t0) * 1000)}
            labels = [p["metadata"].get("labels", {}) for p in pods]
            tests = sorted({(lb.get("morfeo.io/run", "?"), lb.get("morfeo.io/scenario", "?")) for lb in labels})
            jobs = sorted({lb["job-name"] for lb in labels if lb.get("job-name")})
            self._mark(t0, by, tests, [p["metadata"]["name"] for p in pods])
            with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as ex:
                job_codes = list(ex.map(lambda j: self.api.call(
                    "DELETE", f"/apis/batch/v1/namespaces/{self.ns}/jobs/{j}", {"propagationPolicy": "Orphan"})[0],
                    jobs))
            with ThreadPoolExecutor(max_workers=len(pods)) as ex:
                codes = list(ex.map(lambda p: self.api.call(
                    "DELETE", f"/api/v1/namespaces/{self.ns}/pods/{p['metadata']['name']}",
                    {"gracePeriodSeconds": 0})[0], pods))
            for run, scenario in tests:
                self.kills[(run, scenario, by)] = t0
        failed = sum(1 for c in codes if c not in (200, 202, 404))
        # a Job left behind could start its pods again: say so
        jobs_failed = [j for j, c in zip(jobs, job_codes) if c not in (200, 202, 404)]
        return {"killed": len(pods) - failed, "failed": failed, "jobs_failed": jobs_failed,
                "tests": [list(t) for t in tests], "ms": round((self.clock() - t0) * 1000)}

    def _mark(self, at: float, by: str, tests, pods):
        body = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": MARKER, "namespace": self.ns},
                "data": {"at": f"{at:.3f}", "by": by, "tests": json.dumps(tests), "pods": json.dumps(pods)}}
        code, _ = self.api.call("POST", f"/api/v1/namespaces/{self.ns}/configmaps", body)
        if code == 409:
            self.api.call("PUT", f"/api/v1/namespaces/{self.ns}/configmaps/{MARKER}", body)

    def metrics(self) -> str:
        def esc(v):
            return v.replace("\\", "\\\\").replace('"', '\\"')
        lines = ["# HELP morfeo_kill_requested_seconds When the emergency button killed the generators of a test",
                 "# TYPE morfeo_kill_requested_seconds gauge"]
        with self.lock:
            for (run, scenario, by), at in sorted(self.kills.items()):
                lines.append(f'morfeo_kill_requested_seconds{{run="{esc(run)}",scenario="{esc(scenario)}",'
                             f'by="{esc(by)}"}} {at:.3f}')
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------- pages
STYLE = ("body{margin:0;font:16px system-ui,sans-serif;background:#1a0000;color:#fff;display:flex;min-height:100vh;"
         "align-items:center;justify-content:center}main{max-width:560px;padding:32px;text-align:center}"
         "h1{font-size:26px;margin:0 0 12px}p{opacity:.85;line-height:1.5}"
         ".hz{border:6px solid #ffd600;border-radius:12px;padding:26px}"
         "button{font:700 22px system-ui,sans-serif;padding:18px 34px;border:0;border-radius:10px;background:#d50000;"
         "color:#fff;cursor:pointer;letter-spacing:.04em}button:focus{outline:4px solid #ffd600}"
         "code{background:#000;padding:2px 6px;border-radius:4px}.ok{color:#9ccc65}")


def page(title: str, body: str) -> bytes:
    return (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>{html.escape(title)}</title><style>{STYLE}</style><main class=hz>{body}</main></html>").encode()


def tests_text(tests) -> str:
    return ", ".join(f"<b>{html.escape(s)}</b> (run {html.escape(r)})" for r, s in tests) or "–"


def form_page(killer: Killer) -> bytes:
    try:
        pods = killer.running()
    except RuntimeError as e:
        return page("Kill JMeter", f"<h1>&#9888; Kill JMeter</h1><p>{html.escape(str(e))}</p>")
    if not pods:
        return page("Kill JMeter", "<h1>&#9888; Kill JMeter</h1><p class=ok>No test is running: there is nothing to "
                                   "kill.</p>")
    labels = [p["metadata"].get("labels", {}) for p in pods]
    tests = sorted({(lb.get("morfeo.io/run", "?"), lb.get("morfeo.io/scenario", "?")) for lb in labels})
    return page("Kill JMeter", f"<h1>&#9888; Emergency: kill JMeter</h1><p>Running: {tests_text(tests)}, "
                               f"{len(pods)} generator pod(s).</p><p>Kills them at once: the load stops within about "
                               "2 seconds, requests in progress are cut and <b>the results of this test are lost</b>. "
                               "To stop keeping the results, use <i>Stop the test</i> instead.</p>"
                               "<form method=post action=/kill><button autofocus>KILL JMETER NOW</button></form>")


def done_page(res: dict) -> bytes:
    if not res["killed"] and not res.get("failed"):
        return page("Kill JMeter", "<h1>&#9888; Kill JMeter</h1><p class=ok>No test was running: nothing was "
                                   "killed.</p>")
    extra = (f"<p>{res['failed']} pod(s) could not be deleted: <code>morfeo-lab kill</code> from a terminal.</p>"
             if res.get("failed") else "")
    if res.get("jobs_failed"):
        extra += (f"<p>The job(s) {html.escape(', '.join(res['jobs_failed']))} could not be deleted and may start "
                  "generators again: <code>morfeo-lab kill</code> from a terminal.</p>")
    return page("JMeter killed", f"<h1>&#9888; JMeter killed</h1><p>{res['killed']} generator pod(s) of "
                                 f"{tests_text(res['tests'])} killed in {res['ms']} ms. The load has stopped.</p>"
                                 f"{extra}<p>The results of this test are lost; the terminal that ran it says so and "
                                 "skips the scenarios left.</p>")


class Handler(BaseHTTPRequestHandler):
    killer: Killer

    def _send(self, code: int, body: bytes, ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _trusted(self) -> bool:
        """A navigation by the user: from the same site (the button in Grafana on localhost), typed by hand, or a tool
        without these headers (curl). Never another website or a prefetch."""
        purpose = (self.headers.get("Sec-Purpose") or self.headers.get("Purpose") or "").lower()
        if "prefetch" in purpose or "prerender" in purpose:
            return False
        return (self.headers.get("Sec-Fetch-Site") or "none").lower() in ("same-origin", "same-site", "none")

    def _kill(self):
        if not self._trusted():   # the page that asks first: its own button is same-origin
            self._send(200, form_page(self.killer))
            return
        try:
            self._send(200, done_page(self.killer.kill("grafana")))
        except Exception as e:   # the page must say it, never hang
            self._send(500, page("Kill JMeter", f"<h1>&#9888; Could not kill</h1><p>{html.escape(str(e))}</p>"
                                                "<p>From a terminal: <code>morfeo-lab kill</code></p>"))

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/healthz":
            self._send(200, b"ok", "text/plain")
        elif url.path == "/metrics":
            self._send(200, self.killer.metrics().encode(), "text/plain; version=0.0.4")
        elif url.path in ("/", "/kill"):
            if urllib.parse.parse_qs(url.query).get("now") == ["1"]:
                self._kill()
            else:
                self._send(200, form_page(self.killer))
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        length = max(0, min(int(self.headers.get("Content-Length") or 0), 4096))
        self.rfile.read(length)   # read the form before answering: an unread body resets the connection
        if urllib.parse.urlsplit(self.path).path == "/kill":
            self._kill()
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, fmt, *args):
        sys.stderr.write("killswitch: " + (fmt % args) + "\n")


def main():
    Handler.killer = Killer(Api(), os.environ["MORFEO_GENERATORS_NS"])
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler)
    sys.stderr.write("killswitch: ready\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
