"""Compara lo que registra Spring (truth/*.txt, que imprime MappingDump) con lo que encuentra `morfeo scan`.

Uso: python compare.py <jar>...   (desde esta carpeta, con morfeo instalado)
Escribe el endpoints.json de cada jar en out/ y una línea por aplicación: encontrados/reales, los que faltan y los
que sobran. Sale con código 1 si falta o sobra alguno.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

# El router de Micronaut añade un HEAD a cada GET por su cuenta: en esa aplicación HEAD solo cuenta si no hay GET
IMPLICIT_HEAD = {"m1-micronaut-1.0"}
CONTEXT = {"s1-mvc-1.0": "/clinic"}   # server.servlet.context-path de s1 (Spring no lo incluye en sus rutas)

def join(*parts):
    p = "/" + "/".join(x.strip("/") for x in parts if x and x.strip("/"))
    return p

def truth(name):
    out, base, rest = set(), "", []
    for line in Path(f"truth/{name}.txt").read_text(encoding="utf-8-sig").splitlines():
        kind, _, body = line[5:].partition(" ")
        if kind == "annotated":
            body = re.sub(r"^\{(\w+) (/\S*)\}$", r"{\1 [\2]}", body)   # WebFlux prints {GET /x}
            m = re.match(r"\{(?:\[([^\]]*)\]|(\w+))? ?\[([^\]]*)\]", body)
            methods = (m.group(1) or m.group(2) or "").replace(" ", "").split(",") if (m.group(1) or m.group(2)) else ["ANY"]
            for path in m.group(3).split(" || "):
                path = re.sub(r"\{[?&#][^}]*\}", "", path) or "/"   # Micronaut: {?max,offset} es query
                for meth in methods:
                    out.add(f"{meth} {path}")
        elif kind == "functional":
            # [/person] [Accept: application/json] (GET && /{id}), [/person] POST, ((GET && /a) || (GET && /b))
            head = body.split("(")[0]
            prefixes = [p for p in re.findall(r"\[([^\]]*)\]", head) if p.startswith("/")]   # [Accept: …] is no path
            pairs = re.findall(r"\((\w+) && (/[^)\s]*|)\)", body)
            if not pairs:   # a method without a path: the route is the prefix itself
                pairs = [(body.split()[-1], "")]
            for method, path in pairs:
                out.add(f"{method} {join(*prefixes, path)}")
        elif kind == "rest-base":
            base = body.strip() if body.strip() != "null" else ""
        elif kind in ("rest", "rest-search"):
            rest.append((kind, body))
    for kind, body in rest:
        if kind == "rest":
            path = re.search(r"path=(\S+)", body).group(1)
            if "exported=false" in body:
                continue
            for where, suffix in (("collection", ""), ("item", "/{id}")):
                for meth in re.search(where + r"=\[([^\]]*)\]", body).group(1).split(", "):
                    if meth not in ("HEAD", "OPTIONS"):
                        out.add(f"{meth} {join(base, path, suffix)}")
        else:
            path = body.split()[0]
            if "exported=true" in body:
                out.add(f"GET {join(base, path)}")
                out.add(f"GET {join(base, path.rsplit('/search', 1)[0], 'search')}")
    ctx = CONTEXT.get(name, "")
    return {f"{e.split(' ', 1)[0]} {join(ctx, e.split(' ', 1)[1]) if e.split(' ', 1)[1] != '/' or not ctx else ctx}" for e in out}

def without_implicit_head(ids):
    gets = {i.split(" ", 1)[1] for i in ids if i.startswith("GET ")}
    return {i for i in ids if not (i.startswith("HEAD ") and i.split(" ", 1)[1] in gets)}


def scanned(jar, name):
    out = Path("out") / f"{name}.endpoints.json"
    out.parent.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "morfeo", "scan", jar, "-o", str(out)], check=True, capture_output=True)
    d = json.loads(out.read_text(encoding="utf-8"))
    return {f"{e['method']} {e['path']}" for e in d["endpoints"]}, d

total_t = total_f = 0
bad = False
for jar in sys.argv[1:]:
    name = Path(jar).stem
    t = truth(name)
    s, doc = scanned(jar, name)
    if name in IMPLICIT_HEAD:
        t, s = without_implicit_head(t), without_implicit_head(s)
    found = t & s
    total_t += len(t)
    total_f += len(found)
    bad = bad or bool(s - t)
    print(f"{name:18} {len(found):3}/{len(t):<3} missing={sorted(t - s)} extra={sorted(s - t)}")
print(f"TOTAL {total_f}/{total_t}")
sys.exit(0 if total_f == total_t and not bad else 1)
