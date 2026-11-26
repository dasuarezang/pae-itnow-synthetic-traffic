"""`morfeo-lab up | down | status | dashboard`: the lab infrastructure.

With `topology: split` (topology.py) the lab is two clusters on two machines: `up --side server` on the server
machine creates the server cluster once, and `up` on this machine (the clients) does everything else, on both."""
from __future__ import annotations

import contextlib
import hashlib
import tempfile
import time
from pathlib import Path

from . import container, killswitch, state, stresscontrol, topology
from . import dashboard as grafana_dashboard
from .console import dim, hint, info, kv, ok, step, table, task, warn
from .errors import LabError
from .images import AGENTS_DIR, GENERATOR_DIR, Images, agents_image, generator_image
from .kube import Kube, kubes, render
from .shell import cmd_name, out, require_tools, run, run_streaming
from .units import plural

POOLS = ("app", "generators", "system")   # system: Prometheus, Grafana and the database exporter
SIDE_POOLS = {"server": ("app", "system"), "clients": ("generators", "system")}
# the namespaces of each cluster with topology: split
SIDE_NAMESPACES = {"server": ("app", "monitoring"), "clients": ("generators", "monitoring")}


def tools_for(lab: dict) -> list[str]:
    return ["docker", "kubectl", *(["kind"] if lab["cluster"]["provider"] == "kind" else [])]


def ensure_lab_images(images: Images, lab: dict, quiet: bool = False):
    """Build what is missing and load again what the cluster lost. `quiet`: report only what changed.
    With two clusters, each gets its own: the generator (JMeter) the clients, the agents of the application the
    server."""
    side = images.kube.side if images.kube.split else None
    wanted = (
        ("Load generator", generator_image(lab), lambda i: images.build(
            i, GENERATOR_DIR, build_args={"JMETER_PLUGINS": ",".join(lab["generators"]["jmeter_plugins"])},
            label="Building the load generator (JMeter and plugins)", done="Load generator built")),
        ("Application agents", agents_image(), lambda i: images.build(
            i, AGENTS_DIR, label="Building the application agents (JMX metrics and profiler)",
            done="Application agents built")),
    )
    if side:
        wanted = wanted[:1] if side == "clients" else wanted[1:]
    if not quiet and side != "server" and not images.exists_locally(generator_image(lab)):
        info("The first build downloads JMeter and its plugins (about 100 MB) and checks them with a short test.")
    for name, image, build in wanted:
        changed = images.ensure(image, lambda i=image, b=build: b(i), name=f"{name.lower()} image")
        if not quiet and not changed:
            ok(f"{name} up to date  {dim(image)}")


def _check_pools(kube: Kube):
    """With separate node pools, every pool needs a node. kind creates them; on an existing cluster they are
    explained instead of guessed."""
    nodes = kube.nodes()
    pools = {n["metadata"].get("labels", {}).get("morfeo.io/pool") for n in nodes}
    wanted = SIDE_POOLS[kube.side] if kube.split else POOLS
    missing = [p for p in wanted if p not in pools]
    if missing and kube.split:
        raise LabError(f"The {kube.side} cluster has no node for: {', '.join(missing)}. It was not created by this lab "
                       f"or by this version of it: recreate it ({cmd_name()} down --side {kube.side} --destroy, then "
                       f"{cmd_name()} up{' --side server' if kube.side == 'server' else ''}).")
    if missing and kube.provider != "kind":
        free = [n["metadata"]["name"] for n in nodes if not n["metadata"].get("labels", {}).get("morfeo.io/pool")]
        advice = ("Label the nodes (the application, the generators and the monitoring on different nodes), for example:\n"
                  + "".join(f"  kubectl label node {n} morfeo.io/pool={p} --overwrite\n"
                            for n, p in zip(free, missing, strict=False)))
        if len(free) < len(missing):
            advice = (f"The cluster has {plural(len(nodes), 'node', 'nodes')} and the pools need {len(POOLS)}; "
                      "there are not enough nodes to keep them apart.\n")
        raise LabError("cluster.pools is enabled, but no node is labelled for: " + ", ".join(missing) + ".\n" + advice
                       + "or set cluster.pools: false in config/lab.yaml (single-node or small clusters).")


def _create_kind(kube: Kube, c: dict, config: str | None = None, nodes: int | None = None):
    split = topology.split(kube.lab)
    config = config or render("kind/cluster.yaml.j2", cluster=c, split=split)
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as fh:
        fh.write(config)
    nodes = nodes or 1 + c["nodes"]["generators"] + (0 if split else c["nodes"]["app"])
    try:
        with task(f"Creating the cluster '{kube.cluster}' ({nodes} nodes)", done=f"Cluster '{kube.cluster}' created") as t:
            def on_line(line):
                clean = line.strip().lstrip("✓•✗ ").strip()
                if clean and not clean.startswith(("Set kubectl", "You can now", "kubectl cluster-info", "Have a ",
                                                   "Thanks for", "Not sure")):
                    t.detail = clean[:60]
            res = run_streaming(["kind", "create", "cluster", "--config", fh.name, "--wait", "180s"],
                                on_line=on_line, timeout=1200)
            if res.returncode != 0:
                raise LabError("Could not create the kind cluster:\n" + "\n".join(res.stdout.splitlines()[-12:])
                               + f"\nIf it was left half-created, run `kind delete cluster --name {kube.cluster}` "
                                 "and try again.")
        container.ensure_kubeconfig(kube.lab, force=True, name=kube.cluster)
    finally:
        Path(fh.name).unlink(missing_ok=True)


def _has_default_storage(kube: Kube) -> bool:
    return any(sc.get("metadata", {}).get("annotations", {}).get("storageclass.kubernetes.io/is-default-class") == "true"
               for sc in kube.get_json("storageclass").get("items", []))


def up(lab: dict):
    if topology.split(lab):
        return up_split(lab)
    require_tools(*tools_for(lab))
    kube = Kube(lab)
    images = Images(lab, kube)
    c, mon = lab["cluster"], lab["monitoring"]

    step("Cluster")
    if c["provider"] == "kind":
        if kube.cluster_exists():
            ok(f"Cluster '{kube.cluster}' is running")
            published = out(["docker", "port", f"{kube.cluster}-control-plane"], check=False)
            if not (killswitch.mapped(published) and stresscontrol.mapped(published)):
                warn(f"This cluster was created before the emergency button and the stress control panel as they "
                     f"are now: their pages are not published on localhost:{c['ports']['kill']} and "
                     f"{c['ports']['control']} only. Recreate the lab to get it ({cmd_name()} down --destroy, then "
                     f"{cmd_name()} up); meanwhile {cmd_name()} kill does the same from a terminal.")
        else:
            _create_kind(kube, c)
    else:
        kube.require_cluster()
        ok(f"Context '{kube.context}' · {plural(len(kube.nodes()), 'node', 'nodes')}")
        if not kube.pools:
            warn("cluster.pools is false: the application and the generators may share a node.\n"
                 "That is fine for functional tests; keep them apart to measure capacity.")
    if kube.pools:
        _check_pools(kube)
    kv("Image loader", images.loader)

    step("Namespaces")
    kube.apply(render("k8s/namespaces.yaml.j2", ns=lab["namespaces"]))
    ok(" · ".join(lab["namespaces"].values()))

    step("Lab images")
    ensure_lab_images(images, lab)

    _buttons(lab, kube, images)
    if mon["enabled"]:
        step("Monitoring")
        _monitoring(lab, kube, images, "all")

    step("Lab ready")
    access(lab, kube)
    hint(f"Next step: {cmd_name()} deploy <application>   (for example: {cmd_name()} deploy bank-api)")


def _buttons(lab: dict, kube: Kube, images: Images):
    """The emergency button and the stress control panel, next to the generators."""
    step("Emergency button")
    with task("Installing the button that kills JMeter", done="Emergency button installed"):
        ready = killswitch.deploy(lab, kube, images.ref(generator_image(lab)))
    with task("Installing the control panel of stress tests", done="Stress control panel installed"):
        panel_ready = stresscontrol.deploy(lab, kube, images.ref(generator_image(lab)))
    if panel_ready:
        ok(f"Stress control panel ready  {dim(stresscontrol.panel_url(lab))}")
    else:
        warn(f"The stress control panel is not ready: kubectl -n {lab['namespaces']['monitoring']} describe "
             "deployment/stress-control. Stress tests need it; the rest of the lab works without it.")
    if ready:
        ok(f"Emergency button ready  {dim(killswitch.kill_url(lab))}")
    else:
        warn(f"The emergency button is not ready: kubectl -n {lab['namespaces']['monitoring']} describe "
             f"deployment/killswitch. {cmd_name()} kill does the same from a terminal.")


def monitoring_manifest(lab: dict, kube: Kube, side: str, persistent: bool, dashboards_hash: str = "") -> str:
    """Prometheus (and Grafana, except on the server side) for one cluster. side: all, server or clients."""
    mon = lab["monitoring"]
    ctx = {"ns": lab["namespaces"], "mon": mon, "pools": kube.pools, "persistent": persistent,
           "dashboards_hash": dashboards_hash, "side": side,
           "federate": topology.federation_target(lab) if side == "clients" else ""}
    manifest = render("monitoring/stack.yaml.j2", config_hash="", **ctx)
    return render("monitoring/stack.yaml.j2", config_hash=hashlib.sha256(manifest.encode()).hexdigest()[:12], **ctx)


def _monitoring(lab: dict, kube: Kube, images: Images, side: str):
    mon = lab["monitoring"]
    grafana = mon["grafana"] and side != "server"
    for image in [mon["prometheus_image"], *([mon["grafana_image"]] if grafana else [])]:
        images.ensure_third_party(image)
    persistent = bool(mon["persistent"]) and _has_default_storage(kube)
    if mon["persistent"] and not persistent:
        warn(f"{kube.where.capitalize()} has no default StorageClass: Prometheus loses its history if its pod restarts")
    dashboards = grafana_dashboard.render_all(lab) if grafana else {}
    digest = hashlib.sha256("".join(dashboards.values()).encode()).hexdigest()[:12]
    kube.apply(monitoring_manifest(lab, kube, side, persistent, digest))
    if grafana:
        kube.apply(grafana_dashboard.config_map(lab, dashboards))
    ns = lab["namespaces"]["monitoring"]
    where = f" ({side})" if kube.split else ""
    for name in ("prometheus", *(("grafana",) if grafana else ())):
        with task(f"Starting {name.capitalize()}{where}", done=f"{name.capitalize()}{where} running"):
            res = kube.kubectl("rollout", "status", f"deployment/{name}", "-n", ns, "--timeout=300s",
                               capture=True, quiet=True, check=False)
        if res.returncode != 0:
            warn(f"{name.capitalize()}{where} is not ready: {(res.stderr or '').strip()[:200]}\n"
                 f"Details: kubectl{' --kubeconfig ' + kube.kubeconfig if kube.kubeconfig else ''}"
                 f"{' --context ' + kube.context if kube.context else ''} -n {ns} describe deployment/{name}")


def _namespaces(lab: dict, side: str | None) -> dict:
    ns = lab["namespaces"]
    return {k: v for k, v in ns.items() if side is None or k in SIDE_NAMESPACES[side]}


# ====================================================================== topology: split
def up_split(lab: dict):
    """On the clients machine: the clients cluster, the registry, the images, the buttons and the monitoring of
    both clusters. The server cluster must exist already (`up --side server` on the server machine)."""
    require_tools(*tools_for(lab))
    server, clients = kubes(lab)
    c, mon = lab["cluster"], lab["monitoring"]
    addr = topology.address(lab)

    step(f"Server cluster  {dim(addr)}")
    server.require_cluster()
    ok(f"Server cluster '{server.cluster}' reachable at {addr} · {plural(len(server.nodes()), 'node', 'nodes')}")
    _check_pools(server)

    step("Clients cluster")
    if clients.cluster_exists():
        ok(f"Cluster '{clients.cluster}' is running")
    else:
        _create_kind(clients, c)
    _check_pools(clients)

    step("Namespaces")
    for kube in (server, clients):
        names = _namespaces(lab, kube.side)
        kube.apply(render("k8s/namespaces.yaml.j2", ns=names))
        ok(f"{kube.side}: " + " · ".join(names.values()))

    step("Image registry")
    with task("Starting the image registry", done="Image registry running"):
        topology.ensure_registry(lab)
    kv("Registry", f"{topology.registry_push_host(lab)}   (the server cluster pulls from port "
                   f"{topology.registry_port(lab)} of this machine)")

    step("Lab images")
    clients_images, server_images = Images(lab, clients), Images(lab, server)
    ensure_lab_images(clients_images, lab)
    ensure_lab_images(server_images, lab)

    _buttons(lab, clients, clients_images)

    if mon["enabled"]:
        step("Monitoring")
        _monitoring(lab, server, server_images, "server")
        with task("Waiting for the Prometheus of the server through the network",
                  done="Prometheus of the server reachable") as t:
            url = topology.server_prometheus_url(lab)
            deadline = time.time() + 60
            while not topology.remote_reachable(url + "/-/ready"):
                if time.time() > deadline:
                    raise LabError(f"The Prometheus of the server does not answer at {url}.\n"
                                   f"Open port {topology.server_cfg(lab)['ports']['prometheus']} in the firewall of "
                                   "the server machine (see the guide), then run up again.")
                t.detail = url
                time.sleep(2)
        _monitoring(lab, clients, clients_images, "clients")
        skew = topology.server_time_offset(lab)
        if skew is not None and abs(skew) > 1:
            warn(f"The clock of the server machine is {abs(skew):.1f} s {'ahead of' if skew > 0 else 'behind'} this "
                 "one: the reports put the metrics of the server off by that much. Sync both clocks (Windows: "
                 "Settings > Time > Sync now).")

    step("Lab ready")
    access(lab, clients)
    hint(f"Next step: {cmd_name()} deploy <application>   (for example: {cmd_name()} deploy bank-api)")


def up_server(lab: dict, address: str | None, clients_address: str | None):
    """`up --side server`, on the server machine: its kind cluster, published to the network, and the access file
    for the clients machine."""
    if not topology.split(lab):
        raise LabError("up --side server is for topology: split (config/lab.yaml)")
    require_tools("docker", "kubectl", "kind")
    sc = topology.server_cfg(lab)
    address = address or sc.get("address")
    if not address:
        raise LabError("Which address does the clients machine reach this one by? Give it with --address <IP> "
                       "(on Windows, `ipconfig` shows it: IPv4 Address of the Wi-Fi or Ethernet adapter), or "
                       f"--address {topology.SAME_MACHINE} to try both clusters on one machine.")
    clients_address = clients_address or (topology.SAME_MACHINE if address == topology.SAME_MACHINE else None)
    if not clients_address:
        raise LabError("Which address is the clients machine (the one that runs the tests) at? Give it with "
                       "--clients-address <IP>: this cluster pulls the images of the application from it.")
    kube = Kube(lab, topology.SERVER, local_server=True)
    ports = sc["ports"]

    step(f"Server cluster '{kube.cluster}'")
    sans = list(dict.fromkeys([address, topology.SAME_MACHINE, "localhost", "127.0.0.1"]))
    if kube.cluster_exists():
        ok(f"Cluster '{kube.cluster}' is running")
        known = _server_info(kube)
        if known.get("address") and known["address"] != address:
            raise LabError(f"This cluster was created for the address {known['address']}, not {address}: its "
                           "certificate does not name the new one. Recreate it: "
                           f"{cmd_name()} down --side server --destroy, then this command.")
    else:
        config = render("kind/server.yaml.j2", name=kube.cluster, node_image=lab["cluster"]["node_image"],
                        ports=ports, sans=sans, app_nodes=lab["cluster"]["nodes"]["app"])
        _create_kind(kube, lab["cluster"], config=config, nodes=1 + lab["cluster"]["nodes"]["app"])
    _check_pools(kube)

    step("Images from the clients machine")
    hosts = topology.mirror_hosts_toml(lab, clients_address)
    folder = f"/etc/containerd/certs.d/{topology.registry_push_host(lab)}"
    for node in out(["kind", "get", "nodes", "--name", kube.cluster], check=False).split():
        run(["docker", "exec", "-i", node, "sh", "-c", f"mkdir -p '{folder}' && cat > '{folder}/hosts.toml'"],
            input=hosts, capture=True, quiet=True)
    ok(f"Images of {topology.registry_push_host(lab)} come from {clients_address}:{topology.registry_port(lab)}")

    step("Namespaces")
    names = _namespaces(lab, "server")
    kube.apply(render("k8s/namespaces.yaml.j2", ns=names))
    kube.apply(_server_info_manifest(address, clients_address))
    ok(" · ".join(names.values()))

    step("Access file for the clients machine")
    raw = out(["kind", "get", "kubeconfig", "--name", kube.cluster])
    path = topology.kubeconfig_path(lab)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(topology.external_kubeconfig(raw, address, int(ports["api"])), encoding="utf-8")
    ok(f"Written: {sc['kubeconfig']}")

    step("Server side ready")
    kv("Address", address)
    kv("Ports", f"{ports['api']} API · {ports['app']} application · {ports['prometheus']} Prometheus")
    if address != topology.SAME_MACHINE:
        info("1. Open those ports in the firewall of this machine (PowerShell as administrator):")
        info("   " + topology.firewall_command([ports["api"], ports["app"], ports["prometheus"]], "MORFEO server",
                                              clients_address))
        info("   (only the clients machine may reach them: the API, the application and Prometheus have no password)")
        info(f"2. Copy {sc['kubeconfig']} to the same folder of the lab on the clients machine "
             "(a USB stick, a shared folder, an e-mail to yourself: it is the key to this cluster, keep it private).")
        info(f"3. On the clients machine: split.server.address: {address} in config/lab.yaml, then {cmd_name()} up")
    else:
        hint(f"Both clusters on this machine: {cmd_name()} up creates the clients one")


SERVER_INFO = "morfeo-server-info"


def _server_info_manifest(address: str, clients_address: str) -> str:
    return ("apiVersion: v1\nkind: ConfigMap\nmetadata: { name: " + SERVER_INFO + ", namespace: kube-system }\n"
            f'data: {{ address: "{address}", clients_address: "{clients_address}" }}\n')


def _server_info(kube: Kube) -> dict:
    return (kube.try_json("configmap", SERVER_INFO, "-n", "kube-system") or {}).get("data") or {}


def access(lab: dict, kube: Kube, app: bool = False):
    p, mon = lab["cluster"]["ports"], lab["monitoring"]
    if topology.split(lab):
        sp = topology.server_cfg(lab)["ports"]
        if mon["enabled"] and mon["grafana"]:
            kv("Grafana", f"http://localhost:{p['grafana']}   (metrics of both clusters)")
        if mon["enabled"]:
            kv("Prometheus", f"http://localhost:{p['prometheus']}   (clients; the server one: "
                             f"{topology.server_prometheus_url(lab)})")
        kv("Kill JMeter", f"{killswitch.kill_url(lab)}   (emergency: kills the load at once, results lost)")
        kv("Stress panel", f"{stresscontrol.panel_url(lab)}   (sliders of a running morfeo-lab stress)")
        if app:
            kv("Application", f"http://{topology.address(lab)}:{sp['app']}   (on the server machine)")
        return
    if kube.provider == "kind":
        if mon["enabled"] and mon["grafana"]:
            kv("Grafana", f"http://localhost:{p['grafana']}")
        if mon["enabled"]:
            kv("Prometheus", f"http://localhost:{p['prometheus']}")
        kv("Kill JMeter", f"{killswitch.kill_url(lab)}   (emergency: kills the load at once, results lost)")
        kv("Stress panel", f"{stresscontrol.panel_url(lab)}   (sliders of a running morfeo-lab stress)")
        if app:
            kv("Application", f"http://localhost:{p['app']}")
    else:
        what = ("Grafana, Prometheus and the application" if mon["enabled"] and mon["grafana"]
                else "Prometheus and the application" if mon["enabled"] else "the application")
        kv("Local access", f"{cmd_name()} dashboard   (forwards {what} to this machine)")


def down(lab: dict, destroy: bool, side: str | None = None):
    if topology.split(lab):
        return down_split(lab, destroy, side)
    if side:
        raise LabError("--side is for topology: split (config/lab.yaml)")
    kube = Kube(lab)
    require_tools(*(["kubectl", *(["kind"] if kube.provider == "kind" else [])]))
    if not kube.cluster_exists():
        ok("Nothing to clean up: the cluster does not exist")
        return
    if destroy:
        if kube.provider != "kind":
            step("Lab namespaces")
            with task("Deleting the lab namespaces", done="Lab namespaces deleted (the cluster and results/ are kept)"):
                for ns in lab["namespaces"].values():
                    kube.kubectl("delete", "namespace", ns, "--ignore-not-found", "--wait=false", capture=True,
                                 quiet=True, check=False)
                kube.kubectl("delete", "clusterrolebinding,clusterrole", "morfeo-prometheus", "--ignore-not-found",
                             capture=True, quiet=True, check=False)
            state.clear(lab)
            return
        step(f"Cluster '{kube.cluster}'")
        with task("Deleting the cluster", done="Cluster deleted (results/ is kept)"):
            res = run_streaming(["kind", "delete", "cluster", "--name", kube.cluster], timeout=600)
            if res.returncode != 0:
                raise LabError("Could not delete the cluster:\n" + res.stdout[-800:])
        state.clear(lab)
        return
    step("Application and generators")
    with task("Removing the application and the generators",
              done="Application and generators removed (the cluster and the monitoring are kept)"):
        kube.kubectl("delete", "jobs", "--all", "-n", lab["namespaces"]["generators"], "--ignore-not-found",
                     capture=True, quiet=True, check=False)
        kube.kubectl("delete", "deployment,service", "--all", "-n", lab["namespaces"]["app"], "--ignore-not-found",
                     capture=True, quiet=True, check=False)
    state.clear(lab)
    hint(f"Delete the whole lab: {cmd_name()} down --destroy")


def down_split(lab: dict, destroy: bool, side: str | None):
    """`down` on the clients machine: the application (on the server) and the generators; with --destroy, the clients
    cluster and the registry too. `down --side server` on the server machine: the application; with --destroy, the
    server cluster."""
    require_tools("kubectl", "kind")
    if side == "server":
        kube = Kube(lab, topology.SERVER, local_server=True)
        if not kube.cluster_exists():
            ok(f"Nothing to clean up: the server cluster '{kube.cluster}' does not exist")
            return
        if destroy:
            step(f"Server cluster '{kube.cluster}'")
            with task("Deleting the server cluster", done="Server cluster deleted"):
                res = run_streaming(["kind", "delete", "cluster", "--name", kube.cluster], timeout=600)
                if res.returncode != 0:
                    raise LabError("Could not delete the cluster:\n" + res.stdout[-800:])
            topology.kubeconfig_path(lab).unlink(missing_ok=True)
            hint(f"Create it again: {cmd_name()} up --side server --address <IP> --clients-address <IP>")
            return
        _remove_app(lab, kube)
        return
    server, clients = kubes(lab)
    if server.cluster_exists():
        _remove_app(lab, server)
    else:
        warn("The server cluster is not reachable: its application is left as it is")
    if not clients.cluster_exists():
        ok("The clients cluster does not exist")
    elif destroy:
        step(f"Clients cluster '{clients.cluster}'")
        with task("Deleting the clients cluster", done="Clients cluster deleted (results/ is kept)"):
            res = run_streaming(["kind", "delete", "cluster", "--name", clients.cluster], timeout=600)
            if res.returncode != 0:
                raise LabError("Could not delete the cluster:\n" + res.stdout[-800:])
    else:
        with task("Removing the generators", done="Generators removed (the clusters and the monitoring are kept)"):
            clients.kubectl("delete", "jobs", "--all", "-n", lab["namespaces"]["generators"], "--ignore-not-found",
                            capture=True, quiet=True, check=False)
    if destroy:
        run(["docker", "rm", "-f", topology.REGISTRY_CONTAINER], check=False, capture=True, quiet=True)
        ok("Image registry removed")
        hint(f"The server cluster is on the server machine: {cmd_name()} down --side server --destroy there")
    state.clear(lab)


def _remove_app(lab: dict, kube: Kube):
    with task("Removing the application", done="Application removed (the server cluster and its Prometheus are kept)"):
        kube.kubectl("delete", "deployment,service", "--all", "-n", lab["namespaces"]["app"], "--ignore-not-found",
                     capture=True, quiet=True, check=False)


def status(lab: dict):
    if topology.split(lab):
        return status_split(lab)
    kube = Kube(lab)
    require_tools(*(["kubectl", *(["kind"] if kube.provider == "kind" else [])]))
    step("Cluster")
    if not kube.cluster_exists():
        warn("The cluster is not running")
        hint(f"Create the lab: {cmd_name()} up")
        return
    kv("Provider", kube.provider + (f" · context {kube.context}" if kube.context else ""))
    rows = []
    for n in kube.nodes():
        cond = {c["type"]: c["status"] for c in n.get("status", {}).get("conditions", [])}
        rows.append([n["metadata"]["name"], n["metadata"].get("labels", {}).get("morfeo.io/pool", "–"),
                     "Ready" if cond.get("Ready") == "True" else "Not ready"])
    table(["Node", "Pool", "Status"], rows)
    titles = {"app": "Application", "generators": "Load generators", "monitoring": "Monitoring"}
    for role, ns in lab["namespaces"].items():
        step(f"{titles.get(role, role)}  {dim(ns)}")
        pods = kube.get_json("pods", "-n", ns).get("items", [])
        if not pods:
            info(dim("No pods"))
            continue
        rows = []
        for p in pods:
            cs = p.get("status", {}).get("containerStatuses") or []
            rows.append([p["metadata"]["name"], f"{sum(1 for c in cs if c.get('ready'))}/{len(cs)}",
                         p.get("status", {}).get("phase", "?"), str(sum(c.get("restartCount", 0) for c in cs)),
                         p.get("spec", {}).get("nodeName", "–")])
        table(["Pod", "Ready", "Phase", "Restarts", "Node"], rows)
    st = state.load(lab)
    step("Deployed application")
    if st.get("target_name"):
        kv("Application", st["target_name"])
        kv("Image", str(st.get("image")))
        kv("Replicas", str(st.get("replicas", 1)))
        prof = st.get("profiling")
        kv("Profiling", f"{prof['event']} · chunks of {prof['chunk']}" if prof else "off")
    else:
        info("None")
        hint(f"Deploy an application: {cmd_name()} deploy <application>")
    step("Access")
    access(lab, kube, app=True)


def _pods_table(kube: Kube, ns: str):
    pods = kube.get_json("pods", "-n", ns).get("items", [])
    if not pods:
        info(dim("No pods"))
        return
    rows = []
    for p in pods:
        cs = p.get("status", {}).get("containerStatuses") or []
        rows.append([p["metadata"]["name"], f"{sum(1 for c in cs if c.get('ready'))}/{len(cs)}",
                     p.get("status", {}).get("phase", "?"), str(sum(c.get("restartCount", 0) for c in cs)),
                     p.get("spec", {}).get("nodeName", "–")])
    table(["Pod", "Ready", "Phase", "Restarts", "Node"], rows)


def status_split(lab: dict):
    require_tools("kubectl", "kind")
    server, clients = kubes(lab)
    titles = {"app": "Application", "generators": "Load generators", "monitoring": "Monitoring"}
    for kube in (server, clients):
        where = topology.address(lab) if kube is server else "this machine"
        step(f"{kube.side.capitalize()} cluster '{kube.cluster}'  {dim(where)}")
        if not kube.cluster_exists():
            warn("Not running" if kube is clients else "Not reachable")
            hint(f"{cmd_name()} up" if kube is clients else topology.server_side_hint(lab))
            continue
        rows = []
        for n in kube.nodes():
            cond = {c["type"]: c["status"] for c in n.get("status", {}).get("conditions", [])}
            rows.append([n["metadata"]["name"], n["metadata"].get("labels", {}).get("morfeo.io/pool", "–"),
                         "Ready" if cond.get("Ready") == "True" else "Not ready"])
        table(["Node", "Pool", "Status"], rows)
        for role in SIDE_NAMESPACES[kube.side]:
            ns = lab["namespaces"][role]
            step(f"{titles.get(role, role)} ({kube.side})  {dim(ns)}")
            _pods_table(kube, ns)
    if not topology.registry_running():
        warn(f"The image registry ({topology.REGISTRY_CONTAINER}) is not running: {cmd_name()} up starts it")
    st = state.load(lab)
    step("Deployed application")
    if st.get("target_name"):
        kv("Application", st["target_name"])
        kv("Image", str(st.get("image")))
        kv("Replicas", str(st.get("replicas", 1)))
    else:
        info("None")
    step("Access")
    access(lab, clients, app=True)


def dashboard(lab: dict):
    """Forward Grafana, Prometheus and the application to localhost until Ctrl+C (for clusters other than kind)."""
    kube = Kube(lab)
    kube.require_cluster()
    p = lab["cluster"]["ports"]
    mon_ns, app_ns = lab["namespaces"]["monitoring"], lab["namespaces"]["app"]
    st = state.load(lab)

    def forward(stack, ns, svc, remote, local, name):
        try:
            lp = stack.enter_context(kube.port_forward(ns, svc, remote, local))
        except LabError:   # the preferred local port is busy: any free one
            lp = stack.enter_context(kube.port_forward(ns, svc, remote))
        kv(name, f"http://localhost:{lp}")

    step("Access (port forwarding)")
    with contextlib.ExitStack() as stack:
        if lab["monitoring"]["enabled"]:
            if lab["monitoring"]["grafana"]:
                forward(stack, mon_ns, "svc/grafana", 3000, p["grafana"], "Grafana")
            forward(stack, mon_ns, "svc/prometheus", 9090, p["prometheus"], "Prometheus")
        if out(kube.k("get", "svc", "killswitch", "-n", mon_ns, "--ignore-not-found"), check=False):
            forward(stack, mon_ns, "svc/killswitch", 8080, p["kill"], "Kill JMeter")
        if out(kube.k("get", "svc", "stress-control", "-n", mon_ns, "--ignore-not-found"), check=False):
            forward(stack, mon_ns, "svc/stress-control", 8080, p["control"], "Stress panel")
        if st.get("port") and out(kube.k("get", "svc", "app", "-n", app_ns, "--ignore-not-found"), check=False):
            forward(stack, app_ns, "svc/app", st["port"], p["app"], "Application")
        info(dim("Press Ctrl+C to close"))
        with contextlib.suppress(KeyboardInterrupt):
            while True:
                time.sleep(1)
