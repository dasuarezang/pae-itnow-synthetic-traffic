"""Quarkus: la lista real de rutas sale del OpenAPI que Quarkus genera al compilar (target/openapi/openapi.json)."""
import json
import sys

doc = json.load(open(sys.argv[1], encoding="utf-8"))
for path, ops in doc["paths"].items():
    for method in ops:
        if method in ("get", "post", "put", "delete", "patch", "head", "options"):
            print(f"DUMP annotated {{{method.upper()} [{path}]}}")
