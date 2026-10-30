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
    GET  /metrics          morfeo_stress_multiplier{run, scenario, endpoint}: Grafana draws the changes
    GET  /healthz          ready

The multipliers are relative to the normal traffic of the logs (x1). The global one moves the sessions that follow the
Markov chain, so the share of every endpoint stays the one of the logs; the one of an endpoint adds users that only
call that endpoint, at the pace the logs give after it. A slider change is a POST of the panel's own page; another
website (`Sec-Fetch-Site: cross-site`) cannot move them, and kind publishes the port on 127.0.0.1 only. Only the
standard library: the generator image has Python and nothing else is needed.

The state is saved to a file (STATE_FILE, an emptyDir) after every change and read back on start: if the container
restarts during a test, the load and the history go on where they were.
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_MULTIPLIER = 1_000_000
FAILURES = 'result=~"server_5xx|network|assertion"'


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
        self._load()

    def _load(self):
        if not self.state_file or not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.config, self.running = saved.get("config"), bool(saved.get("running"))
            self.global_mult = float(saved.get("global", 0.0))
            self.endpoints = {int(k): float(v) for k, v in (saved.get("endpoints") or {}).items()}
            self.version, self.changes = int(saved.get("version", 0)), list(saved.get("changes") or [])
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
                           "changes": self.changes}, fh)
            os.replace(tmp, self.state_file)
        except OSError as e:   # the change is applied anyway; only a restart would lose it
            sys.stderr.write(f"stresscontrol: could not save the state ({e})\n")

    # ---------------------------------------------------------------- the lab
    def configure(self, cfg: dict) -> dict:
        vivo = cfg.get("vivo") or {}
        if not isinstance(vivo.get("dedicadas"), list) or "sesiones_s" not in vivo:
            raise ValueError("the plan has no live section (morfeo jmeter --mode live)")
        with self.lock:
            self.config = cfg
            self.global_mult = _mult(cfg.get("global", 1.0))
            self.endpoints = {int(k): _mult(v) for k, v in (cfg.get("endpoints") or {}).items()}
            self.running = True
            self.changes = list(cfg.get("changes") or [])   # the lab restoring a panel that lost its state
            self._changed("lab")
            return self._state()

    def idle(self) -> dict:
        with self.lock:
            self.running = False
            self.global_mult, self.endpoints = 0.0, {}
            self._changed("lab")
            return self._state()

    # ---------------------------------------------------------------- the panel
    def set(self, body: dict) -> dict:
        with self.lock:
            if not self.running:
                raise ValueError("no stress test is running")
            n = len(self.config["vivo"]["dedicadas"])
            if "global" in body:
                self.global_mult = _mult(body["global"])
            for k, v in (body.get("endpoints") or {}).items():
                i = int(k)
                if not 0 <= i < n:
                    raise ValueError(f"there is no endpoint {i}")
                self.endpoints[i] = _mult(v)
            self._changed("panel")
            return self._state()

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
        if not cfg:
            return {**st, "configured": False}
        vivo = cfg["vivo"]
        g = st["global"]
        ep = {int(k): v for k, v in st["endpoints"].items()}
        rows, users = [], vivo["sesiones_s"] * g * vivo.get("sesion_s", 0.0)
        for d in vivo["dedicadas"]:
            m = ep.get(d["estado"], 0.0)
            users += d["sesiones_s"] * m * d.get("sesion_s", 0.0)
            rows.append({"index": d["estado"], "name": d["nombre"], "x1_rps": d["rps_x1"], "multiplier": m,
                         "requested_rps": d["rps_x1"] * (g + m), "dedicated_rps": d["rps_x1"] * m})
        live = self._live(cfg.get("run"), cfg.get("scenario")) if st["running"] else {}
        for r in rows:
            r.update(live.get("endpoints", {}).get(r["name"], {}))
        active = math.ceil(vivo["clientes"] * g) if g else 0
        threads = cfg.get("threads")
        return {**st, "configured": True, "run": cfg.get("run"), "scenario": cfg.get("scenario"),
                "mode": cfg.get("mode"), "x1": {"sessions_h": vivo["sesiones_h_x1"], "rps": vivo["rps_x1"],
                                                 "clients_h": vivo["clientes"], "hours": vivo.get("horas")},
                "sessions_rps": vivo["rps_x1"] * g, "requested_users": users,
                "accounts": {"active": active, "pool": vivo["pool"], "reused": active > vivo["pool"]},
                "threads": threads, "generator_limit": bool(threads and users > threads * 0.9),
                "endpoints": rows, "live": live.get("total", {}), "changes": changes}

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
        }
        per: dict[str, dict] = {}
        for key, expr in q.items():
            for row in self._query(expr):
                per.setdefault(row["metric"].get("endpoint", "?"), {})[key] = _value(row)
        total = {"rps": sum(v.get("rps") or 0 for v in per.values()),
                 "fail_rps": sum(v.get("fail_rps") or 0 for v in per.values()),
                 "c4xx_rps": sum(v.get("c4xx_rps") or 0 for v in per.values())}
        users = self._query(f'sum(morfeo_active_threads{{run="{run}",scenario="{scenario}"}})')
        total["users"] = _value(users[0]) if users else None
        for v in (*per.values(), total):
            rps = v.get("rps") or 0
            v["fail_pct"] = 100 * (v.get("fail_rps") or 0) / rps if rps else None
            v["c4xx_pct"] = 100 * (v.get("c4xx_rps") or 0) / rps if rps else None
        return {"endpoints": per, "total": total}

    def _query(self, expr: str) -> list[dict]:
        url = f"{self.prometheus}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return json.loads(r.read()).get("data", {}).get("result", [])
        except Exception:   # the panel goes on without live figures
            return []

    def metrics(self) -> str:
        with self.lock:
            cfg, st = self.config, self._state()
        lines = ["# HELP morfeo_stress_multiplier Multiplier of the normal traffic set on the stress control panel",
                 "# TYPE morfeo_stress_multiplier gauge"]
        if cfg and st["running"]:
            labels = f'run="{_esc(cfg.get("run", "?"))}",scenario="{_esc(cfg.get("scenario", "?"))}"'
            lines.append(f'morfeo_stress_multiplier{{{labels},endpoint="(sessions)"}} {st["global"]}')
            for d in cfg["vivo"]["dedicadas"]:
                m = st["endpoints"].get(str(d["estado"]), 0.0)
                lines.append(f'morfeo_stress_multiplier{{{labels},endpoint="{_esc(d["nombre"])}"}} {m}')
        return "\n".join(lines) + "\n"


def _mult(v) -> float:
    x = float(v)
    if not math.isfinite(x) or x < 0:
        raise ValueError("a multiplier is a number of 0 or more")
    return min(x, MAX_MULTIPLIER)


def _value(row: dict) -> float | None:
    try:
        x = float(row["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------------------------------------- the page
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Stress control</title>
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
.off{opacity:.5}
</style>
<h1>Stress control</h1>
<p class="sub" id="sub">Waiting for the lab…</p>
<div class="bar" id="tiles"></div>
<div id="notes"></div>
<div class="card" id="globalCard">
  <h2>All traffic, with the share of the logs (Markov sessions)</h2>
  <div class="ctl"><div><input type="range" id="g" min="0" max="1000" step="1" aria-label="Global multiplier">
  <div class="scale" id="gscale"></div></div>
  <input type="number" id="gn" min="0" step="any" aria-label="Global multiplier, any value"></div>
  <p class="muted" id="gtext" style="margin:6px 0 0"></p>
</div>
<div class="card"><h2>Force one endpoint (users that only call it, on top of the sessions)</h2>
<div class="tbl"><table><thead><tr><th>Endpoint</th><th>Extra load (x of its normal traffic)</th>
<th>Normal (x1)</th><th>Requested</th><th>Actual</th><th>p95</th><th>Server errors</th><th>4xx</th></tr></thead>
<tbody id="rows"></tbody></table></div></div>
<script>
"use strict";
let lo=-1, hi=2, status=null, sending={}, editing=null;
const $=id=>document.getElementById(id);
function toPos(m){if(!(m>0))return 0;const l=Math.log10(m);return Math.max(1,Math.min(1000,Math.round((l-lo)/(hi-lo)*1000)))}
function toMult(p){return p<=0?0:+Math.pow(10,lo+(p/1000)*(hi-lo)).toPrecision(3)}
function grow(m){while(m>Math.pow(10,hi)*0.999){hi+=1}}
function fmt(x,d=2){if(x===null||x===undefined||!isFinite(x))return "–";return x>=1000?Math.round(x).toLocaleString("en"):(+x).toFixed(d)}
function pct(x){return x===null||x===undefined?"–":fmt(x,2)+" %"}
function cls(x,a,b){return x===null||x===undefined?"muted":x>=b?"bad":x>=a?"warn":"ok"}
// each label where its value is on the slider (logarithmic): "x1" is not in the middle
function scale(){$("gscale").innerHTML=[["off",0],["x1",toPos(1)/10],["x"+Math.pow(10,hi).toLocaleString("en"),100]]
  .map(t=>'<span style="left:'+t[1]+'%">'+t[0]+"</span>").join("")}
async function send(body,key){sending[key]=true;
  try{const r=await fetch("/api/set",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(r.ok){status=Object.assign(status||{},await r.json())}}catch(e){} finally{setTimeout(()=>{sending[key]=false},600)}}
let timers={};function later(key,fn){clearTimeout(timers[key]);timers[key]=setTimeout(fn,250)}
function setGlobal(m){grow(m);scale();$("g").value=toPos(m);$("gn").value=m;later("g",()=>send({global:m},"g"))}
$("g").addEventListener("input",e=>{const m=toMult(+e.target.value);if(+e.target.value>=1000)hi+=1;setGlobal(m)});
$("gn").addEventListener("change",e=>setGlobal(Math.max(0,+e.target.value||0)));
function setEp(i,m){grow(m);const s=$("s"+i),n=$("n"+i);s.value=toPos(m);n.value=m;
  later("e"+i,()=>send({endpoints:{[i]:m}},"e"+i))}
function render(){const s=status;if(!s)return;
  if(!s.configured||!s.running){$("sub").textContent=s.configured?"The stress test has ended. Start another one with morfeo-lab stress.":
    "No stress test is running. Start one with: morfeo-lab stress <plan.jmx>";
    document.body.classList.add("off");if(!s.configured)return}else{document.body.classList.remove("off")}
  if(s.running)$("sub").textContent="Run "+s.run+" · "+s.scenario+" · x1 = normal traffic of the logs: "+fmt(s.x1.sessions_h,1)+
    " sessions/h, "+fmt(s.x1.rps,4)+" req/s, "+s.x1.clients_h+" clients/h";
  const L=s.live||{};
  $("tiles").innerHTML=[["Requested req/s",fmt(s.endpoints.reduce((a,r)=>a+r.requested_rps,0))],
    ["Actual req/s",fmt(L.rps)],["Users (requested)",fmt(s.requested_users,0)],
    ["Generator threads",s.threads?fmt(s.threads,0):"–"],
    ["Server errors",'<span class="'+cls(L.fail_pct,1,5)+'">'+pct(L.fail_pct)+"</span>"],
    ["4xx",'<span class="'+cls(L.c4xx_pct,20,50)+'">'+pct(L.c4xx_pct)+"</span>"],
    ["Active accounts",fmt(s.accounts.active,0)+" / "+fmt(s.accounts.pool,0)]]
    .map(t=>'<div class="tile"><b>'+t[1]+"</b><span>"+t[0]+"</span></div>").join("");
  const notes=[];if(s.generator_limit)notes.push("The users requested are close to the threads of the generators ("+s.threads+
    "): above that the generators, not the server, set the limit. Use more --generators.");
  if(s.accounts.reused)notes.push("More active clients than accounts: accounts are being reused (raise --pool-size of morfeo jmeter).");
  $("notes").innerHTML=notes.map(n=>'<div class="note">'+n+"</div>").join("");
  if(!sending.g&&document.activeElement!==$("gn")&&document.activeElement!==$("g")){grow(s.global);scale();$("g").value=toPos(s.global);$("gn").value=s.global}
  $("gtext").textContent="x"+fmt(s.global,2)+" of the normal traffic: "+fmt(s.sessions_rps)+" req/s in sessions that follow the logs";
  const tb=$("rows");if(tb.children.length!==s.endpoints.length){tb.innerHTML=s.endpoints.map(r=>
    "<tr><td class=name>"+r.name.replace(/</g,"&lt;")+"</td><td><div class=ctl><input type=range min=0 max=1000 id=s"+r.index+
    " aria-label='Multiplier'><input type=number min=0 step=any id=n"+r.index+"></div></td><td id=x"+r.index+
    "></td><td id=q"+r.index+"></td><td id=a"+r.index+"></td><td id=p"+r.index+"></td><td id=f"+r.index+"></td><td id=c"+r.index+"></td></tr>").join("");
    s.endpoints.forEach(r=>{$("s"+r.index).addEventListener("input",e=>{if(+e.target.value>=1000)hi+=1;setEp(r.index,toMult(+e.target.value))});
      $("n"+r.index).addEventListener("change",e=>setEp(r.index,Math.max(0,+e.target.value||0)))})}
  s.endpoints.forEach(r=>{const i=r.index;
    if(!sending["e"+i]&&document.activeElement!==$("n"+i)&&document.activeElement!==$("s"+i)){grow(r.multiplier);$("s"+i).value=toPos(r.multiplier);$("n"+i).value=r.multiplier}
    $("x"+i).textContent=fmt(r.x1_rps,4)+" req/s";$("q"+i).textContent=fmt(r.requested_rps)+" req/s";
    $("a"+i).textContent=fmt(r.rps)+" req/s";$("p"+i).innerHTML=r.p95_s==null?"–":fmt(r.p95_s*1000,0)+" ms";
    $("f"+i).innerHTML='<span class="'+cls(r.fail_pct,1,5)+'">'+pct(r.fail_pct)+"</span>";
    $("c"+i).innerHTML='<span class="'+cls(r.c4xx_pct,20,50)+'">'+pct(r.c4xx_pct)+"</span>"});scale()}
async function poll(){try{const r=await fetch("/api/status",{cache:"no-store"});status=await r.json();render()}catch(e){}
  setTimeout(poll,2000)}
scale();poll();
</script></html>"""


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
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")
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
    sys.stderr.write("stresscontrol: ready\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
