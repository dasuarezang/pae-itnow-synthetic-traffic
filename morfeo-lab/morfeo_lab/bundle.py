"""`morfeo-lab bundle`: everything MORFEO needs, in one folder per architecture, for machines without the internet.

On a machine with the internet (and Docker), `bundle` writes dist/morfeo-offline-<arch>/:

  images/*.tar.gz   every image MORFEO uses, for that architecture only: the tools image (docker/), the load
                    generator and the application agents of the lab, the Kubernetes node of kind, Prometheus, Grafana,
                    PostgreSQL and its exporter, and the Java base the application image is built on
  manifest.json     what is in images/, for `morfeo load` (the launchers), which checks the architecture
  morfeo-src.zip    the code of MORFEO at this commit
  jars/             the JAR of each application file in targets/ that has one (bank-api for the demo)
  LEEME.txt         what to do with it

On the other machine, Docker is all that has to be installed: `morfeo load <folder>` puts the images into its Docker,
and from then on `up`, `deploy`, `run` and `stress` find every image there (they never pull or build what exists).

amd64 is Windows and Linux PCs and Intel Macs; arm64 is Macs with Apple chips. An architecture other than the one of
this machine needs Docker's containerd image store (the default of Docker Desktop since 4.34): it keeps every platform
of an image under one tag. Its builds run under emulation and are slower.
"""
from __future__ import annotations

import gzip
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import load_target, target_files
from .console import hint, info, kv, ok, step, task, warn
from .errors import LabError
from .images import AGENTS_DIR, GENERATOR_DIR, Images, agents_image, docker_platform, generator_image
from .kube import Kube
from .paths import ROOT, rel
from .shell import cmd_name, out, run

REPO = ROOT.parent
TOOLS_DIR = REPO / "docker"
DIST = REPO / "dist"
PULL_TRIES = 4   # a flaky network: each pull is tried again a few times before giving up
README = """MORFEO sin internet ({arch})
================================

Esta carpeta lleva todo lo que MORFEO necesita. En el PC solo hay que tener instalado Docker Desktop (Windows y
macOS) o Docker Engine (Linux), y abierto.

1. Descomprimid morfeo-src.zip en una carpeta sin caracteres raros (por ejemplo C:\\MORFEO o ~/MORFEO).
2. Copiad el .jar de jars/ a backend-java/target/ dentro de esa carpeta (para la demo con bank-api).
3. Desde esa carpeta, cargad las imágenes en Docker (una vez, unos minutos):
     Windows:        .\\morfeo.cmd load <ruta de esta carpeta>
     Linux / macOS:  ./morfeo load <ruta de esta carpeta>
4. Ya está. Los comandos de siempre, con el lanzador delante:
     .\\morfeo.cmd morfeo generate --jar backend-java/target/bank-api-stress.jar --logs morfeo-python/trafico.json --out-dir build
     .\\morfeo.cmd lab up
     .\\morfeo.cmd lab deploy bank-api
     .\\morfeo.cmd lab run morfeo-lab/scenarios/plan-demo-10min.jmx --generators 1 --tag demo
   Grafana: http://localhost:3000

Versión: commit {commit}, imagen de herramientas {tools}, creada el {created}.
Esta carpeta es para {arch_text}. Para la otra arquitectura hay otra carpeta.
"""
ARCH_TEXT = {"amd64": "PCs con Windows o Linux y Macs con Intel (amd64)",
             "arm64": "Macs con chip Apple M1, M2, M3 o M4 (arm64)"}


def tools_image() -> str:
    return f"morfeo/tools:{(TOOLS_DIR / 'VERSION').read_text(encoding='utf-8').strip()}"


def wanted(lab: dict) -> list[tuple[str, str]]:
    """(image, what) of every image MORFEO uses on a machine without the internet."""
    images = [(tools_image(), "MORFEO tools"), (generator_image(lab), "load generator"),
              (agents_image(), "application agents"), (lab["cluster"]["node_image"], "Kubernetes node (kind)")]
    mon = lab["monitoring"]
    if mon["enabled"]:
        images += [(mon["prometheus_image"], "Prometheus")]
        if mon["grafana"]:
            images += [(mon["grafana_image"], "Grafana")]
    exporter = mon["enabled"] and mon["postgres_exporter"]
    for f in target_files():
        t = load_target(str(f), check_files=False)
        if t.postgres:
            images.append((t.postgres["image"], f"PostgreSQL of {t.name}"))
            if exporter:
                images.append((mon["postgres_exporter_image"], "PostgreSQL exporter"))
        if t.data["artifact"].get("jar"):
            images.append((f"eclipse-temurin:{t.data['artifact'].get('java_version', 21)}-jre",
                           f"Java base of {t.name}"))
        elif t.data["artifact"].get("image"):
            images.append((t.data["artifact"]["image"], f"image of {t.name}"))
    seen, out_ = set(), []
    for image, what in images:
        if image not in seen:
            seen.add(image)
            out_.append((image, what))
    return out_


def containerd_store() -> bool:
    return "io.containerd.snapshotter" in out(["docker", "info", "--format", "{{json .DriverStatus}}"], check=False)


def _pull(image: str, platform: str):
    last = ""
    for attempt in range(1, PULL_TRIES + 1):
        res = run(["docker", "pull", "--platform", platform, image], check=False, capture=True, quiet=True,
                  timeout=3600)
        if res.returncode == 0:
            return
        last = (res.stderr or res.stdout or "").strip().splitlines()[-1:] or ["?"]
        last = last[0]
        time.sleep(5 * attempt)
    raise LabError(f"Could not pull {image} for {platform} after {PULL_TRIES} tries: {last[:200]}\n"
                   "Check the internet connection of Docker and run bundle again (what is done is kept).")


def _save(image: str, platform: str, dest: Path) -> int:
    """docker save of one platform of `image`, gzipped into `dest`. Its size in bytes."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    proc = subprocess.Popen(["docker", "save", "--platform", platform, image], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    with gzip.open(tmp, "wb", compresslevel=1) as fh:
        shutil.copyfileobj(proc.stdout, fh, 1 << 20)
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        tmp.unlink(missing_ok=True)
        raise LabError(f"docker save {image} ({platform}) failed: {err.strip()[-300:]}")
    tmp.replace(dest)
    return dest.stat().st_size


def _file_name(image: str) -> str:
    return image.replace("/", "_").replace(":", "_").replace("@", "_") + ".tar.gz"


def _commit() -> str:
    res = run(["git", "-c", "safe.directory=*", "-C", str(REPO), "rev-parse", "--short", "HEAD"], check=False,
              capture=True, quiet=True)
    return res.stdout.strip() if res.returncode == 0 else "?"


def _code(dest: Path):
    res = run(["git", "-c", "safe.directory=*", "-C", str(REPO), "archive", "--format=zip", "-o",
               str(dest / "morfeo-src.zip"), "HEAD"], check=False, capture=True, quiet=True)
    if res.returncode != 0:
        raise LabError(f"Could not pack the code with git archive: {(res.stderr or '').strip()[-300:]}")
    dirty = run(["git", "-c", "safe.directory=*", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no"],
                check=False, capture=True, quiet=True).stdout.strip()
    if dirty:
        warn("morfeo-src.zip has the last commit: changes not committed yet are not in it")


def _jars(dest: Path) -> list[str]:
    copied = []
    for f in target_files():
        t = load_target(str(f), check_files=False)
        if not t.data["artifact"].get("jar"):
            continue
        try:
            jar = t.jar
        except LabError:
            warn(f"{t.name}: its JAR is not built, so it is not in the bundle (build it and run bundle again)")
            continue
        (dest / "jars").mkdir(exist_ok=True)
        shutil.copy2(jar, dest / "jars" / jar.name)
        copied.append(jar.name)
    return copied


def bundle(lab: dict, arches: list[str], out_dir: str | None) -> int:
    for a in arches:
        if a not in ("amd64", "arm64"):
            raise LabError(f"--arch {a}: amd64 (Windows, Linux, Intel Macs) or arm64 (Macs with Apple chips)")
    native = (docker_platform() or "linux/amd64").split("/")[1]
    if any(a != native for a in arches) and not containerd_store():
        raise LabError(f"This Docker keeps one platform per image, so it cannot prepare {', '.join(arches)} at once.\n"
                       "Turn on the containerd image store (Docker Desktop → Settings → General → \"Use containerd for "
                       f"pulling and storing images\") or bundle only {native} here.")
    platforms = [f"linux/{a}" for a in arches]
    images = Images(lab, Kube(lab))
    todo = wanted(lab)

    step(f"Images for {', '.join(arches)}")
    built = {generator_image(lab): (GENERATOR_DIR, {"JMETER_PLUGINS": ",".join(lab["generators"]["jmeter_plugins"])}),
             agents_image(): (AGENTS_DIR, None), tools_image(): (TOOLS_DIR, None)}
    for image, what in todo:
        if image in built:
            context, args = built[image]
            images.build(image, context, build_args=args, platforms=platforms,
                         label=f"Building the {what} image for {', '.join(arches)}", done=f"{what} built")
        else:
            with task(f"Pulling {what} ({image})", done=f"{what} ready  {image}"):
                for p in platforms:
                    _pull(image, p)

    commit, created = _commit(), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    for arch in arches:
        dest = Path(out_dir).resolve() / f"morfeo-offline-{arch}" if out_dir else DIST / f"morfeo-offline-{arch}"
        (dest / "images").mkdir(parents=True, exist_ok=True)
        step(f"Folder for {arch}  {rel(dest)}")
        listed = []
        for image, what in todo:
            target = dest / "images" / _file_name(image)
            with task(f"Saving {what}", done=f"{what} saved"):
                size = _save(image, f"linux/{arch}", target)
            listed.append({"image": image, "what": what, "file": f"images/{target.name}", "bytes": size})
        _code(dest)
        jars = _jars(dest)
        manifest = {"format": 1, "arch": arch, "commit": commit, "created": created, "tools": tools_image(),
                    "images": listed, "jars": jars}
        (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (dest / "LEEME.txt").write_text(README.format(arch=arch, commit=commit, tools=tools_image(), created=created,
                                                      arch_text=ARCH_TEXT[arch]), encoding="utf-8")
        total = sum(i["bytes"] for i in listed) + (dest / "morfeo-src.zip").stat().st_size
        ok(f"{len(listed)} images, the code and {len(jars)} JAR(s): {total / 2**30:.1f} GB")
    step("Bundle ready")
    for arch in arches:
        kv(arch, ARCH_TEXT[arch])
    info("Copy each folder to the pendrive. On the other machine: unzip morfeo-src.zip and follow LEEME.txt.")
    hint(f"To check it here: {cmd_name().replace(' lab', '')} load <folder>")
    return 0
