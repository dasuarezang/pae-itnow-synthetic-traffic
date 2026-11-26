"""`morfeo-lab` command line: argument parsing and the commands that fit in a few lines."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__, bundle, cluster, deploy, doctor, report, resources, shell, validate
from .config import load_lab, load_target, resources_path
from .console import dim, error, hint, info, kv, ok, step, warn
from .errors import LabError
from .paths import rel
from .killswitch import kill_running
from .run import finalize_scenario, open_in_browser, parse_properties, run, run_summaries, stop_running, stress
from .shell import cmd_name
from .units import slug

HELP = """\
MORFEO lab {version} · load tests for Java applications on Kubernetes

Usage: {cmd} <command> [options]

Lab
  doctor                       check this machine and print the next step
  up                           create or update the lab (cluster, images, Prometheus, Grafana)
  up --side server             two machines (topology: split): the server cluster, run on the server machine
  status                       show the cluster, the application and the generators
  dashboard                    forward Grafana, Prometheus and the application to localhost
  down [--destroy]             remove the application and the generators, or the whole lab
                               (--side server on the server machine of a split lab)
  resources                    show or set the CPU and memory of the application, the generators and Docker
  bundle [--arch amd64,arm64]  every image and the code in a folder, for machines without the internet

Application
  deploy <application>         deploy the application described in targets/<application>.yaml

Tests
  validate [plans...]          check plans without a cluster (--json for CI)
  run [plans...]               run plans against the deployed application
  stress <plan>                stress test with the load set live on a control panel (sliders); see --endpoint
  stop                         stop the running test (from any terminal); the results are kept
  kill                         emergency: kill the load generators at once; the results are lost

Results
  open [run|history|grafana]   open results in the browser
  report <folder>              rebuild the result pages from the raw data
  compare <run> <run>...       compare runs

Global options
  --config <file>              lab configuration (default: config/lab.yaml or MORFEO_LAB_CONFIG)
  -v, --verbose                print every external command
  --version                    print the version

Help on a command: {cmd} <command> --help
"""

_ARGPARSE = (("the following arguments are required: ", "Missing argument: "),
             ("unrecognized arguments: ", "Unknown option: "), ("argument ", ""),
             ("invalid int value", "not a whole number"), ("invalid float value", "not a number"))


class _Parser(argparse.ArgumentParser):
    def __init__(self, *a, **kw):
        kw.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        super().__init__(*a, **kw)

    def format_help(self):
        if self.prog == cmd_name():
            return HELP.format(version=__version__, cmd=cmd_name())
        return super().format_help()

    def error(self, message):
        if "invalid choice" in message and "<command>" in message:
            bad = message.split("'")[1] if "'" in message else ""
            error(f"Unknown command: {bad}")
        else:
            for old, new in _ARGPARSE:
                message = message.replace(old, new)
            error(message[:1].upper() + message[1:])
        hint(f"See: {self.prog} --help")
        sys.exit(2)


# ------------------------------------------------------------------ commands
def cmd_doctor(lab, args):
    return doctor.run(lab)


def cmd_up(lab, args):
    if args.side == "server":
        return cluster.up_server(lab, args.address, args.clients_address)
    if args.address or args.clients_address:
        raise LabError("--address and --clients-address go with --side server (on the server machine); on this "
                       "machine the address of the server is split.server.address in config/lab.yaml")
    cluster.up(lab)


def cmd_deploy(lab, args):
    deploy.deploy(lab, load_target(args.application, jar=args.jar, replicas=args.replicas), restart=args.restart)


def cmd_validate(lab, args):
    return validate.validate(lab, args.plans, target=args.application, generators=args.generators, show=args.show,
                             as_json=args.json)


def _generators_arg(v) -> int | None:
    if v in (None, "auto"):
        return None
    try:
        n = int(v)
        if n < 1:
            raise ValueError
        return n
    except ValueError:
        raise LabError("--generators must be a number of 1 or more, or 'auto'") from None


def cmd_run(lab, args):
    return run(lab, args.plans, target=args.application, generators=_generators_arg(args.generators), tag=args.tag,
               reset=not args.no_reset, fresh=args.fresh, keep_job=args.keep_job, open_page=args.open,
               baseline=args.baseline, jmeter_report=not args.no_jmeter_report,
               properties=parse_properties(args.prop), autostop=not args.no_autostop)


def cmd_stress(lab, args):
    return stress(lab, args.plan, target=args.application, generators=_generators_arg(args.generators), tag=args.tag,
                  endpoint=args.endpoint, keep_job=args.keep_job, open_page=args.open,
                  jmeter_report=not args.no_jmeter_report, properties=parse_properties(args.prop),
                  autostop=args.autostop, auto=_auto_args(args), max_users=args.max_users)


def _auto_args(args) -> dict | None:
    if not args.auto:
        for flag in ("start", "step", "hold", "max_error_pct", "max_p95_ms"):
            if getattr(args, flag) is not None:
                raise LabError(f"--{flag.replace('_', '-')} is an option of the automatic staircase: add --auto")
        return None
    auto = {"start": 100 if args.start is None else args.start, "step": 100 if args.step is None else args.step,
            "hold_s": 60 if args.hold is None else args.hold,
            "max_error_pct": 5.0 if args.max_error_pct is None else args.max_error_pct}
    if args.max_p95_ms is not None:
        auto["max_p95_ms"] = args.max_p95_ms
    if auto["start"] < 1 or auto["step"] < 1 or not 5 <= auto["hold_s"] <= 3600:
        raise LabError("--start must be 1 user or more, --step 1 user or more and --hold between 5 and 3600 seconds")
    if not 0 <= auto["max_error_pct"] < 100 or (args.max_p95_ms is not None and args.max_p95_ms <= 0):
        raise LabError("--max-error-pct must be from 0 to less than 100 and --max-p95-ms more than 0")
    return auto


def cmd_stop(lab, args):
    return stop_running(lab, args.reason)


def cmd_kill(lab, args):
    return kill_running(lab)


def _runs(lab) -> list[Path]:
    root = lab["_results_dir"]
    if not root.exists():
        return []
    return sorted((d for d in root.iterdir() if d.is_dir() and (d / "index.html").exists()), key=lambda d: d.name)


def cmd_open(lab, args):
    what = (args.what or "").strip()
    if what.lower() == "grafana":
        url = lab["monitoring"].get("grafana_url") or f"http://localhost:{lab['cluster']['ports']['grafana']}"
        open_in_browser(url)
        ok(f"Grafana: {url}")
        return
    if what.lower() == "history":
        page = lab["_results_dir"] / "index.html"
        if not page.exists():
            raise LabError("There are no results yet")
    elif what:
        p = Path(what)
        page = (p if p.is_dir() else lab["_results_dir"] / what) / "index.html"
        if not page.exists():
            raise LabError(f"No results found in {what}")
    else:
        runs = _runs(lab)
        if not runs:
            raise LabError(f"There are no results yet. Run a test first: {cmd_name()} run <plan>")
        page = runs[-1] / "index.html"
    if not open_in_browser(page):
        warn("Could not open the browser; open the file manually")
    ok(rel(page))


def _scenario_dirs(lab, ref: str, marker: str) -> list[Path]:
    """The scenario folders of a run (or the one folder named): those that have `marker` (the file the command needs)."""
    p = Path(ref)
    if not p.exists():
        p = lab["_results_dir"] / ref
    if (p / marker).exists():
        return [p]
    dirs = sorted(d for d in p.glob("*") if (d / marker).exists())
    if not dirs:
        raise LabError(f"No results found in {ref}")
    return dirs


def cmd_report(lab, args):
    if args.history:
        report.write_history(lab["_results_dir"])
        ok(rel(lab["_results_dir"] / "index.html"))
        return
    if not args.folder:
        raise LabError("Give a results folder (results/<run> or results/<run>/<scenario>) or --history")
    dirs = _scenario_dirs(lab, args.folder, "meta.json")
    slo = load_target(args.application, check_files=False).data["slo"] if args.application else None
    for d in dirs:
        finalize_scenario(d, slo)
    run_dir = dirs[0].parent
    sums = run_summaries(run_dir)
    app = next((s["application"]["name"] for s in sums if s.get("application")), "?")
    report.write_run_index(run_dir / "index.html", run_dir.name, app, sums)
    report.write_history(lab["_results_dir"])
    step("Pages rebuilt")
    kv("Page", rel(run_dir / "index.html"))


def cmd_compare(lab, args):
    dirs = []
    for ref in args.runs:
        found = _scenario_dirs(lab, ref, "summary.json")
        if args.scenario:
            found = [d for d in found if d.name == slug(args.scenario)]
        if len(found) != 1:
            raise LabError(f"{ref}: {len(found)} scenarios found; pick one with --scenario <name> "
                           f"({', '.join(d.name for d in _scenario_dirs(lab, ref, 'summary.json'))})")
        dirs.append(found[0])
    sums = [json.loads((d / "summary.json").read_text(encoding="utf-8")) for d in dirs]
    names = args.names.split(",") if args.names else [s["run_id"] for s in sums]
    if len(names) != len(sums):
        raise LabError("--names needs one name per run")
    page = lab["_results_dir"] / f"compare-{datetime.now().strftime('%Y%m%d-%H%M%S')}.html"
    report.write_compare(page, sums, names)
    step("Comparison")
    kv("Page", rel(page))
    if args.open:
        open_in_browser(page)


def cmd_status(lab, args):
    cluster.status(lab)


def cmd_dashboard(lab, args):
    cluster.dashboard(lab)


def cmd_down(lab, args):
    cluster.down(lab, args.destroy, args.side)


def cmd_resources(lab, args):
    return resources.command(lab, args)


def cmd_bundle(lab, args):
    arch = args.arch or (bundle.docker_platform() or "linux/amd64").split("/")[1]
    return bundle.bundle(lab, [a.strip() for a in arch.split(",") if a.strip()], args.out)


# ------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog=cmd_name())
    p.add_argument("--config", help="lab configuration (default: config/lab.yaml or $MORFEO_LAB_CONFIG)")
    p.add_argument("-v", "--verbose", action="store_true", help="print every external command")
    p.add_argument("--version", action="version", version=f"MORFEO lab {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, title="commands", metavar="<command>", parser_class=_Parser)

    sub.add_parser("doctor", help="check this machine").set_defaults(fn=cmd_doctor)
    u = sub.add_parser("up", help="create or update the lab")
    u.add_argument("--side", choices=["server"],
                   help="topology split: create the server cluster (run it on the server machine)")
    u.add_argument("--address", metavar="IP",
                   help="--side server: the address of this machine as the clients machine reaches it")
    u.add_argument("--clients-address", metavar="IP",
                   help="--side server: the address of the clients machine (its registry has the images)")
    u.set_defaults(fn=cmd_up)

    d = sub.add_parser("deploy", help="deploy an application")
    d.add_argument("application", help="name (targets/<name>.yaml) or path of the application file")
    d.add_argument("--jar", help="use this JAR instead of the one configured in the application file")
    d.add_argument("--replicas", type=int, help="number of replicas (overrides runtime.replicas)")
    d.add_argument("--restart", action="store_true", help="restart the JVM even if nothing changed")
    d.set_defaults(fn=cmd_deploy)

    v = sub.add_parser("validate", help="check plans without a cluster")
    v.add_argument("plans", nargs="*", help="files or folders (default: scenarios/)")
    v.add_argument("--application", help="show the objectives of this application (default: the deployed one)")
    v.add_argument("--generators", type=int, help="number of generators (default: automatic)")
    v.add_argument("--show", action="store_true", help="show the thread groups, requests and data files")
    v.add_argument("--json", action="store_true", help="machine-readable result on stdout (for CI)")
    v.set_defaults(fn=cmd_validate)

    r = sub.add_parser("run", help="run plans (files or folders; default: scenarios/)")
    r.add_argument("plans", nargs="*", help="files or folders (default: scenarios/)")
    r.add_argument("--application", help="default: the application that is deployed")
    r.add_argument("--generators", default="auto", help="generators that divide the load; default: auto")
    r.add_argument("--tag", help="label added to the run name, for example v1.2 or pool-20")
    r.add_argument("--prop", action="append", metavar="NAME=VALUE",
                   help="JMeter property passed to every generator (-JNAME=VALUE); repeatable")
    r.add_argument("--no-reset", action="store_true", help="do not restore the database before each plan")
    r.add_argument("--fresh", action="store_true", help="restart the application (cold JVM) before each plan")
    r.add_argument("--keep-job", action="store_true", help="keep the generator pods (debugging)")
    r.add_argument("--open", action="store_true", help="open the results page when finished")
    r.add_argument("--baseline", metavar="RUN",
                   help="earlier run to compare with: worse latency or errors than it fail the plan")
    r.add_argument("--no-jmeter-report", action="store_true", help="skip the JMeter HTML report (faster)")
    r.add_argument("--no-autostop", action="store_true",
                   help="do not stop the test when the server fails (autostop in config/lab.yaml)")
    r.set_defaults(fn=cmd_run)

    st = sub.add_parser("stress", help="stress test with the load set live on the control panel")
    st.add_argument("plan", help="a plan of `morfeo jmeter --mode live`")
    st.add_argument("--endpoint", metavar="ENDPOINT",
                    help="force only this endpoint (for example 'POST /api/retirada' or 'retirada'); default: all "
                         "the traffic, with the share of the logs")
    st.add_argument("--application", help="default: the application that is deployed")
    st.add_argument("--generators", default="auto",
                    help="generators that share the users (each thread of a generator is one user; the threads come "
                         "from its memory, see resources); auto means 1 here: ask for more when the panel says the "
                         "generators are the limit")
    st.add_argument("--max-users", type=int, metavar="N",
                    help="the most users at once (default: as many as fit in the memory of the generators); fewer "
                         "threads use less memory")
    st.add_argument("--tag", help="label added to the run name (default: stress)")
    st.add_argument("--prop", action="append", metavar="NAME=VALUE",
                    help="JMeter property passed to every generator (-JNAME=VALUE); repeatable")
    st.add_argument("--auto", action="store_true",
                    help="automatic staircase: from --start users, add --step users every --hold seconds until the "
                         "server breaks (the users in sessions, or the dedicated users of --endpoint)")
    st.add_argument("--start", type=int, help="--auto: users at once of the first step (100)")
    st.add_argument("--step", type=int, help="--auto: users added at every step (100)")
    st.add_argument("--hold", type=float, help="--auto: seconds each step lasts (60)")
    st.add_argument("--max-error-pct", type=float,
                    help="--auto: the server breaks above this %% of server errors for 10 s (5)")
    st.add_argument("--max-p95-ms", type=float,
                    help="--auto: ... or above this p95 for 10 s (default: the p95 objective of the application)")
    st.add_argument("--autostop", action="store_true",
                    help="stop the test when the server fails (off by default: the point is to push it)")
    st.add_argument("--keep-job", action="store_true", help="keep the generator pods (debugging)")
    st.add_argument("--open", action="store_true", help="open the results page when finished")
    st.add_argument("--no-jmeter-report", action="store_true", help="skip the JMeter HTML report (faster)")
    st.set_defaults(fn=cmd_stress)

    sp = sub.add_parser("stop", help="stop the running test; the results so far are kept")
    sp.add_argument("--reason", help="why, shown in the report and in Grafana")
    sp.set_defaults(fn=cmd_stop)
    sub.add_parser("kill", help="emergency: kill the load generators at once; the results are lost").set_defaults(fn=cmd_kill)

    o = sub.add_parser("open", help="open results in the browser")
    o.add_argument("what", nargs="?", help="empty = last run · <run-id> · history · grafana")
    o.set_defaults(fn=cmd_open)

    rp = sub.add_parser("report", help="rebuild the result pages from the raw data")
    rp.add_argument("folder", nargs="?", help="results/<run> or results/<run>/<scenario>")
    rp.add_argument("--application", help="evaluate again with the current objectives of this application")
    rp.add_argument("--history", action="store_true", help="only rebuild results/index.html")
    rp.set_defaults(fn=cmd_report)

    c = sub.add_parser("compare", help="compare runs (the first one is the baseline)")
    c.add_argument("runs", nargs="+", help="results/<run>[/<scenario>] or just <run-id>")
    c.add_argument("--scenario", help="plan name, when the run has several")
    c.add_argument("--names", help="comma-separated names, for example v1,v2")
    c.add_argument("--open", action="store_true", help="open the comparison in the browser")
    c.set_defaults(fn=cmd_compare)

    sub.add_parser("status", help="lab status").set_defaults(fn=cmd_status)
    sub.add_parser("dashboard", help="forward Grafana, Prometheus and the application to localhost"
                   ).set_defaults(fn=cmd_dashboard)
    dn = sub.add_parser("down", help="remove the application and the generators (or the whole lab)")
    dn.add_argument("--destroy", action="store_true", help="delete the kind cluster (or the lab namespaces)")
    dn.add_argument("--side", choices=["server"], help="topology split: the server cluster (on the server machine)")
    dn.set_defaults(fn=cmd_down)

    rs = sub.add_parser(
        "resources", help="show or set the CPU and memory of the lab",
        description="Without options: what the application, its database and each load generator will use, where "
                    "each value comes from and whether the lab fits in Docker. With options: save new values in "
                    "config/resources.yaml (local to this machine), applied on top of lab.yaml and "
                    "targets/<application>.yaml. The application takes them at the next deploy, the generators at "
                    "the next run or stress. CPU and memory are set as both request and limit.",
        epilog="examples:\n"
               "  morfeo-lab resources\n"
               "  morfeo-lab resources --app-cpu 2 --app-memory 2Gi\n"
               "  morfeo-lab resources --gen-cpu 4 --gen-memory 4Gi --gen-heap 3g\n"
               "  morfeo-lab resources --docker-memory 12GB          (Windows, WSL 2)\n"
               "  morfeo-lab resources --reset")
    rs.add_argument("--application", help="default: the deployed application, or the only one in targets/")
    rs.add_argument("--app-cpu", metavar="CPU", help="CPUs of the application, for example 2 or 1500m")
    rs.add_argument("--app-memory", metavar="MEM", help="memory of the application, for example 2Gi")
    rs.add_argument("--db-cpu", metavar="CPU", help="CPUs of its database (PostgreSQL)")
    rs.add_argument("--db-memory", metavar="MEM", help="memory of its database (PostgreSQL)")
    rs.add_argument("--gen-cpu", metavar="CPU", help="CPUs of each load generator (JMeter)")
    rs.add_argument("--gen-memory", metavar="MEM", help="memory of each load generator")
    rs.add_argument("--gen-heap", metavar="SIZE", help="Java heap of JMeter, for example 3g (at most 80%% of --gen-memory)")
    rs.add_argument("--docker-memory", metavar="GB", help="memory of Docker (WSL 2, Windows), for example 12GB")
    rs.add_argument("--docker-cpus", type=int, metavar="N", help="CPUs of Docker (WSL 2, Windows)")
    rs.add_argument("--reset", action="store_true",
                    help="forget the values saved for the application and the generators (back to the YAML files)")
    rs.set_defaults(fn=cmd_resources)

    bd = sub.add_parser(
        "bundle", help="every image and the code in a folder, for machines without the internet",
        description="On a machine with the internet, write dist/morfeo-offline-<arch>/ (or under --out): every image "
                    "MORFEO uses for that architecture, the code (morfeo-src.zip), the JARs of the applications and "
                    "LEEME.txt. On the other machine, Docker is all that is needed: `morfeo load <folder>`.",
        epilog="examples:\n"
               "  morfeo-lab bundle                          (this machine's architecture)\n"
               "  morfeo-lab bundle --arch amd64,arm64       (Windows/Linux/Intel and Macs with Apple chips)")
    bd.add_argument("--arch", default=None, help="amd64, arm64 or both separated by a comma (default: this machine)")
    bd.add_argument("--out", metavar="FOLDER", help="where to write the folders (default: dist/ in the repository)")
    bd.set_defaults(fn=cmd_bundle)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    if not (sys.argv[1:] if argv is None else argv):
        print(parser.format_help(), end="")
        return 0
    args = parser.parse_args(argv)
    shell.VERBOSE = shell.VERBOSE or args.verbose
    try:
        lab = load_lab(args.config)
        if args.cmd in ("up", "deploy", "run", "stress") and lab["_resources"]:
            info(dim(f"CPU and memory set with {cmd_name()} resources ({resources_path().name}): see "
                     f"{cmd_name()} resources"))
        return args.fn(lab, args) or 0
    except LabError as e:
        error(str(e))
        return 2
    except KeyboardInterrupt:
        print()
        error("Interrupted")
        return 130
