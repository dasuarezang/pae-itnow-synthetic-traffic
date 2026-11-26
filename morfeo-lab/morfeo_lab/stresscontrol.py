"""Stress tests regulated live (`morfeo-lab stress`): the control panel and what the lab prepares for it.

  * `morfeo-lab up` deploys the panel inside the cluster (deploy/stresscontrol/stresscontrol.py, on
    http://localhost:<cluster.ports.control>); the generators read from it the users at once;
  * a stress plan is a plan of `morfeo jmeter --mode live`: it carries the normal traffic of the logs (x1), its
    endpoints and the accounts it needs (`vivo` in the model of the plan);
  * before the test the lab adds those accounts to the database with the `stress_seed_sql` of the application, and
    tells the panel which test is running and with how many users it starts.

Nothing here knows the application: the endpoints, the normal traffic and the number of accounts come from the plan,
that is from the logs, and the SQL that creates accounts from the application file.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

from . import brand
from .console import warn
from .errors import LabError
from .kube import Kube, render
from .paths import DEPLOY
from .units import parse_memory

SCRIPT = DEPLOY / "stresscontrol" / "stresscontrol.py"
NODE_PORT = 30073
MODEL_VAR = "morfeo_modelo"
POOL_PREFIX, RICH_PREFIX = "mjpool", "mjrich"   # the defaults of the plan (properties pool_prefix and rich_prefix)


def panel_url(lab: dict) -> str:
    return f"http://localhost:{lab['cluster']['ports']['control']}/"


def control_url(lab: dict) -> str:
    """Where the generators read the users at once, inside the cluster."""
    return f"http://stress-control.{lab['namespaces']['monitoring']}.svc.cluster.local:8080"


def manifests(lab: dict, kube: Kube, image: str) -> tuple[str, str]:
    script = SCRIPT.read_text(encoding="utf-8")
    ns = lab["namespaces"]
    config_map = json.dumps({"apiVersion": "v1", "kind": "ConfigMap",
                             "metadata": {"name": "stress-control-script", "namespace": ns["monitoring"]},
                             "data": {"stresscontrol.py": script, "logo.svg": brand.logo_svg()}})
    prometheus = f"http://prometheus.{ns['monitoring']}.svc.cluster.local:9090" if lab["monitoring"]["enabled"] else ""
    rest = render("k8s/stresscontrol.yaml.j2", ns=ns, image=image, node_selector=kube.node_selector("system"),
                  prometheus_url=prometheus, script_hash=hashlib.sha256((script + brand.logo_svg()).encode()).hexdigest()[:12])
    return config_map, rest


def deploy(lab: dict, kube: Kube, image_ref: str) -> bool:
    """Install or update the panel; True when it is ready."""
    config_map, rest = manifests(lab, kube, image_ref)
    kube.apply(config_map)
    kube.apply(rest)
    res = kube.kubectl("rollout", "status", "deployment/stress-control", "-n", lab["namespaces"]["monitoring"],
                       "--timeout=180s", capture=True, quiet=True, check=False)
    return res.returncode == 0


def mapped(docker_port: str) -> bool:
    """A kind cluster created before the panel existed does not publish its port (`docker port` says it)."""
    return f"{NODE_PORT}/tcp -> 127.0.0.1:" in docker_port


# ------------------------------------------------------------------ the plan
def live_section(plan: Path) -> dict:
    """The `vivo` section of a plan of `morfeo jmeter --mode live`: normal traffic, endpoints and accounts."""
    try:
        root = ET.parse(plan).getroot()
    except (ET.ParseError, OSError) as e:
        raise LabError(f"{plan.name}: cannot read the plan ({e})") from None
    for arg in root.iter("elementProp"):
        if arg.get("name") == MODEL_VAR:
            value = next((p.text for p in arg if p.get("name") == "Argument.value"), None)
            try:
                vivo = json.loads(value or "{}").get("vivo")
            except json.JSONDecodeError:
                vivo = None
            if vivo:
                groups = list(root.iter("ThreadGroup"))
                threads = next((p.text for p in groups[0] if p.get("name") == "ThreadGroup.num_threads"), None) \
                    if groups else None
                vivo["_threads"] = int(threads) if threads and threads.isdigit() else None
                return vivo
            break
    raise LabError(f"{plan.name} is not a stress plan: generate one with\n"
                   "  morfeo jmeter build\\profile.json build\\endpoints.json --requests build\\requests.csv "
                   "--mode live -o scenarios\\stress.jmx")


def is_live(plan: Path) -> bool:
    try:
        live_section(plan)
    except LabError:
        return False
    return True


def endpoint_index(vivo: dict, name: str) -> int:
    """The endpoint `--endpoint` names, by its id ("POST /api/retirada") or a unique part of it ("retirada")."""
    wanted = " ".join(name.split()).lower()
    names = [d["nombre"] for d in vivo["dedicadas"]]
    exact = [i for i, n in enumerate(names) if n.lower() == wanted]
    found = exact or [i for i, n in enumerate(names) if wanted in n.lower()]
    if len(found) == 1:
        return vivo["dedicadas"][found[0]]["estado"]
    what = "is ambiguous" if found else "is not an endpoint of the plan"
    raise LabError(f"--endpoint '{name}' {what}. The endpoints of the plan are:\n  " + "\n  ".join(names))


# ------------------------------------------------------------------ the accounts
def seed_sql(pg: dict | None, vivo: dict, app: str) -> str:
    """The SQL that adds the accounts of the plan, from the `stress_seed_sql` template of the application."""
    template = (pg or {}).get("stress_seed_sql")
    if not template:
        raise LabError(f"The application '{app}' has no dependencies.postgres.stress_seed_sql: the stress test needs "
                       "it to add the accounts of the plan to the database (see docs/TARGETS.md).")
    values = {"pool_prefix": POOL_PREFIX, "pool": vivo["pool"], "pool_width": vivo.get("pool_ancho", 4),
              "rich_prefix": RICH_PREFIX, "rich": vivo.get("ricos", 0), "rich_width": vivo.get("rico_ancho", 4)}
    try:
        return str(template).format(**values)
    except (KeyError, IndexError, ValueError) as e:
        raise LabError(f"stress_seed_sql of '{app}': unknown or broken placeholder ({e}); the ones there are: "
                       + ", ".join("{" + k + "}" for k in values)) from None


# ------------------------------------------------------------------ talking to the panel
_POST = ("import sys, urllib.error, urllib.request\n"
         "req = urllib.request.Request('http://127.0.0.1:8080' + sys.argv[1], data=sys.argv[2].encode(), "
         "headers={'Content-Type': 'application/json'})\n"
         "try:\n"
         "    print(urllib.request.urlopen(req, timeout=10).read().decode())\n"
         "except urllib.error.HTTPError as e:\n"
         "    print(e.read().decode())\n"
         "    sys.exit(3)\n")


def _post(lab: dict, kube: Kube, path: str, body: dict) -> dict:
    """From inside the panel's pod: works the same with kind and with any other cluster."""
    res = kube.kubectl("exec", "-n", lab["namespaces"]["monitoring"], "deployment/stress-control", "--", "python3",
                       "-c", _POST, path, json.dumps(body), capture=True, quiet=True, check=False, timeout=30)
    if res.returncode == 3:   # the panel answered, and refused: say why
        try:
            reason = json.loads(res.stdout or "{}").get("error")
        except json.JSONDecodeError:
            reason = None
        raise LabError("The stress control panel refused the test: " + (reason or (res.stdout or "").strip()[-400:]))
    if res.returncode != 0:
        raise LabError("The stress control panel does not answer. Run `morfeo-lab up` to install it.\n"
                       + (res.stderr or "").strip()[-400:])
    return json.loads(res.stdout or "{}")


def configure(lab: dict, kube: Kube, *, vivo: dict, run_id: str, scenario: str, mode: str, global_mult: float,
              endpoints: dict[int, float], threads: int | None, changes: list | None = None, auto: dict | None = None,
              auto_state: dict | None = None) -> dict:
    return _post(lab, kube, "/api/configure", {"vivo": vivo, "run": run_id, "scenario": scenario, "mode": mode,
                                               "global": global_mult, "endpoints": endpoints, "threads": threads,
                                               "changes": changes or [], "auto": auto, "auto_state": auto_state})


OUTCOMES = {"break": "the server broke", "generator_limit": "the generators are the limit, not the server"}


def outcome_reason(auto: dict) -> str:
    """The sentence of the stop request: why the automatic staircase stopped the test."""
    d = auto.get("detail") or {}
    if auto["outcome"] == "break":
        return (f"Breaking point with {auto['level']:,.0f} users at once: {break_cause(d)}"
                + (f"; last healthy step {d['last_healthy_level']:,.0f} users"
                   if d.get("last_healthy_level") is not None else ""))
    return (f"The generators are the limit: the server was healthy with {auto['level']:,.0f} users, and the next step "
            f"needs {d.get('users_needed') or 0:,.0f} users at once; the generators can have {d.get('threads') or 0:,} "
            "(use more --generators)")


# Memory of one JMeter user (thread) of a live plan, and of the JVM itself: measured on 12 Nov 2026, 2,350 users of a
# generator used 1.88 GiB. A generator gets as many users as fit in MEMORY_SHARE of its memory.
USER_MEMORY = 0.8 * 2**20
JVM_MEMORY = 300 * 2**20
MEMORY_SHARE = 0.85
MIN_LIVE_THREADS, MAX_LIVE_THREADS = 50, 20_000


def live_threads(lab: dict, generators: int, max_users: int | None = None) -> int:
    """The threads of each generator for a live plan: one per user, as many as fit in its memory; with `max_users`,
    no more than those users shared by the generators."""
    room = parse_memory(lab["generators"]["memory"]) * MEMORY_SHARE - JVM_MEMORY
    fit = int(max(MIN_LIVE_THREADS, min(MAX_LIVE_THREADS, room // USER_MEMORY)))
    if max_users:
        fit = min(fit, max(1, math.ceil(max_users / max(1, generators))))
    return fit


def users_x1(vivo: dict) -> float:
    """Users at once with the normal traffic of the logs (Little's law), from the plan or from its sessions."""
    if vivo.get("usuarios_x1") is not None:
        return float(vivo["usuarios_x1"])
    return float(vivo.get("sesiones_s", 0.0)) * float(vivo.get("sesion_s", 0.0))


def break_cause(d: dict) -> str:
    """What the server did at its breaking point, from the detail of the staircase."""
    if d.get("cause") == "no_answers":
        return f"no answers for 10 s while {d.get('users') or 0:,.0f} users waited"
    p95 = f", p95 {d['p95_ms']:.0f} ms" if d.get("p95_ms") is not None else ""
    fail = f"{d['fail_pct']:.2f} % server errors" if d.get("fail_pct") is not None else "no data"
    return fail + p95


class Keeper:
    """Keeps the panel configured while a test runs. A panel that comes back empty (a new pod: the eviction of its
    node, `up` run again) is configured again with the last users and the whole history the lab saw. The
    generators keep the last users meanwhile, so the load does not stop."""
    EVERY_S = 3
    CHANGES_EVERY = 4   # the whole history of the sliders, every 4 looks (it only matters to restore a panel)

    def __init__(self, lab: dict, kube: Kube, on_outcome=None, **cfg):
        """`on_outcome(auto) -> bool`: called when the automatic staircase ends with a break or the generator limit,
        again on the next looks until it returns True (the stop was accepted)."""
        self.lab, self.kube, self.cfg, self.on_outcome = lab, kube, cfg, on_outcome
        self.seen: tuple[float, dict, list, dict | None] | None = None
        self.outcome: dict | None = None
        self.restored = 0
        self.looks = 0
        self.tries, self.wait = 0, 0   # a stop not accepted yet: the next try after 1, 2, 4, then every 8 looks
        self.manual_told = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Keeper":
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=30)

    def check(self):
        st = status(self.lab, self.kube)
        if not isinstance(st, dict):
            return
        if st.get("configured") and st.get("running") and st.get("run") == self.cfg["run_id"]:
            changes = self.seen[2] if self.seen else []
            if self.looks % self.CHANGES_EVERY == 0:
                got = status(self.lab, self.kube, "/api/changes")
                changes = got if isinstance(got, list) else changes
            self.looks += 1
            # the status lists the endpoints as rows of the panel, each with its users
            self.seen = (st["global"], {int(r["index"]): r["multiplier"] for r in st["endpoints"] if r.get("multiplier")},
                         changes, st.get("auto"))
            auto = st.get("auto") or {}
            if auto.get("outcome") == "manual" and not self.manual_told:
                self.manual_told = True
                level = (auto.get("detail") or {}).get("level", auto.get("level")) or 0
                warn(f"The control panel was moved at {level:,.0f} users: the automatic staircase stopped there and "
                     "the load is now set by hand. Stop ends the test (the steps so far are in the breaking-point "
                     "report).")
            if self.outcome is None and auto.get("outcome") in OUTCOMES:
                # only once the stop is accepted: before the scenario runs it is not yet, and a later look tries again
                if self.wait > 0:
                    self.wait -= 1
                elif self.on_outcome is None or self.on_outcome(auto):
                    self.outcome = auto
                else:
                    self.wait = min(2 ** self.tries, 8) - 1
                    self.tries += 1
        elif self.seen is not None:
            g, eps, changes, auto = self.seen
            configure(self.lab, self.kube, **{**self.cfg, "global_mult": g, "endpoints": eps, "auto": None},
                      changes=changes, auto_state=auto)
            self.restored += 1

    def _run(self):
        while not self._stop.wait(self.EVERY_S):
            try:
                self.check()
            except Exception:   # never let the keeper break the test
                pass


_GET = ("import sys, urllib.request\n"
        "print(urllib.request.urlopen('http://127.0.0.1:8080' + sys.argv[1], timeout=10).read().decode())\n")


def status(lab: dict, kube: Kube, path: str = "/api/status") -> dict | list | None:
    res = kube.kubectl("exec", "-n", lab["namespaces"]["monitoring"], "deployment/stress-control", "--", "python3",
                       "-c", _GET, path, capture=True, quiet=True, check=False, timeout=30)
    try:
        return json.loads(res.stdout) if res.returncode == 0 else None
    except json.JSONDecodeError:
        return None


def idle(lab: dict, kube: Kube) -> dict | None:
    try:
        return _post(lab, kube, "/api/idle", {})
    except LabError:
        return None
