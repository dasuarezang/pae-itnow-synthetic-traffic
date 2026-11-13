"""The breaking-point report of a stress test: where the server broke and what saturated first.

`morfeo-lab stress` writes it at the end of every stress scenario, from two files the scenario already has:
  * `stress.json`: the staircase (every step with what was asked for and what arrived) and how it ended;
  * `app-metrics.json`: the server-side metrics of the whole test (CPU, memory, JVM, Tomcat, HikariCP, PostgreSQL and
    the generators), sampled every 5 s.

A resource saturates the first time it reaches its threshold (90 % of its limit, a thread waiting for a database
connection, 10 % of the time in GC...). Ordering them by that moment says what gave way first, and the step that
was running then says at how much traffic. Nothing here knows the application: a resource the application does not
publish (no Tomcat, no HikariCP) is left out.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from .stresscontrol import break_cause

# (key, what a person reads, numerator, denominator or None, threshold, whose)
RESOURCES = [
    ("app_cpu", "CPU of the application", "app_cpu_cores", "app_cpu_limit_cores", 0.9, "server"),
    ("app_throttling", "CPU throttling of the application", "app_cpu_throttled_ratio", None, 0.25, "server"),
    ("app_memory", "Memory of the application", "app_memory_bytes", "app_memory_limit_bytes", 0.9, "server"),
    ("jvm_heap", "JVM heap", "jvm_heap_used_bytes", "jvm_heap_max_bytes", 0.9, "server"),
    ("jvm_gc", "Time in garbage collection", "jvm_gc_time_ratio", None, 0.10, "server"),
    ("web_threads", "Web threads (Tomcat)", "web_threads_busy", "web_threads_max", 0.9, "server"),
    ("db_pool_wait", "Requests waiting for a database connection (HikariCP)", "db_pool_waiting", None, 1.0, "server"),
    ("db_cpu", "CPU of the database", "db_cpu_cores", "db_cpu_limit_cores", 0.9, "server"),
    ("db_connections", "Database connections (PostgreSQL)", "db_connections", "db_max_connections", 0.9, "server"),
    ("generator_cpu", "CPU of a load generator", "generator_cpu_cores_max", "generator_cpu_limit_cores", 0.9,
     "generator"),
]


def _series(metrics: dict, key: str | None) -> dict[float, float]:
    return {float(t): float(v) for t, v in (metrics.get(key) or [])} if key else {}


def saturation(metrics: dict) -> list[dict]:
    """Every resource the application publishes: when it first reached its threshold (or never) and its peak."""
    out = []
    for key, label, num, den, threshold, whose in RESOURCES:
        values = _series(metrics, num)
        if not values:
            continue
        limits = _series(metrics, den) if den else None
        if den and not limits:
            continue
        points = []
        for t in sorted(values):
            if limits is not None:
                lim = limits.get(t) or (max(limits.values()) if limits else 0)
                if not lim:
                    continue
                points.append((t, values[t] / lim))
            else:
                points.append((t, values[t]))
        if not points:
            continue
        first = next((t for t, v in points if v >= threshold), None)
        peak = max(v for _, v in points)
        out.append({"key": key, "label": label, "whose": whose, "threshold": threshold, "ratio": den is not None,
                    "first_at": first, "peak": round(peak, 4)})
    out.sort(key=lambda r: (r["first_at"] is None, r["first_at"] or 0))
    return out


def _step_at(steps: list[dict], current: dict | None, t: float | None) -> float | None:
    """The users of the step that was running at time t (None after a person took the load over)."""
    if t is None:
        return None
    for s in steps:
        if s["start"] <= t < s["end"]:
            return s["level"]
    if not current or current.get("step_started") is None or t < current["step_started"]:
        return None
    end = (current.get("detail") or {}).get("at") if current.get("outcome") == "manual" else None
    return current.get("level") if end is None or t < end else None


def analyse(folder: Path) -> dict | None:
    """Write breaking-point.json and breaking-point.html in the scenario folder; return the report (None without a
    stress.json)."""
    sf = folder / "stress.json"
    if not sf.exists():
        return None
    stress = json.loads(sf.read_text(encoding="utf-8"))
    mf = folder / "app-metrics.json"
    metrics = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
    auto = stress.get("auto") or None
    steps = (auto or {}).get("steps") or []
    changes = stress.get("changes") or []
    t0 = min([c["t"] for c in changes] + [s["start"] for s in steps], default=None)
    resources = saturation(metrics)
    for r in resources:
        r["at_s"] = round(r["first_at"] - t0, 1) if r["first_at"] is not None and t0 is not None else None
        r["at_level"] = _step_at(steps, auto, r["first_at"])
    server = [r for r in resources if r["whose"] == "server" and r["first_at"] is not None]
    gen = min((r for r in resources if r["whose"] == "generator" and r["first_at"] is not None),
              key=lambda r: r["first_at"], default=None)
    report = {
        "run": stress.get("run"), "scenario": stress.get("scenario"), "mode": stress.get("mode"), "x1": stress.get("x1"),
        "outcome": (auto or {}).get("outcome") or ("stopped" if auto else "manual"),
        "detail": (auto or {}).get("detail"), "steps": steps,
        "criteria": {k: (auto or {}).get(k) for k in ("max_error_pct", "max_p95_ms", "step", "hold_s", "start")},
        "first_saturated": server[0] if server else None, "resources": resources,
        "generator_first": bool(gen and (not server or gen["first_at"] < server[0]["first_at"])),
    }
    (folder / "breaking-point.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "breaking-point.html").write_text(page(report), encoding="utf-8")
    return report


def verdict(report: dict) -> str:
    """One sentence for the terminal and the top of the page."""
    d = report.get("detail") or {}
    first = report.get("first_saturated")
    where = (f" First to saturate: {first['label'].lower()}"
             + (f" with {first['at_level']:,.0f} users" if first.get("at_level") is not None else "") + ".") if first else ""
    if report.get("generator_first"):
        where += (" A load generator ran out of CPU" + (" before that" if first else "")
                  + ": the load it sent may be less than asked for, so read these figures with care.")
    if report["outcome"] == "break":
        healthy = d.get("last_healthy_level")
        return (f"The server broke with {d.get('level', 0):,.0f} users at once"
                + (f" ({d['requested_rps']:.1f} req/s asked for)" if d.get("requested_rps") is not None else "")
                + f": {break_cause(d)}"
                + (f"; last healthy step {healthy:,.0f} users" if healthy is not None else "") + "." + where)
    if report["outcome"] == "generator_limit":
        return (f"The load generators were the limit: the server was still healthy with {d.get('level', 0):,.0f} users, and "
                f"the next step needs {d.get('users_needed') or 0:,.0f} users at once for {d.get('threads') or 0:,} "
                "threads. Run again with more --generators to find the breaking point." + where)
    if report["outcome"] == "manual":
        return "The load was set by hand on the control panel." + where
    return "The test was stopped before the server broke." + where


def _fmt(v, d=1, suffix=""):
    return "–" if v is None else f"{v:,.{d}f}{suffix}"


def page(report: dict) -> str:
    """A small self-contained page next to the other results of the scenario."""
    steps = "".join(
        f"<tr><td>{s['level']:,.0f} users</td><td>{_fmt(s.get('requested_rps'))}</td><td>{_fmt(s.get('rps'))}</td>"
        f"<td>{_fmt(s.get('p95_ms'), 0, ' ms')}</td><td>{_fmt(s.get('fail_pct'), 2, ' %')}</td>"
        f"<td>{_fmt(s.get('c4xx_pct'), 2, ' %')}</td></tr>" for s in report["steps"]) or \
        '<tr><td colspan="6">No automatic steps (the load was set by hand).</td></tr>'
    res = "".join(
        f"<tr class=\"{'hit' if r['first_at'] is not None else ''}\"><td>{html.escape(r['label'])}"
        f"{' <span class=tag>generator</span>' if r['whose'] == 'generator' else ''}</td>"
        f"<td>{'never' if r['at_s'] is None else _fmt(r['at_s'], 0, ' s')}</td>"
        f"<td>{'–' if r.get('at_level') is None else format(r['at_level'], ',.0f') + ' users'}</td>"
        f"<td>{_fmt(r['peak'] * 100, 0, ' %') if r['ratio'] else _fmt(r['peak'], 2)}</td>"
        f"<td>{_fmt(r['threshold'] * 100, 0, ' %') if r['ratio'] else _fmt(r['threshold'], 2)}</td></tr>"
        for r in report["resources"]) or '<tr><td colspan="5">No server metrics were recorded.</td></tr>'
    c = report["criteria"]
    crit = ("" if c.get("max_error_pct") is None else
            f"<p class=muted>Break criterion: more than {c['max_error_pct']:g} % server errors"
            + (f" or a p95 above {c['max_p95_ms']:g} ms" if c.get("max_p95_ms") is not None else "")
            + f" for 10 s. Staircase: from {c['start']:,.0f} users, +{c['step']:,.0f} every {c['hold_s']:g} s.</p>")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Breaking point · {html.escape(str(report.get('scenario')))}</title>
<style>
:root{{--bg:#f6f7f9;--ink:#1b2230;--muted:#5b6577;--rule:#dfe3ea;--sheet:#fff;--bad:#c62828;--accent:#1f63c4}}
@media (prefers-color-scheme:dark){{:root{{--bg:#12161e;--ink:#e4e8ef;--muted:#9aa4b5;--rule:#2a3242;--sheet:#171c26;
--bad:#ff6b5f;--accent:#6aa8ff;color-scheme:dark}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,"Segoe UI",sans-serif;
padding:24px max(16px,env(safe-area-inset-left,0px)) 48px}}main{{max-width:980px;margin:0 auto}}
h1{{font-size:26px;margin:0 0 4px}}h2{{font-size:18px;margin:28px 0 8px}}.muted{{color:var(--muted)}}
.verdict{{background:var(--sheet);border:1px solid var(--rule);border-left:4px solid var(--accent);border-radius:6px;
padding:12px 16px;font-size:17px}}.tbl{{overflow-x:auto;background:var(--sheet);border:1px solid var(--rule);border-radius:6px}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}th,td{{text-align:left;padding:7px 10px;
border-bottom:1px solid var(--rule)}}th{{font-size:12px;color:var(--muted)}}tr.hit td:first-child{{font-weight:600}}
tr.hit:first-of-type td{{color:var(--bad)}}.tag{{font-size:11px;color:var(--muted);border:1px solid var(--rule);border-radius:4px;
padding:0 4px}}
</style><main>
<h1>Breaking point</h1>
<p class="muted">Run {html.escape(str(report.get('run')))} · {html.escape(str(report.get('scenario')))} ·
x1 = {_fmt((report.get('x1') or {}).get('rps'), 4)} req/s, the normal traffic of the logs</p>
<p class="verdict">{html.escape(verdict(report))}</p>
{crit}
<h2>Staircase</h2>
<div class="tbl"><table><tr><th>Step</th><th>Requested req/s</th><th>Actual req/s</th><th>p95</th><th>Server errors</th>
<th>4xx</th></tr>{steps}</table></div>
<h2>What saturated first</h2>
<p class="muted">In the order each resource reached its threshold; the step that was running then; and its peak in the
whole test. A generator that saturates means the load, not the server, was the limit.</p>
<div class="tbl"><table><tr><th>Resource</th><th>Reached after</th><th>At step</th><th>Peak</th><th>Threshold</th></tr>
{res}</table></div>
</main></html>
"""
