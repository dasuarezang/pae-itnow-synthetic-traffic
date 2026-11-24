"""`morfeo-lab resources`: the CPU and memory of the lab, chosen from the command line before `up` (or between tests).

What it sets, and where it goes:

  * the application and its database (`--app-*`, `--db-*`) and each load generator (`--gen-*`): config/resources.yaml,
    applied on top of lab.yaml and targets/<application>.yaml by `config` (see RESOURCES_FILE there). The application
    takes them at the next `deploy`, the generators at the next `run` or `stress`;
  * the memory and CPUs of Docker itself (`--docker-*`, Windows with WSL 2): %USERPROFILE%\\.wslconfig, taken when WSL
    restarts. Everything in the lab has to fit in it.

Without options it shows what the lab will use, where each value comes from, and whether it fits in Docker.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

from . import state, topology
from .config import (
    LAB_DEFAULTS,
    RESOURCE_KEYS,
    check_quantity,
    load_lab,
    load_target,
    read_resources,
    read_yaml,
    resources_errors,
    resources_path,
    target_files,
)
from .console import dim, hint, info, kv, ok, step, table, warn
from .errors import LabError
from .paths import rel
from .shell import cmd_name, out, which
from .units import num, parse_cpu, parse_memory

GIB = 2**30
# What the lab runs besides the application, the database and the generators, at their limits (deploy/: Prometheus
# 1Gi and Grafana 512Mi in monitoring/stack.yaml.j2; the emergency button and the stress panel 96Mi each; the
# postgres-exporter 128Mi; the log reader and the profiler next to the application 32Mi and 64Mi).
LAB_SERVICES_MEMORY = {"monitoring": (1024 + 512) * 2**20, "always": (96 + 96 + 128 + 32 + 64) * 2**20}
# kind nodes and the Kubernetes system pods (API server, etcd, kubelets, CoreDNS...), measured on a lab with 3 nodes
KUBERNETES_MEMORY = 1.5 * GIB
# CPU that every kind node already gives away before the lab asks for any: the network pod kindnet requests 100m on
# each node (kube-proxy requests none). With 8 CPUs, eight generators of 1 CPU ask for 8.1 and one stays Pending.
NODE_RESERVED_CPU = 0.1

FLAGS = {  # option -> (part of resources.yaml, key)
    "app_cpu": ("app", "cpu"), "app_memory": ("app", "memory"),
    "db_cpu": ("database", "cpu"), "db_memory": ("database", "memory"),
    "gen_cpu": ("generators", "cpu"), "gen_memory": ("generators", "memory"), "gen_heap": ("generators", "jvm_heap"),
}
HEADER = ("# CPU and memory chosen on this machine with `morfeo-lab resources` (see `morfeo-lab resources --help`).\n"
          "# Applied on top of lab.yaml and targets/*.yaml. Local to this machine: not in git.\n")


# ------------------------------------------------------------------ .wslconfig (Docker Desktop with WSL 2)
# Inside the MORFEO image on Windows, morfeo.ps1 mounts %USERPROFILE%\.wslconfig and says so (MORFEO_HOST_OS,
# MORFEO_WSLCONFIG, MORFEO_HOST_CPUS): the container is Linux, but the machine whose Docker it sets is Windows.
def windows_host() -> bool:
    return os.name == "nt" or os.environ.get("MORFEO_HOST_OS") == "windows"


def host_cpus() -> int | None:
    value = os.environ.get("MORFEO_HOST_CPUS", "")
    return int(value) if value.isdigit() else os.cpu_count()


def wslconfig_path() -> Path:
    if os.environ.get("MORFEO_WSLCONFIG"):
        return Path(os.environ["MORFEO_WSLCONFIG"])
    return Path(os.environ.get("USERPROFILE") or Path.home()) / ".wslconfig"


def set_wslconfig(text: str, memory: str | None = None, processors: int | None = None) -> str:
    """`text` with memory= and processors= set under [wsl2]; every other line and section stays as it was."""
    wanted = {k: v for k, v in (("memory", memory), ("processors", processors)) if v is not None}
    lines = text.splitlines()
    start = next((i for i, x in enumerate(lines) if x.strip().lower() == "[wsl2]"), None)
    if start is None:
        block = ["[wsl2]", *(f"{k}={v}" for k, v in wanted.items())]
        return "\n".join(block + ([""] + lines if lines else [])) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
    for i in range(start + 1, end):
        key = lines[i].split("=", 1)[0].strip().lower()
        if key in wanted and "=" in lines[i] and not lines[i].lstrip().startswith(("#", ";")):
            lines[i] = f"{key}={wanted.pop(key)}"
    lines[start + 1:start + 1] = [f"{k}={v}" for k, v in wanted.items()]
    return "\n".join(lines) + "\n"


def read_wslconfig() -> dict:
    """memory and processors under [wsl2] of .wslconfig, as written there ({} when not set)."""
    p = wslconfig_path()
    if not p.exists():
        return {}
    found, inside = {}, False
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("["):
            inside = s.lower() == "[wsl2]"
        elif inside and "=" in s and not s.startswith(("#", ";")):
            k, v = (x.strip() for x in s.split("=", 1))
            if k.lower() in ("memory", "processors"):
                found[k.lower()] = v
    return found


def docker_memory_arg(v: str) -> str:
    """'12GB', '12G', '12Gi' or '12' (GB) -> '12GB'; '8192MB' stays in MB."""
    m = re.fullmatch(r"(\d+)\s*(GB|G|Gi|MB|M|Mi)?", str(v).strip(), re.I)
    if not m:
        raise LabError(f"--docker-memory '{v}': give it in GB, for example 12GB")
    n, unit = int(m.group(1)), (m.group(2) or "GB").upper()
    value = f"{n}MB" if unit.startswith("M") else f"{n}GB"
    if (n * 2**20 if unit.startswith("M") else n * GIB) < 6 * GIB:
        raise LabError(f"--docker-memory {value}: the lab needs at least 6GB")
    return value


# ------------------------------------------------------------------ the command
def _application(lab: dict, ref: str | None) -> str | None:
    """The application whose resources are shown or set: the one named, the one deployed, or the only one there is."""
    if ref:
        return load_target(ref, check_files=False).name
    deployed = state.deployed_ref(state.load(lab))
    if deployed:
        return load_target(deployed, check_files=False).name
    files = target_files()
    return load_target(str(files[0]), check_files=False).name if len(files) == 1 else None


def set_values(path: Path, app: str | None, values: dict[str, str], reset: bool, generator_memory: str) -> dict:
    """Write the chosen values into resources.yaml (or forget them with `reset`) and return its new content."""
    data = read_resources(path) if path.exists() else {}
    if reset:
        if app:
            (data.get("applications") or {}).pop(app, None)
        data.pop("generators", None)
    for flag, value in values.items():
        part, key = FLAGS[flag]
        if part == "generators":
            data.setdefault("generators", {})[key] = str(value)
        else:
            if not app:
                raise LabError(f"--{flag.replace('_', '-')}: which application? Add --application <name> "
                               f"(targets/<name>.yaml)")
            data.setdefault("applications", {}).setdefault(app, {}).setdefault(part, {})[key] = str(value)
    if not data.get("applications"):
        data.pop("applications", None)
    errs = resources_errors(data, generator_memory=generator_memory)
    if errs:
        raise LabError("Not saved:\n  - " + "\n  - ".join(errs))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER + (yaml.safe_dump(data, sort_keys=False) if data else "{}\n"), encoding="utf-8")
    return data


def capacity(lab: dict, t, docker_bytes: int | None, docker_cpus: int | None) -> list[str]:
    """Warnings when the lab does not fit in Docker, and a line with how many generators fit. With topology: split the
    application and its database are on the server machine: they do not count against the Docker of this one."""
    split = topology.split(lab)
    if split:
        t = None
    gen = lab["generators"]
    gen_mem, gen_cpu = parse_memory(gen["memory"]), parse_cpu(gen["cpu"])
    fixed = KUBERNETES_MEMORY + LAB_SERVICES_MEMORY["always"]
    if lab["monitoring"]["enabled"]:
        fixed += LAB_SERVICES_MEMORY["monitoring"]
    app_cpu = 0.0
    if t is not None:
        fixed += parse_memory(t.data["runtime"]["resources"]["limits"]["memory"]) * t.replicas
        app_cpu += parse_cpu(t.data["runtime"]["resources"]["requests"]["cpu"]) * t.replicas
        if t.postgres:
            fixed += parse_memory(t.postgres["resources"]["limits"]["memory"])
            app_cpu += parse_cpu(t.postgres["resources"]["requests"]["cpu"])
    notes = []
    if docker_bytes:
        room = docker_bytes - fixed
        fit = int(room // gen_mem) if room > 0 else 0
        if fit < 1:
            notes.append(f"! Docker has {num(docker_bytes / GIB, 1)} GB and the lab needs about "
                         f"{num((fixed + gen_mem) / GIB, 1)} GB with one generator at its limit: give Docker more "
                         "memory (--docker-memory) or the lab less")
        else:
            notes.append(f"Memory: Docker has {num(docker_bytes / GIB, 1)} GB; with everything at its limit there is "
                         f"room for {fit} generator{'s' if fit != 1 else ''} at once (--generators of run and stress)")
    if docker_cpus:
        # each kind node offers every CPU of Docker, minus what kindnet already requests on it: a pod that asks for
        # more than what is left never starts (Pending)
        free = docker_cpus - NODE_RESERVED_CPU
        if app_cpu > free + 1e-9:
            notes.append(f"! The application and its database ask for {num(app_cpu, 1)} CPUs and Docker has "
                         f"{docker_cpus} ({num(free, 1)} free on a node): they would stay Pending")
        if gen_cpu > free + 1e-9:
            notes.append(f"! A generator asks for {num(gen_cpu, 1)} CPUs and Docker has {docker_cpus} "
                         f"({num(free, 1)} free on a node): it would stay Pending")
        per_node = int(free / gen_cpu + 1e-9) if gen_cpu else 0   # the epsilon: 7.2 / 0.9 is 7.999... in floats
        nodes = lab["cluster"]["nodes"]["generators"] if lab["cluster"]["pools"] else 1
        if per_node >= 1:
            notes.append(f"CPU: Docker has {docker_cpus} CPUs; {per_node * nodes} generator"
                         f"{'s' if per_node * nodes != 1 else ''} of {num(gen_cpu, 1)} CPU fit on the generator "
                         f"node{'s' if nodes != 1 else ''}. "
                         + ("Only the generators and the monitoring use them: the application is on the server machine."
                            if split else "The application, the database and the generators share those CPUs."))
    if split:
        notes.append("The application and its database run on the server machine (topology: split): its Docker must "
                     "hold them. --app-* and --db-* are set here and applied by deploy; --docker-* of the server "
                     "machine are set there.")
    return notes


def show(lab: dict, app: str | None, changed: set[str]):
    """What the lab will use, where each value comes from and when it is applied."""
    over = read_resources(resources_path())
    lab_user = read_yaml(Path(lab["_path"])) if Path(lab["_path"]).exists() else {}
    t = load_target(app, check_files=False) if app else None
    t_raw = read_yaml(t.path) if t else {}
    chosen = ((over.get("applications") or {}).get(app) or {}) if app else {}

    def source(part: str, key: str) -> str:
        if part == "generators":
            if key in (over.get("generators") or {}):
                return "resources.yaml"
            return "lab.yaml" if key in (lab_user.get("generators") or {}) else "default"
        if key in (chosen.get(part) or {}):
            return "resources.yaml"
        raw = t_raw.get("runtime") if part == "app" else ((t_raw.get("dependencies") or {}).get("postgres") or {})
        return f"{t.path.name}" if (raw or {}).get("resources") else "default"

    def mark(part: str) -> str:
        return " *" if part in changed else ""

    rows = []
    if t is not None:
        res = t.data["runtime"]["resources"]
        opts = str(t.data["runtime"].get("java_opts") or "")
        share = re.search(r"MaxRAMPercentage=([\d.]+)", opts)
        heap = f"{float(share.group(1)):g} % of memory" if share else "JVM default (25 % of memory)"
        rows.append([f"Application ({t.name}){mark('app')}", _pair(res, "cpu"), _pair(res, "memory"), heap,
                     _sources(source("app", "cpu"), source("app", "memory")), f"{cmd_name()} deploy {t.name}"])
        if t.postgres:
            res = t.postgres["resources"]
            rows.append([f"Database (PostgreSQL){mark('database')}", _pair(res, "cpu"), _pair(res, "memory"), "",
                         _sources(source("database", "cpu"), source("database", "memory")),
                         f"{cmd_name()} deploy {t.name}"])
    gen = lab["generators"]
    rows.append([f"Each load generator{mark('generators')}", str(gen["cpu"]), str(gen["memory"]), str(gen["jvm_heap"]),
                 _sources(*(source("generators", k) for k in RESOURCE_KEYS["generators"])), "next run / stress"])
    step("Resources of the lab")
    table(["", "CPU", "Memory", "Java heap", "From", "Applied with"], rows, align="llllll")
    if changed:
        info(dim("* changed now"))
    if t is None:
        info(dim(f"Application: none deployed and several in targets/; name one with --application"))

    docker_bytes = docker_cpus = None
    if which("docker"):
        mem = out(["docker", "info", "--format", "{{.MemTotal}}"], timeout=25, check=False)
        cpus = out(["docker", "info", "--format", "{{.NCPU}}"], timeout=25, check=False)
        docker_bytes = int(mem) if mem.isdigit() else None
        docker_cpus = int(cpus) if cpus.isdigit() else None
    step("Docker")
    if docker_bytes:
        kv("Now", f"{num(docker_bytes / GIB, 1)} GB, {docker_cpus or '?'} CPUs")
    else:
        kv("Now", "Docker is not running: cannot check that the lab fits")
    if windows_host():
        w = read_wslconfig()
        kv(".wslconfig", ", ".join(f"{k}={v}" for k, v in w.items()) or "not set (WSL takes half of the memory)")
    for note in capacity(lab, t, docker_bytes, docker_cpus):
        (warn(note[2:]) if note.startswith("! ") else info(note))


def _pair(res: dict, key: str) -> str:
    req, lim = str(res.get("requests", {}).get(key, "")), str(res.get("limits", {}).get(key, ""))
    return lim if req == lim or not req else f"{req} to {lim}"


def _sources(*names: str) -> str:
    return " + ".join(dict.fromkeys(names))


def command(lab: dict, args) -> int:
    values = {f: getattr(args, f) for f in FLAGS if getattr(args, f) is not None}
    for flag, value in values.items():
        bad = check_quantity("jvm_heap" if flag == "gen_heap" else FLAGS[flag][1], value)
        if bad:
            raise LabError(f"--{flag.replace('_', '-')}: {bad}")
    app = _application(lab, args.application)
    path = resources_path()
    changed = {FLAGS[f][0] for f in values}
    if values or args.reset:
        lab_file = Path(lab["_path"])
        lab_memory = ((read_yaml(lab_file) if lab_file.exists() else {}).get("generators") or {}).get(
            "memory", LAB_DEFAULTS["generators"]["memory"])   # what a generator has when resources.yaml says nothing
        set_values(path, app, values, args.reset, generator_memory=lab_memory)
        ok(f"Saved in {rel(path)}" if values else f"Back to lab.yaml and the application file ({rel(path)})")
    docker_changed = args.docker_memory is not None or args.docker_cpus is not None
    if docker_changed:
        _set_docker(args.docker_memory, args.docker_cpus)
    lab = load_lab(lab["_path"])
    show(lab, app, changed | ({"app", "database", "generators"} if args.reset else set()))
    if changed & {"app", "database"} or (args.reset and app):
        hint(f"The application takes its new resources with: {cmd_name()} deploy {app}")
    if "generators" in changed:
        hint("The generators take theirs at the next run or stress")
    if docker_changed:
        hint("Docker takes its new limits after: wsl --shutdown, then start Docker Desktop again; then "
             f"{cmd_name()} up")
    return 0


def _set_docker(memory: str | None, cpus: int | None):
    if not windows_host():
        raise LabError("--docker-memory and --docker-cpus set WSL 2, on Windows. Elsewhere: Docker Desktop → Settings "
                       "→ Resources (macOS), or Docker Engine already uses the whole machine (Linux)")
    most = host_cpus()
    if cpus is not None and not 1 <= cpus <= (most or cpus):
        raise LabError(f"--docker-cpus must be from 1 to {most} (the CPUs of this machine)")
    value = docker_memory_arg(memory) if memory is not None else None
    p = wslconfig_path()
    before = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
    p.write_text(set_wslconfig(before, value, cpus), encoding="utf-8")   # in place: inside the image it is a bind mount
    shown = r"%USERPROFILE%\.wslconfig" if os.environ.get("MORFEO_WSLCONFIG") else str(p)
    ok(f"Saved in {shown}: " + ", ".join(x for x in (value and f"memory={value}", cpus and f"processors={cpus}") if x))
    warn("This limit is for all of WSL 2 (Docker Desktop and any Linux you have in WSL), not only the lab")
