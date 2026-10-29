"""The emergency button: kills the load generators at once, unlike `Stop the test`, which lets them finish.

  * `morfeo-lab up` deploys the button inside the cluster (deploy/killswitch/killswitch.py): the red button of the
    Grafana dashboards opens it, and it works even when the terminal that runs the test is gone;
  * `morfeo-lab kill` does the same from a terminal, with kubectl, when Grafana or the button cannot be reached.

Both leave the ConfigMap `morfeo-kill` in the generators namespace (who, when, which tests) before killing: the
`morfeo-lab run` that follows the test reads it to report a kill, not a generator that crashed.
"""
from __future__ import annotations

import hashlib
import json
import time

from .console import hint, info, ok, warn
from .errors import LabError
from .images import generator_image
from .kube import Kube, render
from .paths import DEPLOY
from .shell import cmd_name

SCRIPT = DEPLOY / "killswitch" / "killswitch.py"
MARKER = "morfeo-kill"
SELECTOR = "app.kubernetes.io/name=morfeo-generator"
NODE_PORT = 30072


class Killed(LabError):
    """The generators of the test were killed with the emergency button or `morfeo-lab kill`."""

    def __init__(self, by: str, at: float | None):
        self.by, self.at = by, at
        who = {"grafana": "the emergency button in Grafana", "terminal": f"{cmd_name()} kill"}.get(by, by)
        super().__init__(f"Killed with {who}: the load stopped at once and the results of this test are lost")


def kill_url(lab: dict, now: bool = False) -> str:
    return f"http://localhost:{lab['cluster']['ports']['kill']}/kill" + ("?now=1" if now else "")


def manifests(lab: dict, kube: Kube, image: str) -> tuple[str, str]:
    """The ConfigMap with the script (JSON, nothing to escape) and the rest of the button."""
    script = SCRIPT.read_text(encoding="utf-8")
    ns = lab["namespaces"]
    config_map = json.dumps({"apiVersion": "v1", "kind": "ConfigMap",
                             "metadata": {"name": "killswitch-script", "namespace": ns["monitoring"]},
                             "data": {"killswitch.py": script}})
    rest = render("k8s/killswitch.yaml.j2", ns=ns, image=image, node_selector=kube.node_selector("system"),
                  script_hash=hashlib.sha256(script.encode()).hexdigest()[:12])
    return config_map, rest


def deploy(lab: dict, kube: Kube, image_ref: str) -> bool:
    """Install or update the button; True when it is ready."""
    config_map, rest = manifests(lab, kube, image_ref)
    kube.apply(config_map)
    kube.apply(rest)
    res = kube.kubectl("rollout", "status", "deployment/killswitch", "-n", lab["namespaces"]["monitoring"],
                       "--timeout=180s", capture=True, quiet=True, check=False)
    return res.returncode == 0


def mapped(docker_port: str) -> bool:
    """A kind cluster created before the button existed does not publish its port (`docker port` of the
    control-plane node says it), and one created before 1.2.0 was final published it for the whole network."""
    return f"{NODE_PORT}/tcp -> 127.0.0.1:" in docker_port


# ------------------------------------------------------------------ the run that follows a test
def read_marker(kube: Kube, ns: str) -> dict | None:
    found = kube.try_json("configmap", MARKER, "-n", ns)
    return (found or {}).get("data") if found else None


def clear_marker(kube: Kube, ns: str):
    """Before a scenario starts: a kill of an earlier test is not a kill of this one. If it cannot be removed, a crash
    of this test could be reported as a kill: say so."""
    res = kube.kubectl("delete", "configmap", MARKER, "-n", ns, "--ignore-not-found", capture=True, quiet=True,
                       check=False)
    if res.returncode != 0:
        warn(f"Could not remove the mark of an earlier kill ({MARKER} in {ns}): a generator that fails in this test "
             "may be reported as killed")


def killed(kube: Kube, ns: str) -> Killed | None:
    data = read_marker(kube, ns)
    if not data:
        return None
    try:
        at = float(data.get("at", ""))
    except ValueError:
        at = None
    return Killed(data.get("by", "?"), at)


# ------------------------------------------------------------------ `morfeo-lab kill`
def kill_running(lab: dict) -> int:
    kube = Kube(lab)
    kube.require_cluster()
    ns = lab["namespaces"]["generators"]
    t0 = time.time()
    found = kube.try_json("pods", "-n", ns, "-l", SELECTOR)
    if found is None:
        raise LabError("Could not list the load generators: is the cluster reachable?")
    pods = [p for p in found.get("items", []) if p.get("status", {}).get("phase") not in ("Succeeded", "Failed")
            and not p["metadata"].get("deletionTimestamp")]
    if not pods:
        info("No test is running: there is nothing to kill")
        return 0
    labels = [p["metadata"].get("labels", {}) for p in pods]
    tests = sorted({(lb.get("morfeo.io/run", "?"), lb.get("morfeo.io/scenario", "?")) for lb in labels})
    jobs = sorted({lb["job-name"] for lb in labels if lb.get("job-name")})
    marker = json.dumps({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": MARKER, "namespace": ns},
                         "data": {"at": f"{t0:.3f}", "by": "terminal", "tests": json.dumps(tests),
                                  "pods": json.dumps([p["metadata"]["name"] for p in pods])}})
    kube.apply(marker)
    if jobs:
        kube.kubectl("delete", "job", *jobs, "-n", ns, "--cascade=orphan", "--ignore-not-found", "--wait=false",
                     capture=True, quiet=True, check=False)
    res = kube.kubectl("delete", "pod", *[p["metadata"]["name"] for p in pods], "-n", ns, "--grace-period=0",
                       "--force", "--ignore-not-found", "--wait=false", capture=True, quiet=True, check=False)
    if res.returncode != 0:
        raise LabError("Could not delete the generators:\n" + (res.stderr or "").strip()[-600:])
    for run_id, scenario in tests:
        ok(f"Killed: {scenario} (run {run_id}) in {int((time.time() - t0) * 1000)} ms")
    warn("The results of the killed test are lost; the terminal that ran it reports the kill")
    hint(f"To stop a test keeping its results, use {cmd_name()} stop instead")
    return 0
