"""Escaneo de un .jar o .war completo: devuelve el documento de endpoints.json."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from morfeo.common import SCHEMA_VERSION, read_json, write_json
from morfeo.jar_scanner.appconfig import AppConfig, load_app_config
from morfeo.jar_scanner.classfile import ClassFile, ClassFormatError, parse_class
from morfeo.jar_scanner.datarest import LIBRARY as DATA_REST_LIBRARY
from morfeo.jar_scanner.datarest import find_data_rest_endpoints
from morfeo.jar_scanner.dto import SchemaBuilder
from morfeo.jar_scanner.functional import find_functional_endpoints
from morfeo.jar_scanner.jarfile import JarArchive, class_version_range
from morfeo.jar_scanner.javalin import find_javalin_endpoints
from morfeo.jar_scanner.jaxrs import find_jaxrs_endpoints
from morfeo.jar_scanner.micronaut import find_micronaut_endpoints
from morfeo.jar_scanner.model import Endpoint
from morfeo.jar_scanner.paths import join_paths, normalize_path
from morfeo.jar_scanner.spring import find_spring_endpoints

STRING_SCHEMA = {"type": "string", "java_type": "java.lang.String"}


def _context_path(config: AppConfig, warnings: list[str], reactive: bool = False) -> str:
    """``server.servlet.context-path`` más ``spring.mvc.servlet.path`` (WebFlux: ``spring.webflux.base-path``), o vacío."""
    parts = []
    keys = ("spring.webflux.base-path",) if reactive else ("server.servlet.context-path", "spring.mvc.servlet.path")
    for key in keys:
        value = config.get(key)
        if not value:
            continue
        value, unresolved = config.resolve(value.strip())
        for placeholder in unresolved:
            warnings.append(f"placeholder sin resolver en {key}: {placeholder}")
        parts.append(value)
    joined = join_paths(*parts) if parts else ""
    return "" if joined == "/" else joined


def _guarded(framework: str, warnings: list[str], empty: Any, find: Any, *args: Any) -> Any:
    """Un detector de endpoints; un operando de bytecode corrupto que no se pudo leer lo deja sin resultados con un
    aviso, en vez de tumbar el escaneo entero."""
    try:
        return find(*args)
    except ClassFormatError as exc:
        warnings.append(f"{framework}: bytecode ilegible ({exc}); no se incluyen sus endpoints")
        return empty


def _dedupe(endpoints: list[Endpoint], warnings: list[str]) -> list[Endpoint]:
    kept: dict[str, Endpoint] = {}
    for e in sorted(endpoints, key=lambda x: (x.source_class, x.source_method, x.source_descriptor)):
        first = kept.get(e.id)
        if first is None:
            kept[e.id] = e
            continue
        first.add_note(f"también lo declara {e.source_class}.{e.source_method}; se conserva el primero")
        warnings.append(f"endpoint duplicado {e.id}: {first.source_class}.{first.source_method} y {e.source_class}.{e.source_method}")
    return sorted(kept.values(), key=lambda x: (x.path, x.method))


def scan_jar(
    jar_path: str | Path,
    *,
    packages: Sequence[str] | None = None,
    detect_javalin: bool = True,
    apply_context_path: bool = True,
    include_lib: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Descubre los endpoints HTTP de un .jar o .war (docs/contracts.md, sección 1)."""
    warnings: list[str] = []
    jar_path = Path(jar_path)
    if jar_path.name == "quarkus-run.jar":   # Quarkus fast-jar: las clases de la aplicación están en app/
        app_jars = sorted((jar_path.parent / "app").glob("*.jar"))
        if len(app_jars) == 1:
            warnings.append(f"quarkus-run.jar es solo el lanzador: se escanea {app_jars[0].name} (carpeta app/)")
            jar_path = app_jars[0]
        else:
            warnings.append("quarkus-run.jar es solo el lanzador: escanea el jar de quarkus-app/app/ o construye un "
                            "uber-jar (quarkus.package.jar.type=uber-jar)")
    with JarArchive(jar_path) as jar:
        app, jar_warnings = jar.app_classes(packages, include_lib)
        warnings.extend(jar_warnings)
        classes: list[ClassFile] = []
        for c in app:
            try:
                cf = parse_class(c.data)
            except ClassFormatError as exc:
                warnings.append(f"clase ilegible {c.internal_name}: {exc}")
                continue
            jar.remember(cf)
            classes.append(cf)
        if not classes:
            warnings.append("no hay clases de la aplicación que escanear")

        schemas = SchemaBuilder(jar.load_class)
        config = load_app_config(jar.resource_text)
        endpoints = _guarded("Spring", warnings, [], find_spring_endpoints, classes, jar.load_class, schemas, config,
                             warnings)
        endpoints += _guarded("rutas funcionales", warnings, [], find_functional_endpoints, classes, jar.load_class,
                              schemas, warnings)
        if jar.has_library(DATA_REST_LIBRARY):
            endpoints += _guarded("Spring Data REST", warnings, [], find_data_rest_endpoints, classes, jar.load_class,
                                  schemas, config, warnings)
        if jar.has_library("spring-boot-actuator"):
            warnings.append("la aplicación incluye Spring Boot Actuator: sus endpoints (/actuator/…) no se incluyen")
        if detect_javalin:
            endpoints += _guarded("Javalin", warnings, [], find_javalin_endpoints, classes, jar.load_class, schemas,
                                  warnings)
        jaxrs, jaxrs_prefix = _guarded("Jakarta REST", warnings, ([], ""), find_jaxrs_endpoints, classes,
                                       jar.load_class, schemas, config, warnings)
        micronaut, micronaut_prefix = _guarded("Micronaut", warnings, ([], ""), find_micronaut_endpoints, classes,
                                               jar.load_class, schemas, config, warnings)

        reactive = jar.has_library("spring-webflux") and not jar.has_library("spring-webmvc")
        context_path = _context_path(config, warnings, reactive) if apply_context_path and endpoints else ""
        groups = [(endpoints, context_path)]
        if apply_context_path:
            groups += [(jaxrs, jaxrs_prefix), (micronaut, micronaut_prefix)]
            context_path = context_path or jaxrs_prefix or micronaut_prefix
        else:
            groups += [(jaxrs, ""), (micronaut, "")]
        for group, prefix in groups:
            for e in group:
                e.path = join_paths(prefix, e.path) if prefix else normalize_path(e.path)
                e.fill_path_params(STRING_SCHEMA)
                e.fill_consumes()
        endpoints = _dedupe(endpoints + jaxrs + micronaut, warnings)

        doc: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "generator": "morfeo.jar_scanner",
            "jar": {
                "file": jar.file_name,
                "sha256": jar.sha256,
                "layout": jar.layout,
                "main_class": jar.main_class,
                "start_class": jar.start_class,
                "class_versions": class_version_range(app),
            },
            "context_path": context_path,
            "frameworks": sorted({e.framework for e in endpoints}),
            "endpoints": [e.to_dict() for e in endpoints],
            "warnings": sorted(set(warnings)),
        }
    return doc


def write_endpoints(doc: dict[str, Any], path: str | Path) -> Path:
    return write_json(path, doc)


def load_endpoints(path: str | Path) -> dict[str, Any]:
    doc = read_json(path)
    if not isinstance(doc, dict) or "endpoints" not in doc:
        raise ValueError(f"{path} no es un endpoints.json válido")
    return doc
