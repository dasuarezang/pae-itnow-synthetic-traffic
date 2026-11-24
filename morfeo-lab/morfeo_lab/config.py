"""Loading and validating the lab configuration (config/lab.yaml) and the application files (targets/*.yaml).

Both are checked strictly: an unknown option is reported with a suggestion instead of being ignored."""
from __future__ import annotations

import copy
import difflib
import glob
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .errors import LabError
from .jmx.catalog import check_plugin_ids
from .paths import ROOT, lab_config_path
from .units import expand_env, parse_cpu, parse_duration, parse_memory

# ====================================================================== lab configuration
LAB_DEFAULTS: dict = {
    "cluster": {
        # kind     : the lab creates and owns a multi-node kind cluster (the usual choice on a laptop)
        # existing : any cluster kubectl can reach (Docker Desktop, minikube, k3s, a real cluster)
        "provider": "kind",
        "name": "morfeo",
        "context": None,
        "node_image": "kindest/node:v1.31.2",
        "pools": True,
        "nodes": {"app": 1, "generators": 1},
        "image_loader": "auto",
        "registry": None,
        "ports": {"grafana": 3000, "prometheus": 9090, "app": 7070, "stop": 7071, "kill": 7072, "control": 7073},
    },
    # single : the application and the load generators in one cluster (the cluster above)
    # split  : two clusters on two machines. The cluster above holds the load generators, Grafana and the buttons
    #          (the "clients", where the commands run); the application and its database live in the cluster of
    #          `split.server`, on another machine of the network (created there with `up --side server`).
    "topology": "single",
    "split": {
        "server": {
            # IP (or name) of the server machine as this machine and its pods reach it. host.docker.internal
            # tries both clusters on one machine.
            "address": None,
            # The access file `up --side server` writes on the server machine: copy it to this path.
            "kubeconfig": "config/server.kubeconfig",
            "name": "morfeo-server",
            # Ports the server machine publishes on its network (open them in its firewall)
            "ports": {"api": 6443, "app": 7070, "prometheus": 9090},
        },
        # Images built here (the application, its agents) reach the server through a registry on this machine
        "registry": {"port": 5001},
    },
    "namespaces": {"app": "morfeo-app", "generators": "morfeo-generators", "monitoring": "morfeo-monitoring"},
    "generators": {
        "jmeter_plugins": ["jpgc-casutg", "jpgc-tst", "jpgc-functions", "jpgc-dummy"],
        "cpu": "2",
        "memory": "2Gi",
        "jvm_heap": "1g",
        "max_threads_per_generator": 1000,
        "max_rps_per_generator": 2500,
        "max_generators": 8,
        "max_duration": "2h",
        "start_timeout": 300,
    },
    "monitoring": {
        "enabled": True,
        "grafana": True,
        "grafana_url": None,
        "prometheus_image": "prom/prometheus:v2.54.1",
        "grafana_image": "grafana/grafana:11.2.2",
        "postgres_exporter": True,
        "postgres_exporter_image": "quay.io/prometheuscommunity/postgres-exporter:v0.15.0",
        "scrape_interval": "5s",
        "persistent": True,
        "retention": "30d",
        "retention_size": "8GB",
        "storage": "10Gi",
        "profiling": {"enabled": True, "event": "cpu", "interval": "20ms", "chunk": "10s"},
    },
    # Stops a test by itself when the server fails: more than `server_error_pct` % of the requests of the last `window`
    # are server errors (5xx, no response, failed assertion), and at least `min_errors` of them. `run --no-autostop`
    # turns it off for one run (saturation tests, where 503s are what is being looked for).
    "autostop": {"enabled": True, "window": "10s", "server_error_pct": 1.0, "min_errors": 3},
    "regression": {"latency_pct": 15, "error_rate_pp": 0.5},
    "results": {"dir": "results"},
}

PROVIDERS = ("kind", "existing")
TOPOLOGIES = ("single", "split")
IMAGE_LOADERS = ("auto", "kind", "docker", "minikube", "k3s", "registry")
PROFILE_EVENTS = ("cpu", "wall", "alloc", "lock")

# Mappings whose keys are free text (variables, endpoints, JMeter properties): not checked for typos
FREE_FORM = {"runtime.env", "slo.endpoints", "client.properties", "dependencies.postgres.env"}


def deep_merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as e:
        raise LabError(f"File not found: {path}") from e
    except yaml.YAMLError as e:
        raise LabError(f"Invalid YAML in {path}: {e}") from e
    if not isinstance(data, dict):
        raise LabError(f"{path} must contain a YAML mapping (key: value)")
    return data


def unknown_keys(user: dict, defaults: dict, prefix: str = "") -> list[str]:
    """Typos such as `provder:` would silently fall back to the defaults: report them with a suggestion."""
    out = []
    for k, v in (user or {}).items():
        path = f"{prefix}{k}"
        if k not in defaults:
            near = difflib.get_close_matches(str(k), [str(d) for d in defaults], n=1)
            out.append(f"unknown option '{path}'" + (f" (did you mean '{prefix}{near[0]}'?)" if near else ""))
        elif path in FREE_FORM or not isinstance(v, dict):
            continue
        elif isinstance(defaults[k], dict) and defaults[k]:
            out += unknown_keys(v, defaults[k], f"{path}.")
    return out


def load_lab(path: str | None = None) -> dict:
    p = Path(path) if path else lab_config_path()
    if path and not p.is_file():
        raise LabError(f"Lab configuration not found: {p}")
    user = read_yaml(p) if p.exists() else {}
    cfg = deep_merge(LAB_DEFAULTS, user)
    errs = unknown_keys(user, LAB_DEFAULTS)
    c, gen, prof = cfg["cluster"], cfg["generators"], cfg["monitoring"]["profiling"]
    if c["provider"] not in PROVIDERS:
        errs.append(f"cluster.provider must be one of {', '.join(PROVIDERS)}")
    if c["image_loader"] not in IMAGE_LOADERS:
        errs.append(f"cluster.image_loader must be one of {', '.join(IMAGE_LOADERS)}")
    if c["image_loader"] == "registry" and not c.get("registry"):
        errs.append("cluster.registry is required when cluster.image_loader is registry")
    errs += split_errors(cfg)
    plugins = gen["jmeter_plugins"]
    if not isinstance(plugins, list) or not all(isinstance(x, str) and re.fullmatch(r"[\w.-]+", x) for x in plugins):
        errs.append("generators.jmeter_plugins must be a list of plugin ids, for example [jpgc-casutg, jpgc-tst]")
    else:
        try:
            check_plugin_ids(plugins)
        except LabError as e:
            errs.append(str(e))
    for key, cast in (("max_threads_per_generator", int), ("max_rps_per_generator", float),
                      ("max_generators", int), ("start_timeout", int)):
        try:
            gen[key] = cast(gen[key])
            if gen[key] <= 0:
                raise ValueError
        except (TypeError, ValueError):
            errs.append(f"generators.{key} must be a positive number")
    try:
        parse_duration(gen["max_duration"])
    except ValueError:
        errs.append("generators.max_duration must be a duration, for example 2h or 90m")
    auto = cfg["autostop"]
    try:
        if parse_duration(auto["window"]) < 5:
            raise ValueError
    except ValueError:
        errs.append("autostop.window must be a duration of at least 5 s, for example 10s")
    for key, cast in (("server_error_pct", float), ("min_errors", int)):
        try:
            auto[key] = cast(auto[key])
            if auto[key] < 0:
                raise ValueError
        except (TypeError, ValueError):
            errs.append(f"autostop.{key} must be a number of 0 or more")
    if prof.get("event") not in PROFILE_EVENTS:
        errs.append(f"monitoring.profiling.event must be one of {', '.join(PROFILE_EVENTS)}")
    for key, lo in (("interval", 0.001), ("chunk", 5)):
        try:
            if parse_duration(prof.get(key)) < lo:
                raise ValueError
        except ValueError:
            errs.append(f"monitoring.profiling.{key} must be a duration of at least {lo:g} s")
    if errs:
        raise LabError(f"Invalid lab configuration ({p}):\n  - " + "\n  - ".join(errs))
    global _resources_path
    _resources_path = p.parent / RESOURCES_FILE
    over = read_resources(_resources_path)
    if over.get("generators"):
        errs = resources_errors(over, generator_memory=gen["memory"])
        if "jvm_heap" not in over["generators"] and "memory" in over["generators"]:
            errs += resources_errors({"generators": {"jvm_heap": gen["jvm_heap"],
                                                     "memory": over["generators"]["memory"]}})
        if errs:
            raise LabError(f"Invalid resources file ({_resources_path}):\n  - " + "\n  - ".join(errs))
        gen.update({k: str(v) for k, v in over["generators"].items()})
    cfg["_path"] = str(p)
    cfg["_resources"] = over
    cfg["_results_dir"] = (ROOT / cfg["results"]["dir"]).resolve()
    return cfg


def split_errors(cfg: dict) -> list[str]:
    """What is wrong with `topology` and `split` (the address is checked when it is needed: `up --side server` on the
    server machine does not need it in the file)."""
    errs = []
    if cfg["topology"] not in TOPOLOGIES:
        return [f"topology must be one of {', '.join(TOPOLOGIES)}"]
    sp = cfg["split"]
    ports = {**sp["server"]["ports"], "registry": sp["registry"]["port"]}
    for k, v in ports.items():
        try:
            if not 1 <= int(v) <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            errs.append(f"split ports: {k} must be a port number (1-65535)")
    if cfg["topology"] == "split":
        if cfg["cluster"]["provider"] != "kind":
            errs.append("topology: split needs cluster.provider: kind (the lab creates both clusters)")
        if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", str(sp["server"]["name"] or "")):
            errs.append("split.server.name must be a cluster name (lowercase letters, digits and dashes)")
        elif sp["server"]["name"] == cfg["cluster"]["name"]:
            errs.append("split.server.name must differ from cluster.name (both clusters may run on one machine)")
    return errs


# ====================================================================== resources set on this machine
# `morfeo-lab resources` writes the CPU and memory chosen on this machine to config/resources.yaml, next to the lab
# configuration, and they are applied on top of lab.yaml and the application files. Those files keep their comments
# and stay as they are in git; this one is local (.gitignore).
RESOURCES_FILE = "resources.yaml"
RESOURCE_KEYS = {"generators": ("cpu", "memory", "jvm_heap"), "app": ("cpu", "memory"), "database": ("cpu", "memory")}
MIN_MEMORY = 64 * 2**20
MAX_HEAP_SHARE = 0.8   # JMeter needs memory besides its heap (threads, sockets, buffers)
_JVM_SIZE = re.compile(r"^\d+[kKmMgG]$")
_resources_path: Path = ROOT / "config" / RESOURCES_FILE   # set by load_lab to the folder of the lab configuration


def resources_path() -> Path:
    return _resources_path


def jvm_size(v) -> int:
    """Bytes of a JVM size such as '1g' or '1536m'."""
    t = str(v).strip()
    if not _JVM_SIZE.match(t):
        raise ValueError(t)
    return int(t[:-1]) * {"k": 2**10, "m": 2**20, "g": 2**30}[t[-1].lower()]


def check_quantity(kind: str, v) -> str | None:
    """None when `v` is a valid value of `kind` (cpu, memory or jvm_heap), else what is wrong with it."""
    try:
        if kind == "cpu":
            if parse_cpu(v) < 0.01:
                return f"'{v}' is less than 10m (0.01 CPU)"
        elif kind == "memory":
            if not re.fullmatch(r"\d+(\.\d+)?(Ki|Mi|Gi|Ti|K|M|G|T)?", str(v).strip()):
                raise ValueError
            if parse_memory(v) < MIN_MEMORY:
                return f"'{v}' is less than 64Mi"
        else:
            jvm_size(v)
    except (TypeError, ValueError):
        return {"cpu": f"'{v}' is not a CPU amount (for example 2, 1.5 or 500m)",
                "memory": f"'{v}' is not a memory amount (for example 768Mi or 2Gi)",
                "jvm_heap": f"'{v}' is not a JVM size (for example 1g or 1536m)"}[kind]
    return None


def resources_errors(data: dict, generator_memory=None) -> list[str]:
    """What is wrong with the content of resources.yaml. `generator_memory`: the memory of a generator when the file
    does not set it, to check that the heap of JMeter fits in it."""
    errs = unknown_keys(data, {"generators": {k: None for k in RESOURCE_KEYS["generators"]}, "applications": {}})
    gen = data.get("generators") or {}
    for k in RESOURCE_KEYS["generators"]:
        if k in gen and (bad := check_quantity("jvm_heap" if k == "jvm_heap" else k, gen[k])):
            errs.append(f"generators.{k}: {bad}")
    apps = data.get("applications") or {}
    if not isinstance(apps, dict):
        return errs + ["applications must be a mapping <application>: {app: ..., database: ...}"]
    for name, parts in apps.items():
        if not isinstance(parts, dict):
            errs.append(f"applications.{name} must be a mapping with app and/or database")
            continue
        errs += unknown_keys(parts, {"app": {k: None for k in RESOURCE_KEYS["app"]},
                                     "database": {k: None for k in RESOURCE_KEYS["database"]}}, f"applications.{name}.")
        for part in ("app", "database"):
            for k, v in (parts.get(part) or {}).items():
                if k in RESOURCE_KEYS[part] and (bad := check_quantity(k, v)):
                    errs.append(f"applications.{name}.{part}.{k}: {bad}")
    memory = gen.get("memory", generator_memory)
    if not errs and "jvm_heap" in gen and memory is not None:
        if jvm_size(gen["jvm_heap"]) > MAX_HEAP_SHARE * parse_memory(memory):
            errs.append(f"generators.jvm_heap {gen['jvm_heap']} does not fit in a generator of {memory}: keep it at "
                        f"{MAX_HEAP_SHARE:.0%} of the memory or less (JMeter needs memory besides its heap)")
    return errs


def read_resources(path: Path) -> dict:
    """The resources set on this machine ({} when none), checked."""
    if not path.exists():
        return {}
    data = read_yaml(path)
    errs = resources_errors(data)
    if errs:
        raise LabError(f"Invalid resources file ({path}):\n  - " + "\n  - ".join(errs) +
                       "\nFix it, or delete it to use lab.yaml and the application files as they are.")
    return data


def _with_resources(resources: dict, chosen: dict) -> dict:
    """Kubernetes resources with the CPU and memory chosen: requests and limits alike, so that the pod gets exactly
    that (Guaranteed) and measurements do not depend on what the rest of the machine is doing."""
    out = copy.deepcopy(resources or {})
    for side in ("requests", "limits"):
        out.setdefault(side, {}).update({k: str(v) for k, v in chosen.items()})
    return out


# ====================================================================== application (target) files
TARGET_DEFAULTS: dict = {
    "name": None,
    "description": "",
    "artifact": {"jar": None, "image": None, "java_version": 21},
    "runtime": {
        "port": 8080,
        "scheme": "http",
        "replicas": 1,
        "java_opts": "-XX:MaxRAMPercentage=75.0",
        "args": "",
        "env": {},
        "resources": {"requests": {"cpu": "1", "memory": "512Mi"}, "limits": {"cpu": "1", "memory": "512Mi"}},
    },
    "health": {"type": "tcp", "path": "/", "liveness_path": None, "startup_timeout": 180},
    "logs": {"env": None, "files": []},
    "dependencies": {"postgres": None},
    "metrics": {"jmx": True, "profiling": None},
    "client": {"properties": {}, "keystore": None, "truststore": None},
    "slo": {"p95_ms": 500, "p99_ms": 1500, "error_rate_pct": 1.0, "min_throughput_rps": None, "endpoints": {}},
}

POSTGRES_DEFAULTS: dict = {
    "image": "postgres:16",
    "database": "app",
    "user": "app",
    "password": "app",
    "port": 5432,
    "env": {},
    "reset_sql": None,
    # stress tests (`morfeo-lab stress`): SQL that adds the accounts of the plan, with {pool_prefix}, {pool},
    # {pool_width}, {rich_prefix}, {rich} and {rich_width}
    "stress_seed_sql": None,
    "args": [],
    "resources": {"requests": {"cpu": "500m", "memory": "512Mi"}, "limits": {"cpu": "1", "memory": "1Gi"}},
}

KEYSTORE_KEYS = {"file": None, "password": None, "type": None}
_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
SERVICE = "app"   # in-cluster DNS name of the application


def target_files() -> list[Path]:
    return sorted(ROOT.joinpath("targets").glob("*.yaml"))


def resolve_candidates(spec, what: str, base: Path = ROOT, required: bool = True) -> Path | None:
    """`spec` is a path or glob, or a list of them: the first that matches wins. ${ENV:-default} is expanded.
    Each pattern must match exactly one file, otherwise the choice would be ambiguous."""
    cands = [c for c in (spec if isinstance(spec, list) else [spec]) if c]
    tried = []
    for c in cands:
        c = expand_env(str(c))
        if "${" in c:
            tried.append(f"{c} (variable not set)")
            continue
        pat = Path(c).expanduser()
        pat = pat if pat.is_absolute() else base / pat
        matches = [m for m in sorted(glob.glob(str(pat))) if Path(m).is_file()]
        if len(matches) == 1:
            return Path(matches[0]).resolve()
        if len(matches) > 1:
            raise LabError(f"{what}: '{c}' matches {len(matches)} files "
                           f"({', '.join(Path(m).name for m in matches[:5])}); keep only one or be more specific")
        tried.append(c)
    if required:
        raise LabError(f"{what}: file not found. Tried:\n      " + "\n      ".join(tried or ["(nothing configured)"]))
    return None


@dataclass
class Target:
    data: dict
    path: Path
    jar_override: str | None = None
    secrets: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def port(self) -> int:
        return int(self.data["runtime"]["port"])

    @property
    def scheme(self) -> str:
        return self.data["runtime"]["scheme"]

    @property
    def replicas(self) -> int:
        return int(self.data["runtime"]["replicas"])

    def url(self, app_ns: str) -> str:
        return f"{self.scheme}://{SERVICE}.{app_ns}.svc.cluster.local:{self.port}"

    @property
    def jar(self) -> Path | None:
        """The JAR to deploy: --jar when given, else the first candidate of `artifact.jar` that exists."""
        if self.jar_override:
            return resolve_candidates(self.jar_override, f"--jar for '{self.name}'", base=Path.cwd())
        spec = self.data["artifact"].get("jar")
        return resolve_candidates(spec, f"JAR of '{self.name}' (artifact.jar)") if spec else None

    @property
    def image(self) -> str | None:
        """The ready-made image, unless a JAR was given on the command line."""
        if self.jar_override:
            return None
        return expand_env(self.data["artifact"].get("image"))

    @property
    def postgres(self) -> dict | None:
        return self.data["dependencies"].get("postgres")


def load_target(ref: str, *, jar: str | None = None, replicas: int | None = None, check_files: bool = True) -> Target:
    """`ref` is a path or a bare name looked up in targets/<name>.yaml."""
    p = Path(ref)
    if not p.is_file():
        cand = ROOT / "targets" / f"{ref}.yaml"
        if not cand.exists():
            avail = ", ".join(x.stem for x in target_files())
            raise LabError(f"Application file '{ref}' not found. Available: {avail or '(none)'}.\n"
                           "To add an application, create targets/<name>.yaml (see docs/TARGETS.md).")
        p = cand
    raw = read_yaml(p)
    errs = unknown_keys(raw, {**TARGET_DEFAULTS, "dependencies": {"postgres": None}})
    pg_raw = (raw.get("dependencies") or {}).get("postgres")
    if isinstance(pg_raw, dict):
        errs += unknown_keys(pg_raw, POSTGRES_DEFAULTS, "dependencies.postgres.")
    for kind in ("keystore", "truststore"):
        ks = (raw.get("client") or {}).get(kind)
        if isinstance(ks, dict):
            errs += unknown_keys(ks, KEYSTORE_KEYS, f"client.{kind}.")
    t = deep_merge(TARGET_DEFAULTS, raw)
    if replicas is not None:
        t["runtime"]["replicas"] = int(replicas)
    if not _NAME.match(str(t.get("name") or "")):
        errs.append("name: lowercase letters, digits and '-' only (at most 40 characters)")
    art = t["artifact"]
    if not jar and bool(art.get("jar")) == bool(art.get("image")):
        errs.append("artifact: set either `jar` or `image` (exactly one)")
    if t["health"]["type"] not in ("tcp", "http"):
        errs.append("health.type must be tcp or http")
    if t["runtime"]["scheme"] not in ("http", "https"):
        errs.append("runtime.scheme must be http or https")
    if not isinstance(t["runtime"].get("env"), dict):
        errs.append("runtime.env must be a mapping VARIABLE: value")
    for key, lo, hi in (("replicas", 1, 100), ("port", 1, 65535)):
        try:
            t["runtime"][key] = int(t["runtime"][key])
            if not lo <= t["runtime"][key] <= hi:
                raise ValueError
        except (TypeError, ValueError):
            errs.append(f"runtime.{key} must be a whole number between {lo} and {hi}")
    try:
        t["health"]["startup_timeout"] = int(t["health"]["startup_timeout"])
    except (TypeError, ValueError):
        errs.append("health.startup_timeout must be a number of seconds")
    if any(not str(f).startswith("/") for f in t["logs"].get("files") or []):
        errs.append("logs.files must be absolute paths inside the container")
    pg = t["dependencies"].get("postgres")
    if pg is not None:
        t["dependencies"]["postgres"] = pg = deep_merge(POSTGRES_DEFAULTS, pg)
        if pg.get("reset_sql"):
            try:
                f = resolve_candidates(pg["reset_sql"], f"reset_sql of '{t.get('name')}'", required=check_files)
                pg["_reset_sql_path"] = str(f) if f else None
            except LabError as e:
                errs.append(str(e))
    cl = t["client"]
    if not isinstance(cl.get("properties") or {}, dict):
        errs.append("client.properties must be a mapping")
    for kind in ("keystore", "truststore"):
        ks = cl.get(kind)
        if not ks:
            continue
        if not isinstance(ks, dict) or not ks.get("file"):
            errs.append(f"client.{kind} must be a mapping with at least `file`")
            continue
        if ks.get("password") is not None:
            ks["password"] = expand_env(str(ks["password"]))
        if check_files:
            try:
                ks["_path"] = str(resolve_candidates(ks["file"], f"client.{kind}.file"))
            except LabError as e:
                errs.append(str(e))
    if errs:
        raise LabError(f"Invalid application file ({p}):\n  - " + "\n  - ".join(errs))
    chosen = ((read_resources(resources_path()).get("applications") or {}).get(t["name"]) or {})
    if chosen.get("app"):
        t["runtime"]["resources"] = _with_resources(t["runtime"]["resources"], chosen["app"])
    if chosen.get("database") and pg is not None:
        pg["resources"] = _with_resources(pg["resources"], chosen["database"])
    t["_resources_set"] = {k: v for k, v in chosen.items() if v}
    return Target(t, p, jar)


def dependency_env(t: dict, app_ns: str) -> dict:
    """The variables that tell the application where its dependencies are, rendered from the target."""
    env = {}
    pg = t["dependencies"].get("postgres")
    if pg:
        ctx = {"host": f"postgres.{app_ns}.svc.cluster.local", "port": pg["port"],
               "database": pg["database"], "user": pg["user"], "password": pg["password"]}
        for k, v in (pg.get("env") or {}).items():
            env[k] = str(v).format(**ctx)
    return env


def client_properties(t: Target) -> dict:
    """JMeter properties for the generators, with ${ENV} expanded (the values may be secrets)."""
    props = {}
    for k, v in (t.data["client"].get("properties") or {}).items():
        val = expand_env(str(v))
        if re.search(r"\$\{(env:)?[A-Za-z_]\w*\}", val):
            raise LabError(f"'{t.name}': client.properties.{k} uses an environment variable that is not set")
        props[str(k)] = val
    return props
