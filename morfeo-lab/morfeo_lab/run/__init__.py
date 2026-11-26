"""`morfeo-lab run`: execute scenarios against the deployed application and collect the results."""
from __future__ import annotations

import contextlib
import json
import webbrowser
from datetime import datetime
from pathlib import Path

from .. import breaking, report, state, stresscontrol, topology
from ..cluster import ensure_lab_images, tools_for
from ..config import Target
from ..console import dim, error, hint, info, kv, ok, step, table, warn
from ..deploy import app_pods
from ..errors import LabError
from ..images import Images
from ..killswitch import Killed, clear_marker, killed
from ..kube import Kube, kubes
from ..paths import ROOT, rel
from ..scenario import Scenario, choose_generators, load_scenario
from ..shell import cmd_name, require_tools
from ..units import ms, num, parse_duration, plural, slug
from .execute import prometheus, run_scenario
from .generators import GeneratorPod, in_parallel
from .outputs import finalize, verdict_badge
from .stop import BY_HAND, StopRequest, StopServer


def expand_scenarios(refs: list[str]) -> list[Path]:
    """The .jmx files named on the command line: files, or folders (all their plans), or `scenarios/` by default."""
    out: list[Path] = []
    for ref in refs or ["scenarios"]:
        p = Path(ref)
        if not p.exists() and (ROOT / ref).exists():
            p = ROOT / ref
        if p.is_dir():
            out += sorted(p.glob("*.jmx"))
        elif p.exists():
            out.append(p)
        else:
            raise LabError(f"Scenario not found: {ref}")
    if not out:
        raise LabError("There are no scenarios (*.jmx) to run.\n"
                       f"Copy the plans of the AI team into scenarios/ or name one: {cmd_name()} run plan.jmx")
    return out


def parse_properties(items: list[str]) -> dict[str, str]:
    """`--prop name=value` options: JMeter properties passed to every generator (-Jname=value)."""
    props = {}
    for item in items or []:
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            raise LabError(f"--prop expects name=value, not '{item}'")
        props[name.strip()] = value
    return props


def prepare(lab: dict, target: str | None) -> tuple[Kube, Target]:
    """The cluster is reachable and the right application is deployed."""
    require_tools(*tools_for(lab))
    app_kube, kube = kubes(lab)
    kube.require_cluster()
    if app_kube is not kube:
        app_kube.require_cluster()
    t = state.current_target(lab, target)
    deployed = state.load(lab).get("target_name")
    if deployed and deployed != t.name:
        raise LabError(f"The deployed application is '{deployed}', not '{t.name}'.\n"
                       f"Deploy it with: {cmd_name()} deploy {t.name}")
    return kube, t


def as_kill(e: LabError, kube: Kube, ns_gen: str) -> Killed | None:
    """The kill behind an error of a scenario, if there is one. A kill while the generators are being prepared or the
    results collected surfaces as another error (a failed exec, generators that never start): it is still a kill, and
    the run must not go on and put load on the application again."""
    return e if isinstance(e, Killed) else killed(kube, ns_gen)


def _error_summary(run_dir: Path, run_id: str, f: Path, message: str, name: str) -> dict:
    """A scenario that could not run still appears in the page of the run (and survives `morfeo-lab report`)."""
    summary = {"run_id": run_id, "scenario": {"name": name, "file": f.name}, "verdict": "ERROR", "error": message}
    d = run_dir / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "error.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def run_summaries(run_dir: Path) -> list[dict]:
    """Every scenario of a run (results and errors), in execution order."""
    out = []
    for d in sorted((x for x in run_dir.iterdir() if x.is_dir()), key=lambda x: x.stat().st_mtime):
        for name in ("summary.json", "error.json"):
            if (d / name).exists():
                out.append(json.loads((d / name).read_text(encoding="utf-8")))
                break
    return out


def finalize_scenario(folder: Path, slo: dict | None = None):
    """Analyse the raw data of a scenario folder again (`morfeo-lab report`), optionally against other objectives."""
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    if slo is not None:
        meta["slo"] = slo
    metrics = folder / "app-metrics.json"
    finalize(folder, meta, json.loads(metrics.read_text(encoding="utf-8")) if metrics.exists() else {}, quiet=True)


def baseline_for(lab: dict, ref: str, name: str) -> dict | None:
    """The key figures of the same scenario in an earlier run, for `--baseline`."""
    p = Path(ref)
    run_dir = p if p.is_dir() else lab["_results_dir"] / ref
    f = run_dir / name / "summary.json"
    if not f.exists():
        return None
    sm = json.loads(f.read_text(encoding="utf-8"))
    window = sm["steady"] if sm["steady"]["requests"] else sm["overall"]
    return {"run_id": sm.get("run_id", run_dir.name),
            "steady": {k: window[k] for k in ("requests", "throughput_rps", "goodput_rps", "server_error_rate",
                                             "latency_ms")},
            "tolerance": dict(lab["regression"])}


def run(lab: dict, refs: list[str], *, target: str | None, generators: int | None, tag: str | None, reset: bool,
        fresh: bool, keep_job: bool, open_page: bool, baseline: str | None, jmeter_report: bool,
        properties: dict[str, str], autostop: bool = True, stress: dict | None = None) -> int:
    """`stress`: a stress test regulated live (see `stress`): the plan's live section and the starting users."""
    kube, t = prepare(lab, target)
    seed = stresscontrol.seed_sql(t.postgres, stress["vivo"], t.name) if stress else None
    if stress and stress.get("auto"):
        app_p95 = (t.data.get("slo") or {}).get("p95_ms")   # the objective of the application
        stress["auto"]["app_p95_ms"] = app_p95              # the endpoints of the breaking-point report use it
        if stress["auto"].get("max_p95_ms") is None:
            stress["auto"]["max_p95_ms"] = app_p95
    files = expand_scenarios(refs)
    # validate everything BEFORE touching the cluster: fail fast
    scenarios: list[tuple[Scenario, dict | None]] = []
    names: dict[str, Path] = {}
    for f in files:
        if not stress and stresscontrol.is_live(f):
            raise LabError(f"{f.name} is a stress plan (morfeo jmeter --mode live): its load is set on the control "
                           f"panel and its accounts are added by the lab. Run it with: {cmd_name()} stress {f}")
        s = load_scenario(f, installed_plugins=lab["generators"]["jmeter_plugins"],
                          max_duration=parse_duration(lab["generators"]["max_duration"]))
        if s.slug in names:
            raise LabError(f"{f.name} and {names[s.slug].name} have the same name '{s.slug}': rename one")
        names[s.slug] = f
        choose_generators(s, lab["generators"], generators)
        base = baseline_for(lab, baseline, s.slug) if baseline else None
        if baseline and base is None:
            warn(f"{f.name}: the baseline run {baseline} has no result for this scenario")
        scenarios.append((s, base))
    if baseline and not any(b for _, b in scenarios):
        raise LabError(f"The baseline run was not found or has none of these scenarios: {baseline}")
    app_kube = Kube(lab, topology.SERVER)
    if not app_kube.kout("get", "deployment/app", "-n", lab["namespaces"]["app"], "--ignore-not-found"):
        raise LabError(f"The application '{t.name}' is not deployed.\nDeploy it with: {cmd_name()} deploy {t.name}")
    ensure_lab_images(Images(lab, kube), lab, quiet=True)   # images can disappear from the nodes under disk pressure

    run_id, run_dir = new_run_dir(lab, tag)
    replicas = len(app_pods(app_kube, lab["namespaces"]["app"])) or t.replicas
    n = len(files)
    step(f"Run {run_id}")
    kv("Application", f"{t.name} · {plural(replicas, 'replica', 'replicas')}")
    kv("Scenarios", f"{n}" + (f"  {dim('(' + ', '.join(f.name for f in files[:6]) + (' …' if n > 6 else '') + ')')}"
                               if n > 1 else f"  {dim(files[0].name)}"))
    if baseline:
        kv("Baseline", baseline)
    kv("Results", rel(run_dir))

    summaries = []
    ns_gen = lab["namespaces"]["generators"]
    clear_marker(kube, ns_gen)   # a kill of an earlier run is not a kill of this one
    auto_cfg = lab["autostop"] if autostop and lab["autostop"]["enabled"] else None
    stop_page = StopServer(int(lab["cluster"]["ports"]["stop"]))
    if not stop_page.start():
        warn(f"The stop page could not start (port {stop_page.port} is in use, cluster.ports.stop): "
             f"stop the test with Ctrl+C or {cmd_name()} stop")
        stop_page = None
    with contextlib.ExitStack() as stack, prometheus(lab, kube) as prom:
        if stop_page:
            stack.callback(stop_page.close)
        if lab["monitoring"]["enabled"] and not prom:
            warn("Prometheus is not responding: the server metrics will not be recorded for this run")
        for i, (s, base) in enumerate(scenarios):
            keeper = None
            try:
                if stress:
                    count, _ = choose_generators(s, lab["generators"], generators)
                    # every thread is one user: as many as fit in the memory of a generator, or --max-users
                    per = stresscontrol.live_threads(lab, count, stress.get("max_users"))
                    properties = {**properties, "live_threads": str(per)}
                    panel = dict(vivo=stress["vivo"], run_id=run_id, scenario=s.slug, mode=stress["mode"],
                                 global_mult=stress["global"], endpoints=stress["endpoints"], threads=count * per)
                    kv("Users", f"up to {count * per:,} at once ({per:,} per generator x {count}); "
                                f"x1 = {stresscontrol.users_x1(stress['vivo']):.2f} users")
                    if stress.get("max_users") and count * per < stress["max_users"]:
                        warn(f"--max-users {stress['max_users']:,} does not fit in the memory of {count} "
                             f"generator{'s' if count != 1 else ''}: up to {count * per:,} users. Add --generators "
                             "or give them more memory (resources --gen-memory).")
                    stresscontrol.configure(lab, kube, **panel, auto=stress.get("auto"))

                    def stop_at(auto, page=stop_page) -> bool:
                        # the staircase found the end: the same path as the stop page (the generators keep results);
                        # False until a scenario is running to take it, and the keeper tries again
                        reason = stresscontrol.outcome_reason(auto)
                        if page is not None:
                            return page.request("stress", reason)
                        return stop_running(lab, reason, by="stress", quiet=True) == 0
                    keeper = stresscontrol.Keeper(lab, kube, on_outcome=stop_at, **panel).start()
                    ok(f"Stress control panel: {stresscontrol.panel_url(lab)}   "
                       f"{dim('(sliders: users at once)')}")
                sm = run_scenario(lab, t, s, run_dir, run_id, generators=generators, properties=properties,
                                  reset=reset, fresh=fresh, keep_job=keep_job, prom=prom,
                                  position=f"{i + 1}/{n} · " if n > 1 else "", baseline=base,
                                  jmeter_report=jmeter_report, autostop=auto_cfg, stop_page=stop_page,
                                  seed_sql=seed)
                summaries.append(sm)
                # a stop by hand ends the run; an automatic stop or the time limit end only their scenario
                if (sm.get("stop") or {}).get("by") in BY_HAND and i < n - 1:
                    left = n - i - 1
                    warn("Run interrupted: " + ("the remaining scenario is skipped" if left == 1
                                                else f"the remaining {left} scenarios are skipped"))
                    break
            except LabError as e:
                kill = as_kill(e, kube, ns_gen)
                if kill is None:
                    error(f"{s.path.name}: {e}")
                    summaries.append(_error_summary(run_dir, run_id, s.path, str(e), s.slug))
                    continue
                error(f"{s.path.name}: {kill}")
                summaries.append(_error_summary(run_dir, run_id, s.path, str(kill), s.slug))
                if i < n - 1:
                    left = n - i - 1
                    warn("Run killed: " + ("the remaining scenario is skipped" if left == 1
                                           else f"the remaining {left} scenarios are skipped"))
                break
            except KeyboardInterrupt:
                error(f"Run aborted during {s.path.name}: the remaining scenarios are skipped")
                summaries.append(_error_summary(run_dir, run_id, s.path, "Aborted with Ctrl+C", s.slug))
                break
            finally:
                if stress:
                    if keeper is not None:
                        keeper.stop()
                    _end_stress(lab, kube, run_dir / s.slug)
    report.write_run_index(run_dir / "index.html", run_id, t.name, summaries)
    report.write_history(lab["_results_dir"])
    print_run_summary(run_id, run_dir, summaries, open_page)
    return 1 if any(s["verdict"] in ("FAIL", "ERROR") for s in summaries) else 0


def stop_running(lab: dict, reason: str | None = None, *, by: str = "terminal", quiet: bool = False) -> int:
    """`morfeo-lab stop`: ask every running load generator to stop. It works from any terminal: the request goes to
    the pods, and the `morfeo-lab run` that started the test collects and analyses the results as usual. `by` and
    `quiet` are for the automatic staircase, which stops its own test from a thread: 1 when no generator runs yet."""
    require_tools(*tools_for(lab))
    kube = Kube(lab)
    kube.require_cluster()
    ns = lab["namespaces"]["generators"]
    found = kube.try_json("pods", "-n", ns, "-l", "app.kubernetes.io/name=morfeo-generator")
    if found is None:
        raise LabError("Could not list the load generators: is the cluster reachable?")
    pods = [p for p in found.get("items", []) if p.get("status", {}).get("phase") == "Running"]
    if not pods:
        if quiet:
            return 1
        info("No test is running")
        return 0
    req = StopRequest(by, reason or "Stopped by hand with morfeo-lab stop")
    gens = [GeneratorPod(kube, ns, p["metadata"]["name"], i) for i, p in enumerate(pods)]
    in_parallel(lambda g: g.request_stop(req.payload()), gens)
    if quiet:
        return 0
    tests = sorted({(p["metadata"].get("labels", {}).get("morfeo.io/run", "?"),
                     p["metadata"].get("labels", {}).get("morfeo.io/scenario", "?")) for p in pods})
    for run_id, scenario in tests:
        ok(f"Stop requested: {scenario} (run {run_id})")
    hint("The generators finish the requests in progress and stop; the terminal that runs the test collects and "
         "analyses the results as usual")
    return 0


def _end_stress(lab: dict, kube: Kube, folder: Path):
    """The moves of the sliders go with the results; the panel goes back to no load."""
    st = stresscontrol.status(lab, kube)
    changes = stresscontrol.status(lab, kube, "/api/changes")   # every move, not only the last ones the page shows
    stresscontrol.idle(lab, kube)
    if st and st.get("configured"):
        folder.mkdir(parents=True, exist_ok=True)
        keep = {k: st.get(k) for k in ("run", "scenario", "mode", "x1", "global", "endpoints", "auto")}
        keep["changes"] = changes if isinstance(changes, list) else st.get("changes")
        (folder / "stress.json").write_text(json.dumps(keep, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            report = breaking.analyse(folder)
        except Exception as e:   # the results of the test matter more than this page
            warn(f"Could not write the breaking-point report: {e}")
            report = None
        if report:
            step("Breaking point")
            info(breaking.verdict(report))
            kv("Report", rel(folder / "breaking-point.html"))


def stress(lab: dict, plan: str, *, target: str | None, generators: int | None, tag: str | None,
           endpoint: str | None, keep_job: bool, open_page: bool, jmeter_report: bool, properties: dict[str, str],
           autostop: bool, auto: dict | None = None, max_users: int | None = None) -> int:
    """`morfeo-lab stress`: a plan of `morfeo jmeter --mode live`, with the users at once set live on the control
    panel. Without `endpoint`, it starts with the users of the normal traffic of the logs (at least 1), who follow the
    sessions of the logs; with it, with that many dedicated users of that endpoint alone. From there the sliders of the
    panel set the users. Each thread of a generator is one user: `max_users` caps them (default: what fits in the
    memory of the generators)."""
    files = expand_scenarios([plan])
    if len(files) != 1:
        raise LabError("morfeo-lab stress runs one plan at a time")
    vivo = stresscontrol.live_section(files[0])
    fixed = sorted(set(properties) & {"pool_prefix", "rich_prefix", "control_url", "live_threads"})
    if fixed:
        raise LabError("--prop " + ", ".join(fixed) + ": the lab sets it for a stress test (the accounts it adds and "
                       "the panel the plan reads); leave it out")
    index = stresscontrol.endpoint_index(vivo, endpoint) if endpoint else None
    if max_users is not None and max_users < 1:
        raise LabError("--max-users must be 1 or more")
    start = int(auto["start"]) if auto else max(1, round(stresscontrol.users_x1(vivo)))
    if index is not None:
        mode, global_mult, endpoints = "endpoint", 0.0, {index: start}
    else:
        mode, global_mult, endpoints = "manual", start, {}
    if auto:
        mode = "auto-endpoint" if index is not None else "auto"
        auto = {**auto, "target": index if index is not None else "global"}
        session_s = vivo.get("sesion_s") or 0
        if auto["hold_s"] < session_s:
            warn(f"--hold {auto['hold_s']:g} s is shorter than a normal session of the logs ({session_s:.0f} s): the "
                 "requests of a step are still growing when it ends, so its figures are not its steady state")
    props = {**properties, "control_url": stresscontrol.control_url(lab)}
    return run(lab, [str(files[0])], target=target, generators=generators, tag=tag or "stress", reset=True, fresh=False,
               keep_job=keep_job, open_page=open_page, baseline=None, jmeter_report=jmeter_report, properties=props,
               autostop=autostop, stress={"vivo": vivo, "mode": mode, "global": global_mult, "endpoints": endpoints,
                                          "auto": auto, "max_users": max_users})


def new_run_dir(lab: dict, tag: str | None) -> tuple[str, Path]:
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{slug(tag, 20)}" if tag else "")
    run_dir = lab["_results_dir"] / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_id, run_dir


def print_run_summary(run_id: str, run_dir: Path, summaries: list[dict], open_page: bool):
    step(f"Run {run_id} finished")
    rows = []
    for sm in summaries:
        name = sm["scenario"].get("title") or sm["scenario"]["name"]
        if sm["verdict"] == "ERROR" or not sm.get("overall", {}).get("requests"):
            rows.append([verdict_badge(sm["verdict"]), name, "–", "–", "–", "–"])
            continue
        w = sm["steady"] if sm["steady"]["requests"] else sm["overall"]
        rows.append([verdict_badge(sm["verdict"]), name, num(w["throughput_rps"], 1), ms(w["latency_ms"]["p95"]),
                     ms(w["latency_ms"]["p99"]), num(w["server_error_rate"] * 100, 2, "%")])
    table(["", "Scenario", "req/s", "p95", "p99", "Server errors"], rows, align="llrrrr")
    print()
    kv("Results", rel(run_dir / "index.html"))
    if open_page:
        open_in_browser(run_dir / "index.html")
    else:
        hint(f"Open the results: {cmd_name()} open")


def open_in_browser(target) -> bool:
    url = target if isinstance(target, str) else Path(target).resolve().as_uri()
    try:
        return bool(webbrowser.open(url))
    except Exception:   # no browser (CI, SSH): the path is printed anyway
        return False
