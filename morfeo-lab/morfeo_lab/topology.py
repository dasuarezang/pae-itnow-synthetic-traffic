"""Where each part of the lab runs: one cluster (topology: single) or two clusters on two machines (topology: split).

With `split` the load and the server are apart, as a client asked: the generators never share a CPU, a memory or a
Docker with the application.

  clients  (this machine, where the commands run)    the cluster of `cluster:` in lab.yaml
           JMeter, the stress control panel, the emergency button, Prometheus and Grafana, the image registry
  server   (another machine of the network)          the cluster of `split.server`
           the application, its database and their own Prometheus

How the two meet, all through ports of the server machine (`split.server.ports`, open in its firewall):
  * the generators send their requests to http://<address>:<app>          (a NodePort of the application)
  * the lab commands drive the server cluster through https://<address>:<api> with the access file that
    `up --side server` writes there (`split.server.kubeconfig`, copied to this machine)
  * the Prometheus of the clients copies the series of the Prometheus of the server (federation, every scrape
    interval) from http://<address>:<prometheus>. Grafana, the reports and the breaking-point analysis keep reading
    one Prometheus, and the server keeps its own history.
  * images built here (the application, its agents) are pushed to a registry on this machine
    (localhost:<registry>); the server cluster pulls them from http://<clients address>:<registry>.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import container
from .config import SERVICE
from .errors import LabError
from .paths import ROOT
from .shell import cmd_name, out, run

SERVER, CLIENTS = "server", "clients"
SAME_MACHINE = "host.docker.internal"   # both clusters on one machine (tests, a laptop demo of the split)
REGISTRY_CONTAINER = "morfeo-registry"
REGISTRY_IMAGE = "registry:2.8.3"
APP_NODE_PORT = 30070          # deploy/k8s/app.yaml.j2
# the server machine is on the local network: never through a proxy of this machine (HTTP_PROXY, Windows settings)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PROMETHEUS_NODE_PORT = 30090   # deploy/monitoring/stack.yaml.j2


def split(lab: dict) -> bool:
    return lab.get("topology") == "split"


def server_cfg(lab: dict) -> dict:
    return lab["split"]["server"]


def address(lab: dict) -> str:
    """The address of the server machine, as this machine and the pods of the clients cluster reach it."""
    a = server_cfg(lab).get("address")
    if not a:
        raise LabError("topology is split but split.server.address is empty.\n"
                       "Write the IP of the server machine in config/lab.yaml (on Windows, `ipconfig` on that machine "
                       f"shows it), or {SAME_MACHINE} to try both clusters on this machine.")
    return str(a).strip()


def kubeconfig_path(lab: dict) -> Path:
    p = Path(server_cfg(lab)["kubeconfig"])
    return p if p.is_absolute() else ROOT / p


def app_url(lab: dict, scheme: str = "http", port: int = 8080) -> str:
    """Where the generators send their requests: the service of the application in the same cluster, or the port the
    server machine publishes."""
    if split(lab):
        return f"{scheme}://{address(lab)}:{server_cfg(lab)['ports']['app']}"
    return f"{scheme}://{SERVICE}.{lab['namespaces']['app']}.svc.cluster.local:{port}"


def target_url(lab: dict, t) -> str:
    return app_url(lab, t.scheme, t.port)


def federation_target(lab: dict) -> str:
    """host:port of the Prometheus of the server, for the federation job of the Prometheus of the clients."""
    return f"{address(lab)}:{server_cfg(lab)['ports']['prometheus']}"


def server_prometheus_url(lab: dict) -> str:
    return f"http://{federation_target(lab)}"


# ---------------------------------------------------------------- the image registry (on the clients machine)
def registry_port(lab: dict) -> int:
    return int(lab["split"]["registry"]["port"])


def registry_push_host(lab: dict) -> str:
    """The name images get to be pushed (by the Docker of this machine) and pulled (the server mirrors it)."""
    return f"localhost:{registry_port(lab)}"


def _registry_api(lab: dict) -> str:
    # inside the MORFEO image `localhost` is the container: the registry joins the kind network and is reached by name
    return f"http://{REGISTRY_CONTAINER}:5000" if container.active() else f"http://localhost:{registry_port(lab)}"


def registry_running() -> bool:
    return out(["docker", "inspect", "-f", "{{.State.Running}}", REGISTRY_CONTAINER], check=False) == "true"


def ensure_registry(lab: dict) -> bool:
    """Start the registry (once; Docker restarts it with the machine). True when it was started now."""
    if registry_running():
        return False
    exists = run(["docker", "inspect", REGISTRY_CONTAINER], check=False, capture=True, quiet=True).returncode == 0
    if exists:
        res = run(["docker", "start", REGISTRY_CONTAINER], check=False, capture=True, quiet=True)
    else:
        res = run(["docker", "run", "-d", "--restart=always", "--name", REGISTRY_CONTAINER,
                   "-p", f"0.0.0.0:{registry_port(lab)}:5000", REGISTRY_IMAGE],
                  check=False, capture=True, quiet=True, timeout=600)
    if res.returncode != 0:
        raise LabError(f"Could not start the image registry ({REGISTRY_CONTAINER}):\n"
                       + (res.stderr or res.stdout or "").strip()[-400:]
                       + f"\nIs port {registry_port(lab)} free? Change split.registry.port in config/lab.yaml.")
    # the lab process inside the MORFEO image reaches it by name on the kind network
    run(["docker", "network", "connect", "kind", REGISTRY_CONTAINER], check=False, capture=True, quiet=True)
    return True


def in_registry(lab: dict, image: str) -> bool:
    """Whether `image` (repo:tag, without the registry) is in the registry."""
    repo, _, tag = image.rpartition(":")
    req = urllib.request.Request(f"{_registry_api(lab)}/v2/{repo}/manifests/{tag}", method="HEAD", headers={
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, "
                  "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"})
    try:
        with _OPENER.open(req, timeout=5) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


# ---------------------------------------------------------------- the server cluster, on the server machine
def mirror_hosts_toml(lab: dict, clients_address: str) -> str:
    """containerd configuration of the server nodes: `localhost:<registry>` is the registry of the clients machine."""
    return (f'server = "http://{clients_address}:{registry_port(lab)}"\n\n'
            f'[host."http://{clients_address}:{registry_port(lab)}"]\n'
            '  capabilities = ["pull", "resolve"]\n'
            '  skip_verify = true\n')


def external_kubeconfig(raw: str, server_address: str, api_port: int) -> str:
    """The kubeconfig kind writes, pointing at the server machine as the clients machine reaches it."""
    fixed, n = re.subn(r"(server:\s*)https://[^\s]+", rf"\1https://{server_address}:{api_port}", raw)
    if not n:
        raise LabError("The kubeconfig of the server cluster has no server address")
    return fixed


def remote_reachable(url: str, timeout: float = 4) -> bool:
    try:
        with _OPENER.open(url, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True   # it answered
    except (urllib.error.URLError, OSError):
        return False


def server_time_offset(lab: dict) -> float | None:
    """Seconds the clock of the server machine is ahead of this one (its Prometheus `time()`), or None."""
    import time
    try:
        t0 = time.time()
        with _OPENER.open(f"{server_prometheus_url(lab)}/api/v1/query?query=time()", timeout=4) as r:
            data = json.loads(r.read())
        t1 = time.time()
        return float(data["data"]["result"][0]) - (t0 + t1) / 2
    except (urllib.error.URLError, OSError, KeyError, IndexError, ValueError, TypeError):
        return None


def firewall_command(ports: list[int], name: str, remote: str | None = None) -> str:
    """The Windows firewall rule that opens `ports`; with `remote`, only to that address (the other machine)."""
    only = f" remoteip={remote}" if remote and remote != SAME_MACHINE else ""
    return (f'netsh advfirewall firewall add rule name="{name}" dir=in action=allow protocol=TCP '
            f'localport={",".join(str(p) for p in ports)}{only}')


def server_side_hint(lab: dict) -> str:
    return (f"On the server machine: {cmd_name()} up --side server --address <its IP> --clients-address <IP of this "
            f"machine>, then copy its {server_cfg(lab)['kubeconfig']} to the same path here")
