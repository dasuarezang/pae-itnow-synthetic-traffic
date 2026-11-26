"""The Grafana dashboards of the lab, built in code (nothing generated is kept in the repository).

Two views of the same test, linked to each other at the top like tabs (the run, scenario, endpoint and time range
travel with the link), both with the two buttons of a running test at the top: 'Stop the test' (amber, the
results are kept) and 'KILL JMETER' (red, the emergency one: kills the generators at once, the results are lost):
  * Server: how the application answers (responses, response times, errors, endpoints) and what it spends (CPU,
    memory, Tomcat threads, database connections, JVM heap, database transactions);
  * JMeter: the load the generators are injecting right now (virtual users and requests per second, requested and
    actual, what is sent to each endpoint, the setUp apart from the load, connection times) and the generators
    themselves.

Conventions:
  * one colour per meaning: successful = green, 4xx = blue, 5xx = red, no response = purple, failed assertion =
    orange;
  * a short dashboard for now: load, mean response time, errors, endpoints, the CPU and memory of the
    application and the load generators (collapsed). Percentiles, JVM, pools and database panels were left out
    on purpose; the run report still has the percentiles and every criterion;
  * limits and objectives are red dashed lines; the requested load is a dashed line in the colour of what it requests;
  * the 'now' figures are instant queries that only return a value while a scenario runs; the 'time range' figures
    summarise whatever the time picker selects (a live window or a past run);
  * only the load stage of a plan is drawn: the requests of its setUp (for example creating a pool of users) have
    their own stage label and never mix with the measured load;
  * scenario periods and alerts are drawn on the timeline at the top. Region annotations are not used for them:
    Grafana splits them into separate marks on wide time ranges;
  * two marks on every chart: the first server error of a scenario (its endpoint and code) and the moment it was
    asked to stop (who and why), and a red one when the emergency button killed it. 'Stop the test' opens the stop
    page `morfeo-lab run` serves; 'KILL JMETER' kills with one click through the emergency button in the cluster.
"""
from __future__ import annotations

import json

from . import brand
from .units import parse_cpu, parse_memory

DS = {"type": "prometheus", "uid": "morfeo-prom"}
S = 'run=~"$run",scenario=~"$scenario"'                  # selected runs and scenarios
# The users the test asks for now: in a stress test, those set on its control panel (sessions and dedicated users);
# otherwise those of the plan
REQUESTED_USERS = (f"(sum(max by (endpoint) (morfeo_stress_multiplier{{{S}}})) "
                   f"or sum(morfeo_planned_users{{{S}}}))")
E = f'{S},stage="main",endpoint=~"$endpoint"'          # ... of the load stage, and endpoints
FAIL = 'result=~"server_5xx|network|assertion"'
CAD = "1m"                  # cAdvisor samples every 10-15 s: rate window for container metrics
NOW = "30s"                 # window of the "now" figures
RANGE = "$__range"
RUNNING = f"max(morfeo_generator_state{{{S}}}) == 1"
ALERTS = 'ALERTS{alertstate="firing",alertname=~"Morfeo.*"}'

SERVER = ("morfeo-load-tests", "load-tests", "Server")       # uid, file name and URL slug, view name
JMETER = ("morfeo-jmeter", "injected-load", "JMeter")

C_OK, C_4XX, C_5XX, C_NET, C_ASSERT = "green", "blue", "red", "purple", "orange"
C_LIMIT = "red"
C_USED, C_MEM = "blue", "purple"


# ------------------------------------------------------------------ queries
def rate_req(sel=E, extra="", window="$__rate_interval"):
    return f"sum(rate(morfeo_requests_total{{{sel}{extra}}}[{window}]))"


def mean_time(by="", window="$__rate_interval"):
    grp = f" by ({by})" if by else ""
    return (f"sum{grp} (rate(morfeo_response_time_seconds_sum{{{E}}}[{window}])) / "
            f"clamp_min(sum{grp} (rate(morfeo_response_time_seconds_count{{{E}}}[{window}])), 1e-9)")


def ratio(num_sel, den_sel=E, window="$__rate_interval", fn="rate", by=""):
    grp = f" by ({by})" if by else ""
    den = f"sum{grp} ({fn}(morfeo_requests_total{{{den_sel}}}[{window}]))"
    return f"(sum{grp} ({fn}(morfeo_requests_total{{{num_sel}}}[{window}])) or {den} * 0) / clamp_min({den}, 1e-9)"


def running(expr):
    """Only while a selected scenario is running: otherwise no value."""
    return f"({expr}) and on() ({RUNNING})"


# ------------------------------------------------------------------ panel builders
class Layout:
    def __init__(self):
        self.y, self.panels, self.next_id = 0, [], 1
        self._row = None

    def _id(self):
        self.next_id += 1
        return self.next_id - 1

    def row(self, title, collapsed=False):
        if self._row and self._row["collapsed"]:   # a collapsed row takes one line of the grid
            self.y = self._row["gridPos"]["y"] + 1
        self._row = {"type": "row", "id": self._id(), "title": title, "collapsed": collapsed,
                     "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}, "panels": []}
        self.panels.append(self._row)
        self.y += 1

    def line(self, panels, h):
        """Panels side by side; their widths add up to 24."""
        assert sum(p["_w"] for p in panels) == 24, [p["title"] for p in panels]
        x = 0
        for p in panels:
            p["id"] = self._id()
            p["gridPos"] = {"h": h, "w": p.pop("_w"), "x": x, "y": self.y}
            x += p["gridPos"]["w"]
            # panels of a collapsed row live inside the row
            (self._row["panels"] if self._row and self._row["collapsed"] else self.panels).append(p)
        self.y += h


def target(expr, legend="", ref="A", instant=False, fmt=None):
    t = {"datasource": DS, "expr": expr, "refId": ref, "legendFormat": legend or "__auto",
         "range": not instant, "instant": instant}
    if fmt:
        t["format"] = fmt
    return t


def thresholds(*steps):
    """thresholds("green", (0.01, "orange"), (0.05, "red"))"""
    return [{"color": steps[0], "value": None}] + [{"color": c, "value": v} for v, c in steps[1:]]


def stat(title, expr, unit, w=4, decimals=None, steps=None, color="text", no_value="–"):
    """Single value (instant query). `steps` colours the value by thresholds."""
    fc = {"defaults": {"unit": unit, "noValue": no_value,
                       "color": {"mode": "thresholds"} if steps else {"mode": "fixed", "fixedColor": color},
                       "thresholds": {"mode": "absolute", "steps": steps or thresholds(color)}},
          "overrides": []}
    if decimals is not None:
        fc["defaults"]["decimals"] = decimals
    return {"_w": w, "type": "stat", "title": title, "datasource": DS,
            "targets": [target(expr, instant=True)], "fieldConfig": fc,
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": "value", "graphMode": "none", "justifyMode": "center",
                        "textMode": "value", "wideLayout": True, "showPercentChange": False,
                        "orientation": "auto"}}


def by_name(name, *props):
    return {"matcher": {"id": "byName", "options": name}, "properties": list(props)}


def prop(pid, value):
    return {"id": pid, "value": value}


def fixed(color):
    return prop("color", {"mode": "fixed", "fixedColor": color})


def colored(name, color, *extra):
    return by_name(name, fixed(color), *extra)


def dashed(name, color=C_LIMIT):
    return by_name(name, fixed(color), prop("custom.lineStyle", {"fill": "dash", "dash": [10, 6]}),
                   prop("custom.fillOpacity", 0), prop("custom.lineWidth", 2),
                   prop("custom.lineInterpolation", "stepAfter"))


def legend_only(name):
    """In the legend (with its value) but not drawn, so it does not stretch the axis."""
    return by_name(name, prop("custom.hideFrom", {"legend": False, "tooltip": False, "viz": True}),
                   prop("custom.stacking", {"mode": "none", "group": "limit"}), fixed(C_LIMIT))


def right_axis(name, unit, label=""):
    return by_name(name, prop("custom.axisPlacement", "right"), prop("unit", unit),
                   *([prop("custom.axisLabel", label)] if label else []))


def ts(title, targets, unit, w=12, overrides=None, stack=False, legend_calcs=None, decimals=None,
       axis_label="", soft_max=None, no_value=None, fill=10, threshold_line=None, percent_stack=False):
    """Time series. Legends with `legend_calcs` become a table (mean / max / last...)."""
    custom = {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 60 if stack else fill,
              "gradientMode": "none" if stack else "opacity", "showPoints": "never",
              "spanNulls": 60000,   # joins irregular samples (< 1 min apart); separate runs stay apart
              "lineInterpolation": "linear" if stack else "smooth",
              "stacking": {"mode": ("percent" if percent_stack else "normal") if stack else "none", "group": "A"},
              "axisSoftMin": 0, "axisLabel": axis_label, "axisBorderShow": False, "axisCenteredZero": False,
              "barAlignment": 0, "insertNulls": False, "pointSize": 4,
              "hideFrom": {"legend": False, "tooltip": False, "viz": False},
              "scaleDistribution": {"type": "linear"}, "thresholdsStyle": {"mode": "off"}}
    if stack:
        custom["lineWidth"] = 1
    if soft_max is not None:   # an all-zero percentage would otherwise get a 0-10000 % axis
        custom["axisSoftMax"] = soft_max
    defaults = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic"},
                "thresholds": {"mode": "absolute", "steps": thresholds("transparent")}}
    if threshold_line is not None:
        custom["thresholdsStyle"] = {"mode": "dashed"}
        defaults["thresholds"]["steps"] = thresholds("transparent", (threshold_line, C_LIMIT))
    if decimals is not None:
        defaults["decimals"] = decimals
    if no_value:
        defaults["noValue"] = no_value
    legend = ({"displayMode": "table", "placement": "bottom", "calcs": legend_calcs, "showLegend": True}
              if legend_calcs else {"displayMode": "list", "placement": "bottom", "showLegend": True, "calcs": []})
    return {"_w": w, "type": "timeseries", "title": title, "datasource": DS, "targets": targets,
            "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
            "options": {"legend": legend, "tooltip": {"mode": "multi", "sort": "desc"}}}


def timeline(w=24):
    """Scenario periods and firing alerts, one row each."""
    def rows(prefix, color, text):
        return {"matcher": {"id": "byRegexp", "options": f"^{prefix}.*"},
                "properties": [prop("mappings", [{"type": "value",
                                                  "options": {"1": {"text": text, "color": color, "index": 0}}}]),
                               fixed(color)]}
    sub = "[$__interval:]"
    return {
        "_w": w, "type": "state-timeline", "title": "Timeline", "datasource": DS,
        "targets": [
            target(f"max by (scenario) (max_over_time((morfeo_generator_state{{{S}}} == 1){sub}))", "{{scenario}}", "A"),
            target(f"max by (alertname) (max_over_time({ALERTS}{sub}))", "alert · {{alertname}}", "C"),
        ],
        "fieldConfig": {
            "defaults": {"custom": {"fillOpacity": 85, "lineWidth": 0, "insertNulls": False, "spanNulls": False,
                                    "hideFrom": {"legend": False, "tooltip": False, "viz": False}},
                         # the state timeline paints with the threshold colour, not the mapping's: a transparent
                         # base drew the running scenario as a black bar
                         "color": {"mode": "thresholds"},
                         "thresholds": {"mode": "absolute", "steps": thresholds(C_OK)},
                         "mappings": [{"type": "value",
                                       "options": {"1": {"text": "running", "color": C_OK, "index": 0}}}],
                         "noValue": "No test in this time range"},
            "overrides": [rows("alert · ", C_5XX, "firing")]},
        "options": {"mergeValues": True, "showValue": "never", "alignValue": "left", "rowHeight": 0.8,
                    "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom"},
                    "tooltip": {"mode": "single", "sort": "none"}},
    }


# ------------------------------------------------------------------ the dashboard
STOP_COLOR, KILL_COLOR, HAZARD = "#f9a825", "#d50000", "#ffd600"
STRESS_COLOR = "#2f7fe0"


def controls_panel(stop_url: str, kill_url: str, stress_url: str = "http://localhost:7073/"):
    """The MORFEO logo and the buttons of a running test, side by side and impossible to confuse:
      * Stress control (blue): the control panel of a `morfeo-lab stress` test, with sliders that set the load;
      * Stop the test (amber): the stop page `morfeo-lab run` serves; requests in progress finish and the results are
        kept;
      * KILL JMETER (red, hazard border): the emergency button in the cluster; one click kills the generators at once,
        the load is cut in about a second and the results of the test are lost."""
    # a table: Grafana's HTML sanitiser keeps it (and its alignment), unlike flex or inline-block alignment
    cell = "width:33%;vertical-align:top;text-align:center;padding:8px 12px;border-radius:8px"
    button = "display:inline-block;padding:8px 22px;border-radius:6px;text-decoration:none;font-size:16px"
    note = "margin-top:6px;font-size:12px;line-height:1.4"
    content = (
        '<table style="width:100%;border-collapse:separate;border-spacing:10px 0"><tr>'
        '<td style="width:1%;vertical-align:middle;text-align:center;padding:0 4px">'
        f'{brand.logo_img(64)}<div style="font-size:11px;font-weight:700;letter-spacing:.12em;margin-top:2px">'
        'MORFEO</div></td>'
        f'<td style="{cell};border:2px solid {STRESS_COLOR}">'
        f'<a href="{stress_url}" target="_blank" rel="noopener" style="{button};background:{STRESS_COLOR};'
        'color:#fff;font-weight:600">&#9881;&nbsp; Stress control</a>'
        f'<div style="{note};opacity:.85">Sliders that set the load of a <code>morfeo-lab stress</code> test, '
        'in users at once, with a Focus button per endpoint.</div></td>'
        f'<td style="{cell};border:2px solid {STOP_COLOR}">'
        f'<a href="{stop_url}" target="_blank" rel="noopener" style="{button};background:{STOP_COLOR};'
        'color:#1a1a1a;font-weight:600">&#9632;&nbsp; Stop the test</a>'
        f'<div style="{note};opacity:.85">Graceful: requests in progress finish, <b>the results are kept</b>.'
        ' Also Ctrl+C or <code>morfeo-lab stop</code>.</div></td>'
        f'<td style="{cell};border:3px solid {HAZARD};background:#2b0000">'
        f'<a href="{kill_url}" target="_blank" rel="noopener" style="{button};background:{KILL_COLOR};color:#fff;'
        'font-weight:800;letter-spacing:.06em">&#9888;&nbsp; KILL JMETER</a>'
        f'<div style="{note};color:#fff"><b style="color:{HAZARD}">Emergency, one click:</b> the load stops at once,'
        ' <b>the results of this test are lost</b>. Also <code>morfeo-lab kill</code>.</div></td>'
        '</tr></table>')
    return {"_w": 24, "type": "text", "title": "", "transparent": True,
            "options": {"mode": "html", "content": content, "code": {"language": "plaintext", "showLineNumbers": False,
                                                                       "showMiniMap": False}}}


def marks() -> list[dict]:
    """Annotations from Prometheus: the value of each series is the moment (milliseconds) of the event."""
    def ann(name, expr, color, title, text):
        return {"datasource": DS, "enable": True, "hide": False, "iconColor": color, "name": name, "expr": expr,
                "step": "5s", "titleFormat": title, "textFormat": text, "tagKeys": "scenario",
                "useValueForTime": True}
    return [
        ann("Test stopped", f"max by (run, scenario, by, reason) (morfeo_stop_requested_seconds{{{S}}}) * 1000",
            "yellow", "Test stopped ({{by}})", "{{reason}}"),
        ann("Stress step", f"max by (run, scenario, level) (morfeo_stress_step_seconds{{{S}}}) * 1000",
            "blue", "Stress step {{level}}", "automatic staircase: next step of the load"),
        ann("Stress end", f"max by (run, scenario, outcome, level) (morfeo_stress_end_seconds{{{S}}}) * 1000",
            "purple", "Staircase ended ({{outcome}}) at {{level}}", "break: the server failed; generator_limit: "
            "the generators could not send more; manual: a person took over"),
        ann("JMeter killed", f"max by (run, scenario, by) (morfeo_kill_requested_seconds{{{S}}}) * 1000",
            "red", "JMeter KILLED ({{by}})", "Emergency button: the generators were killed at once; the results are lost"),
        ann("First server error",
            f"bottomk by (run, scenario) (1, min by (run, scenario, endpoint, code) "
            f"(morfeo_first_server_error_seconds{{{S}}})) * 1000",
            C_ASSERT, "First server error", "{{endpoint}} · {{code}}"),
    ]


def var(name, label, query):
    return {"name": name, "label": label, "type": "query", "datasource": DS, "hide": 0,
            "query": query, "definition": query,   # classic string query: every Grafana version reads it
            "refresh": 2, "includeAll": True, "multi": True, "allValue": ".*",
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
            "sort": 2 if name == "run" else 1, "options": [], "regex": "", "skipUrlSync": False}


def link(title, url, icon, new_tab=True, carry=False):
    """A link at the top of the dashboard. `carry` passes the selected run, scenario, endpoint and time range."""
    return {"title": title, "type": "link", "icon": icon, "url": url, "targetBlank": new_tab, "tooltip": "",
            "asDropdown": False, "includeVars": carry, "keepTime": carry, "tags": []}


def views(current) -> list[dict]:
    """The other view, as a tab: same run, scenario, endpoint and time range."""
    return [link(f"{name} view{' (you are here)' if uid == current[0] else ''}", f"/d/{uid}/{slug}",
                 "dashboard", new_tab=False, carry=True) for uid, slug, name in (SERVER, JMETER)]


def dashboard(view, title, panels, prometheus_url, stop_url, kill_page, stress_url="http://localhost:7073/") -> dict:
    uid, _, _ = view
    return {
        "uid": uid,
        "title": title,
        "tags": ["morfeo", "load-test"],
        "timezone": "browser",
        "weekStart": "monday",
        "editable": True,
        "graphTooltip": 1,
        "fiscalYearStartMonth": 0,
        "liveNow": False,
        "refresh": "5s",
        "schemaVersion": 39,
        "version": 8,
        "time": {"from": "now-15m", "to": "now"},
        "timepicker": {"refresh_intervals": ["5s", "10s", "30s", "1m", "5m"]},
        "links": [*views(view),
                  link("Stop the test", stop_url, "external link"),
                  link("KILL JMeter (emergency)", kill_page, "bolt"),
                  link("Stress control", stress_url, "external link"),
                  link("Prometheus", prometheus_url, "external link"),
                  link("Alerts", f"{prometheus_url}/alerts", "bolt")],
        "annotations": {"list": [
            {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
             "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
            *marks(),
        ]},
        "templating": {"list": [
            var("run", "Run", "label_values(morfeo_requests_total, run)"),
            var("scenario", "Scenario", 'label_values(morfeo_requests_total{run=~"$run"}, scenario)'),
            var("endpoint", "Endpoint",
                'label_values(morfeo_requests_total{run=~"$run",scenario=~"$scenario",stage="main"}, endpoint)'),
        ]},
        "panels": panels,
    }


def build(ns_app: str, prometheus_url: str, stop_url: str = "http://localhost:7071/stop",
          kill_url: str = "http://localhost:7072/kill", stress_url: str = "http://localhost:7073/") -> dict:
    """The Server view: how the application answers and what it spends."""
    APP = f'namespace="{ns_app}",container="app"'
    NS_APP = f'namespace="{ns_app}"'
    L = Layout()
    err_steps = thresholds("green", (0.01, "orange"), (0.05, "red"))
    text_err_steps = thresholds("text", (0.01, "orange"), (0.05, "red"))

    # ============ Overview
    L.row("Overview")
    L.line([controls_panel(stop_url, f"{kill_url}?now=1", stress_url)], h=4)
    L.line([timeline()], h=6)
    L.line([
        stat("Users now", running(f"sum(morfeo_active_threads{{{S}}})"), "short", w=6, decimals=0, color="blue"),
        stat("Requests/s now", running(rate_req(window=NOW)), "reqps", w=6, decimals=1, color=C_OK),
        stat("Mean response time now", running(mean_time(window=NOW)), "s", w=6, color="blue"),
        stat("Server errors now", running(ratio(f"{E},{FAIL}", window=NOW)), "percentunit", w=6, decimals=2,
             steps=err_steps),
    ], h=4)
    L.line([
        stat("Requests in time range", f"sum(increase(morfeo_requests_total{{{E}}}[{RANGE}]))", "short",
             w=6, decimals=0, no_value="0"),
        stat("Mean requests/s in time range",
             f"sum(increase(morfeo_requests_total{{{E}}}[{RANGE}])) / $__range_s", "reqps", w=6, decimals=1),
        stat("Server errors in time range", ratio(f"{E},{FAIL}", window=RANGE, fn="increase"), "percentunit",
             w=6, decimals=2, steps=text_err_steps),
        stat("4xx in time range", ratio(f'{E},result="client_4xx"', window=RANGE, fn="increase"),
             "percentunit", w=6, decimals=2),
    ], h=3)

    # ============ Load
    L.row("Load")
    L.line([
        ts("Requested and actual load",
           [target(f"sum(morfeo_active_threads{{{S}}})", "users", "A"),
            target(f"{REQUESTED_USERS} > 0", "requested users", "B"),
            target(rate_req(), "requests/s", "C"),
            target(f"sum(morfeo_planned_rps{{{S}}}) > 0", "requested requests/s", "D"),
            target(f"sum(morfeo_planned_arrivals{{{S}}}) > 0", "requested arrivals/s", "E")],
           "short", axis_label="users", legend_calcs=["max"], decimals=0,
           overrides=[colored("users", "blue"), dashed("requested users", "blue"),
                      colored("requests/s", C_OK), dashed("requested requests/s", C_OK),
                      dashed("requested arrivals/s", C_OK),
                      right_axis("requests/s", "reqps", "requests/s"),
                      right_axis("requested requests/s", "reqps", "requests/s"),
                      right_axis("requested arrivals/s", "reqps", "requests/s")]),
        ts("Requests per second by result",
           [target(rate_req(extra=',result="ok"'), "successful", "A"),
            target(rate_req(extra=',result="client_4xx"'), "4xx", "B"),
            target(rate_req(extra=',result="server_5xx"'), "5xx", "C"),
            target(rate_req(extra=',result="network"'), "no response", "D"),
            target(rate_req(extra=',result="assertion"'), "failed assertion", "E")],
           "reqps", stack=True, legend_calcs=["mean", "max"], decimals=1,
           overrides=[colored("successful", C_OK), colored("4xx", C_4XX), colored("5xx", C_5XX),
                      colored("no response", C_NET), colored("failed assertion", C_ASSERT)]),
    ], h=9)

    # ============ Latency
    L.row("Latency")
    L.line([
        ts("Mean response time",
           [target(mean_time(), "all requests", "A")],
           "s", w=12, legend_calcs=["mean", "max"], overrides=[colored("all requests", "blue")]),
        ts("Mean response time by endpoint",
           [target(mean_time(by="endpoint"), "{{endpoint}}", "A")],
           "s", w=12, legend_calcs=["mean", "max"], fill=0),
    ], h=9)

    # ============ Errors
    L.row("Errors")
    L.line([
        ts("Server error rate",
           [target(ratio(f"{E},{FAIL}"), "server errors", "A"),
            target(f"max(morfeo_slo_error_ratio{{{S}}})", "SLO", "B")],
           "percentunit", w=12, decimals=2, legend_calcs=["mean", "max"], soft_max=0.02,
           overrides=[colored("server errors", C_5XX), dashed("SLO")]),
        ts("Responses by HTTP status",
           [target(f"sum by (code) (rate(morfeo_requests_total{{{E}}}[$__rate_interval]))", "{{code}}", "A")],
           "reqps", w=12, stack=True, legend_calcs=["mean"], decimals=1,
           overrides=[{"matcher": {"id": "byRegexp", "options": "^2\\d\\d$"}, "properties": [fixed(C_OK)]},
                      {"matcher": {"id": "byRegexp", "options": "^4\\d\\d$"}, "properties": [fixed(C_4XX)]},
                      {"matcher": {"id": "byRegexp", "options": "^5\\d\\d$"}, "properties": [fixed(C_5XX)]},
                      {"matcher": {"id": "byRegexp", "options": "^\\D.*$"}, "properties": [fixed(C_NET)]}]),
    ], h=8)

    # ============ Endpoints
    L.row("Endpoints")
    ep = "endpoint"
    L.line([{
        "_w": 24, "type": "table", "title": "Endpoints in time range", "datasource": DS,
        "targets": [
            target(f"sum by ({ep}) (increase(morfeo_requests_total{{{E}}}[{RANGE}]))", "", "A", True, "table"),
            target(f"sum by ({ep}) (increase(morfeo_requests_total{{{E}}}[{RANGE}])) / $__range_s", "", "B", True,
                   "table"),
            target(f"sum by ({ep}) (increase(morfeo_response_time_seconds_sum{{{E}}}[{RANGE}])) / clamp_min("
                   f"sum by ({ep}) (increase(morfeo_response_time_seconds_count{{{E}}}[{RANGE}])), 1e-9)",
                   "", "H", True, "table"),
            target(ratio(f"{E},{FAIL}", window=RANGE, fn="increase", by=ep), "", "F", True, "table"),
            target(ratio(f'{E},result="client_4xx"', window=RANGE, fn="increase", by=ep), "", "G", True, "table"),
        ],
        "transformations": [
            {"id": "merge", "options": {}},
            {"id": "organize", "options": {
                "excludeByName": {"Time": True},
                "indexByName": {ep: 0, "Value #A": 1, "Value #B": 2, "Value #H": 3, "Value #F": 4, "Value #G": 5},
                "renameByName": {ep: "Endpoint", "Value #A": "Requests", "Value #B": "Requests/s",
                                 "Value #H": "Mean response time", "Value #F": "Server errors", "Value #G": "4xx"}}},
        ],
        "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"}, "inspect": False},
                                     "noValue": "–"},
                        "overrides": [
                            by_name("Requests", prop("unit", "short"), prop("decimals", 0)),
                            by_name("Requests/s", prop("unit", "reqps"), prop("decimals", 2)),
                            by_name("Mean response time", prop("unit", "s")),
                            by_name("4xx", prop("unit", "percentunit"), prop("decimals", 2)),
                            by_name("Server errors", prop("unit", "percentunit"), prop("decimals", 2),
                                    prop("custom.cellOptions", {"type": "color-text"}),
                                    prop("thresholds", {"mode": "absolute", "steps": text_err_steps})),
                            by_name("Endpoint", prop("custom.width", 340))]},
        "options": {"showHeader": True, "cellHeight": "sm", "sortBy": [{"displayName": "Requests", "desc": True}],
                    "footer": {"show": False, "reducer": ["sum"], "countRows": False}},
    }], h=7)
    L.line([
        ts("Requests per second by endpoint",
           [target(f"sum by (endpoint) (rate(morfeo_requests_total{{{E}}}[$__rate_interval]))", "{{endpoint}}",
                   "A")],
           "reqps", w=24, stack=True, legend_calcs=["mean", "max"], decimals=1),
    ], h=8)

    # ============ Application
    L.row("Application")
    L.line([
        ts("CPU",
           [target(f"sum(rate(container_cpu_usage_seconds_total{{{APP}}}[{CAD}]))", "used", "A"),
            target(f"sum(container_spec_cpu_quota{{{APP}}}) / 100000", "limit", "B")],
           "short", w=12, decimals=2, axis_label="cores", legend_calcs=["mean", "max"],
           overrides=[colored("used", C_USED), dashed("limit")]),
        # one series per replica, and only replicas that still have a limit: for a few minutes after a deploy
        # --restart or a restart, cAdvisor keeps the memory of the old container while its limit is gone, and a plain
        # sum showed the replicas above their limit
        ts("Container memory",
           [target(f"sum(max by (pod) (container_memory_working_set_bytes{{{APP}}}) "
                   f"and on (pod) container_spec_memory_limit_bytes{{{APP}}})", "used", "A"),
            target(f"sum(max by (pod) (container_spec_memory_limit_bytes{{{APP}}}))", "limit", "B")],
           "bytes", w=12, legend_calcs=["max"], overrides=[colored("used", C_MEM), dashed("limit")]),
    ], h=8)

    # ============ Inside the server (its own metrics: no run label, they follow the time range)
    L.row("Inside the server")
    L.line([
        ts("Tomcat threads",
           [target(f"sum(tomcat_threadpool_currentthreadsbusy{{{NS_APP}}})", "busy", "A"),
            target(f"sum(tomcat_threadpool_currentthreadcount{{{NS_APP}}})", "started", "B"),
            target(f"sum(tomcat_threadpool_maxthreads{{{NS_APP}}})", "limit", "C")],
           "short", w=12, decimals=0, axis_label="threads", legend_calcs=["mean", "max"], fill=0,
           overrides=[colored("busy", C_USED), colored("started", C_MEM), dashed("limit")]),
        ts("Database connections (HikariCP)",
           [target(f"sum(hikari_activeconnections{{{NS_APP}}})", "in use", "A"),
            target(f"sum(hikari_idleconnections{{{NS_APP}}})", "idle", "B"),
            target(f"sum(hikari_threadsawaitingconnection{{{NS_APP}}})", "requests waiting", "C"),
            target(f"sum(hikari_totalconnections{{{NS_APP}}})", "pool size", "D")],
           "short", w=12, decimals=0, axis_label="connections", legend_calcs=["mean", "max"], fill=0,
           overrides=[colored("in use", C_USED), colored("idle", C_OK), colored("requests waiting", C_5XX),
                      dashed("pool size", "text")]),
    ], h=8)
    L.line([
        ts("JVM heap",
           [target(f'sum(jvm_memory_used_bytes{{{NS_APP},area="heap"}})', "used", "A"),
            target(f'sum(jvm_memory_max_bytes{{{NS_APP},area="heap"}}) > 0', "limit", "B")],
           "bytes", w=12, legend_calcs=["max"], overrides=[colored("used", C_MEM), dashed("limit")]),
        ts("Database transactions per second",
           [target(f'sum(rate(pg_stat_database_xact_commit{{{NS_APP},datname!~"template.*|postgres"}}[{CAD}]))',
                   "committed", "A"),
            target(f'sum(rate(pg_stat_database_xact_rollback{{{NS_APP},datname!~"template.*|postgres"}}[{CAD}]))',
                   "rolled back", "B")],
           "short", w=12, decimals=1, axis_label="transactions/s", legend_calcs=["mean", "max"], fill=0,
           overrides=[colored("committed", C_OK), colored("rolled back", C_5XX)]),
    ], h=8)

    return dashboard(SERVER, "MORFEO · Server", L.panels, prometheus_url, stop_url, kill_url, stress_url)


def build_jmeter(ns_generators: str, prometheus_url: str, generator_cpu: float, generator_memory: int,
                 stop_url: str = "http://localhost:7071/stop", kill_url: str = "http://localhost:7072/kill",
                 stress_url: str = "http://localhost:7073/") -> dict:
    """The JMeter view: the load the generators are injecting, right now, and the generators themselves."""
    GEN = f'namespace="{ns_generators}",container="generator"'
    L = Layout()

    # ============ Overview
    L.row("Overview")
    L.line([controls_panel(stop_url, f"{kill_url}?now=1", stress_url)], h=4)
    L.line([timeline()], h=6)
    L.line([
        stat("Virtual users now", running(f"sum(morfeo_active_threads{{{S}}})"), "short", w=5, decimals=0,
             color="blue"),
        stat("Requested users now", running(REQUESTED_USERS), "short", w=5, decimals=0,
             color="blue"),
        stat("Requests sent/s now", running(rate_req(window=NOW)), "reqps", w=5, decimals=1, color=C_OK),
        stat("Requested rate now",
             # only plans with a throughput or arrivals timer ask for a rate: none of them shows "–", not 0
             running(f"(sum(morfeo_planned_rps{{{S}}}) + sum(morfeo_planned_arrivals{{{S}}})) > 0"), "reqps", w=5,
             decimals=1, color=C_OK),
        stat("Generators running", running(f"count(morfeo_generator_state{{{S}}} == 1)"), "short", w=4,
             decimals=0),
    ], h=4)
    L.line([
        stat("Requests sent in time range", f"sum(increase(morfeo_requests_total{{{E}}}[{RANGE}]))", "short",
             w=6, decimals=0, no_value="0"),
        # the setUp often ends before the first scrape, and increase() would miss it: its counters only grow
        # within a run, so their highest value is the total
        stat("setUp requests in time range",
             f'sum(max_over_time(morfeo_requests_total{{{S},stage="setup"}}[{RANGE}]))', "short", w=6, decimals=0,
             no_value="0"),
        stat("Peak virtual users in time range",
             f"max_over_time(sum(morfeo_active_threads{{{S}}})[{RANGE}:15s])", "short", w=6, decimals=0),
        stat("Data received in time range (setUp included)", f"sum(increase(morfeo_bytes_received_total{{{S}}}[{RANGE}]))",
             "bytes", w=6),
    ], h=3)

    # ============ Injected load
    L.row("Injected load")
    L.line([
        ts("Virtual users: requested and active",
           [target(f"sum(morfeo_active_threads{{{S}}})", "active", "A"),
            target(f"{REQUESTED_USERS} > 0", "requested", "B")],
           "short", w=12, decimals=0, axis_label="users", legend_calcs=["max"],
           overrides=[colored("active", "blue"), dashed("requested", "blue")]),
        ts("Requests sent per second: requested and actual",
           [target(rate_req(), "sent", "A"),
            target(f"sum(morfeo_planned_rps{{{S}}}) > 0", "requested requests/s", "B"),
            target(f"sum(morfeo_planned_arrivals{{{S}}}) > 0", "requested arrivals/s", "C")],
           "reqps", w=12, decimals=1, legend_calcs=["mean", "max"],
           overrides=[colored("sent", C_OK), dashed("requested requests/s", C_OK),
                      dashed("requested arrivals/s", C_OK)]),
    ], h=9)
    L.line([
        # only during a `morfeo-lab stress` test: what the sliders of the control panel asked for, and when
        ts("Stress control: users at once set on the panel (sessions, and the dedicated users of each endpoint)",
           [target(f"max by (endpoint) (morfeo_stress_multiplier{{{S}}})", "{{endpoint}}", "A")],
           "short", w=24, decimals=0, axis_label="users at once", legend_calcs=["last", "max"], fill=0),
    ], h=6)

    # ============ What is sent
    L.row("What is sent")
    L.line([
        ts("Requests sent per second by endpoint",
           [target(f"sum by (endpoint) (rate(morfeo_requests_total{{{E}}}[$__rate_interval]))", "{{endpoint}}",
                   "A")],
           "reqps", w=12, stack=True, legend_calcs=["mean", "max"], decimals=1),
        ts("Requests sent per second: setUp and load (all endpoints)",
           [target(f"sum by (stage) (rate(morfeo_requests_total{{{S}}}[$__rate_interval]))", "{{stage}}", "A")],
           "reqps", w=12, stack=True, legend_calcs=["mean", "max"], decimals=1,
           overrides=[colored("main", C_OK), colored("setup", C_MEM)]),
    ], h=8)

    # ============ Seen from JMeter
    L.row("Seen from JMeter")

    def per_request(metric):
        return (f"sum(rate({metric}{{{E}}}[$__rate_interval])) / "
                f"clamp_min(sum(rate(morfeo_response_time_seconds_count{{{E}}}[$__rate_interval])), 1e-9)")

    L.line([
        ts("Mean connect time, time to first byte and whole request",
           [target(per_request("morfeo_connect_time_seconds_sum"), "opening the connection", "A"),
            target(per_request("morfeo_first_byte_seconds_sum"), "until the first byte", "B"),
            target(mean_time(), "whole request", "C")],
           "s", w=12, legend_calcs=["mean", "max"], fill=0,
           overrides=[colored("opening the connection", C_NET), colored("until the first byte", C_ASSERT),
                      colored("whole request", "blue")]),
        ts("Data received per second",
           [target(f"sum(rate(morfeo_bytes_received_total{{{S}}}[$__rate_interval]))", "received", "A")],
           "Bps", w=12, legend_calcs=["mean", "max"], overrides=[colored("received", C_MEM)]),
    ], h=8)

    # ============ Load generators
    L.row("Load generators")
    L.line([
        ts("Users per generator",
           [target(f"sum by (generator) (morfeo_active_threads{{{S}}})", "generator {{generator}}", "A")],
           "short", w=12, decimals=0, legend_calcs=["max"], fill=0),
        ts("Requests sent per second per generator",
           [target(f"sum by (generator) (rate(morfeo_requests_total{{{E}}}[$__rate_interval]))",
                   "generator {{generator}}", "A")],
           "reqps", w=12, decimals=1, legend_calcs=["mean", "max"], fill=0),
    ], h=7)
    L.line([
        ts("CPU per generator",
           [target(f"sum by (pod) (rate(container_cpu_usage_seconds_total{{{GEN}}}[{CAD}]))", "{{pod}}", "A"),
            target(f"vector({generator_cpu:g})", "limit", "B")],
           "short", w=12, decimals=2, axis_label="cores", legend_calcs=["max"], fill=0,
           overrides=[dashed("limit")]),
        ts("Memory per generator",
           [target(f"sum by (pod) (container_memory_working_set_bytes{{{GEN}}})", "{{pod}}", "A"),
            target(f"vector({generator_memory})", "limit", "B")],
           "bytes", w=12, legend_calcs=["max"], fill=0, overrides=[dashed("limit")]),
    ], h=7)

    return dashboard(JMETER, "MORFEO · JMeter (injected load)", L.panels, prometheus_url, stop_url, kill_url, stress_url)


def render_all(lab: dict) -> dict[str, str]:
    """The dashboards to install, by file name."""
    gen = lab["generators"]
    ports = lab["cluster"]["ports"]
    prometheus_url, stop_url = f"http://localhost:{ports['prometheus']}", f"http://localhost:{ports['stop']}/stop"
    kill_url = f"http://localhost:{ports['kill']}/kill"
    stress_url = f"http://localhost:{ports['control']}/"
    server = build(lab["namespaces"]["app"], prometheus_url, stop_url, kill_url, stress_url)
    jmeter = build_jmeter(lab["namespaces"]["generators"], prometheus_url, parse_cpu(gen["cpu"]),
                          parse_memory(gen["memory"]), stop_url, kill_url, stress_url)
    return {f"{SERVER[1]}.json": json.dumps(server, indent=2, ensure_ascii=False) + "\n",
            f"{JMETER[1]}.json": json.dumps(jmeter, indent=2, ensure_ascii=False) + "\n"}


def config_map(lab: dict, dashboards: dict[str, str]) -> str:
    """The ConfigMap Grafana reads its dashboards from."""
    return json.dumps({"apiVersion": "v1", "kind": "ConfigMap",
                       "metadata": {"name": "grafana-dashboards", "namespace": lab["namespaces"]["monitoring"]},
                       "data": dashboards})
