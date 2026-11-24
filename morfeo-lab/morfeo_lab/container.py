"""The lab running inside the MORFEO tools image (docker/Dockerfile at the root of the repository).

The launchers (`morfeo.ps1`, `morfeo`) start that image with the Docker of the machine (its socket) and the repository
mounted, so kind creates the cluster in the Docker of the machine exactly as without the image. Two things change
inside the container, and only these:

  * `localhost` is the container, not the machine. The container joins the `kind` Docker network and reaches the
    cluster by the names of its nodes: the Kubernetes API at <cluster>-control-plane:6443 (an *internal* kubeconfig,
    written here) and Prometheus at its NodePort on that node. The addresses a person opens in the browser
    (Grafana on localhost:3000, the stop page, the buttons) stay as they are: they are ports of the machine.
  * the stop page that `run` serves must listen on every interface of the container, so that the port the launcher
    publishes on 127.0.0.1 of the machine reaches it.

`MORFEO_CONTAINER=1` is set by the image.
"""
from __future__ import annotations

import os

from .shell import out, run

PROMETHEUS_NODE_PORT = 30090   # deploy/kind/cluster.yaml.j2
_kubeconfig_done: set[str] = set()


def active() -> bool:
    return os.environ.get("MORFEO_CONTAINER") == "1"


def node_host(lab: dict, name: str | None = None) -> str | None:
    """The name the container reaches the cluster by (kind only), or None outside the image."""
    if not active() or lab["cluster"]["provider"] != "kind":
        return None
    return f"{name or lab['cluster']['name']}-control-plane"


def ensure_kubeconfig(lab: dict, force: bool = False, name: str | None = None) -> None:
    """Inside the image, point kubectl at the kind cluster through the `kind` network (the kubeconfig kind writes
    uses 127.0.0.1 of the machine, which the container cannot reach). Once per process, or again with `force`
    right after the cluster is created. `name`: another kind cluster of this machine (the server cluster of a split
    lab, on the server machine)."""
    name = name or lab["cluster"]["name"]
    if not node_host(lab, name) or (name in _kubeconfig_done and not force):
        return
    if name not in out(["kind", "get", "clusters"], check=False).split():
        return   # not created yet: `up` calls this again after creating it
    run(["kind", "export", "kubeconfig", "--internal", "--name", name], check=False, capture=True, quiet=True)
    _kubeconfig_done.add(name)


def prometheus_urls(lab: dict) -> list[str]:
    """Where the lab process finds Prometheus without a port-forward: the NodePort kind publishes on the machine, or,
    inside the image, the same NodePort on the node."""
    host = node_host(lab)
    if host:
        return [f"http://{host}:{PROMETHEUS_NODE_PORT}"]
    return [f"http://localhost:{lab['cluster']['ports']['prometheus']}"]


def listen_address() -> str:
    """Where the stop page of `run` listens: 127.0.0.1 on the machine; every interface inside the image, whose port
    the launcher publishes on 127.0.0.1 of the machine only."""
    return "0.0.0.0" if active() else "127.0.0.1"
