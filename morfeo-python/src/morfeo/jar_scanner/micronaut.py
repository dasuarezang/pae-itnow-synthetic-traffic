"""Endpoints de Micronaut (3 y 4) a partir de las anotaciones del bytecode.

Reglas (comprobadas con el router de Micronaut 4):

- Controladores: clases concretas con ``@Controller`` (su ``value`` es el prefijo, ``/`` por defecto). Las
  interfaces ``@Client`` son clientes HTTP declarativos y no se incluyen.
- Métodos: ``@Get``, ``@Post``, ``@Put``, ``@Delete``, ``@Patch``, ``@Head``, ``@Options`` y ``@Trace``, con ``value``,
  ``uri`` o ``uris``. Se heredan de una interfaz que implemente el controlador.
- Plantillas RFC 6570: ``{?max,offset}`` (y ``{&…}``) son parámetros de query, no parte de la ruta; ``{/x}`` es un
  segmento opcional.
- Parámetros: ``@PathVariable``, ``@QueryValue``, ``@Header``, ``@CookieValue``, ``@Body``, ``@Part`` y
  ``@RequestBean``. Sin anotar: variable de la ruta si se llama como ella, de query si es un tipo simple, y el cuerpo
  si es un objeto en un método con cuerpo.
- Micronaut contesta HEAD a cada GET por su cuenta; solo se incluyen los ``@Head`` declarados.
- Prefijo: ``micronaut.server.context-path``.
"""

from __future__ import annotations

import re

from morfeo.jar_scanner.annotated import (
    ClassLoader,
    Handler,
    annotation_names,
    find,
    handlers,
    is_generated,
)
from morfeo.jar_scanner.appconfig import AppConfig
from morfeo.jar_scanner.classfile import (
    ACC_ABSTRACT,
    ACC_INTERFACE,
    Annotation,
    ClassFile,
    MemberInfo,
)
from morfeo.jar_scanner.descriptors import OBJECT, JavaType
from morfeo.jar_scanner.dto import (
    SchemaBuilder,
    annotation_value,
    as_strings,
    example_value,
    is_simple,
)
from morfeo.jar_scanner.model import JSON, MULTIPART, Body, Endpoint, Param
from morfeo.jar_scanner.paths import join_paths, path_variables
from morfeo.jar_scanner.spring import ancestors

FRAMEWORK = "micronaut"
A = "io.micronaut.http.annotation."
CONTROLLER = A + "Controller"
CLIENT = "io.micronaut.http.client.annotation.Client"
VERBS = {A + v.capitalize(): v for v in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE")}
PARAMS = {A + "PathVariable": "path", A + "QueryValue": "query", A + "Header": "header", A + "CookieValue": "cookie",
          A + "Part": "form"}
BODY = A + "Body"
REQUEST_BEAN = A + "RequestBean"
CONSUMES, PRODUCES = A + "Consumes", A + "Produces"
IGNORED_TYPES = {"io.micronaut.http.HttpRequest", "io.micronaut.http.HttpHeaders", "io.micronaut.http.HttpParameters",
                 "io.micronaut.http.MutableHttpResponse", "io.micronaut.http.cookie.Cookies", "java.security.Principal",
                 "io.micronaut.security.authentication.Authentication", "io.micronaut.http.server.types.files.SystemFile"}
_EXPANSION = re.compile(r"\{([?&#])([^}]*)\}")
_OPTIONAL_SEGMENT = re.compile(r"\{/([^}]*)\}")
_BODYLESS = {"GET", "HEAD", "DELETE", "OPTIONS", "TRACE"}


def split_template(uri: str) -> tuple[str, list[str]]:
    """``/cards{?max,offset}`` a (``/cards``, [max, offset]); ``/x{/id}`` a ``/x/{id}``."""
    query: list[str] = []
    for m in _EXPANSION.finditer(uri):
        if m.group(1) in "?&":
            query += [v.strip().rstrip("*") for v in m.group(2).split(",") if v.strip()]
    path = _EXPANSION.sub("", uri)
    path = _OPTIONAL_SEGMENT.sub(lambda m: "/" + "/".join("{" + v.strip() + "}" for v in m.group(1).split(",")), path)
    return path, query


def header_name(param: str) -> str:
    """Nombre de cabecera que Micronaut deduce del parámetro: ``contentType`` da ``Content-Type``."""
    return "-".join(w.capitalize() for w in re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", param).split())


class MicronautScanner:
    def __init__(self, classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, warnings: list[str]) -> None:
        self.classes = [c for c in classes if not is_generated(c)]
        self.load = load
        self.schemas = schemas
        self.warnings = warnings

    def endpoints(self) -> list[Endpoint]:
        out: list[Endpoint] = []
        for cls in self.classes:
            if cls.access_flags & (ACC_INTERFACE | ACC_ABSTRACT):
                if find(cls.annotations, CLIENT) is not None and any(_verbs(m) for m in cls.methods):
                    self.warnings.append(f"{cls.name}: cliente HTTP de Micronaut (@Client); sus métodos no son endpoints")
                continue
            ctrl = find(cls.annotations, CONTROLLER)
            if ctrl is None:
                continue
            prefix = str(annotation_value(ctrl, "value") or "/")
            supers = ancestors(cls, self.load)
            for h, impl in handlers(cls, supers, lambda m: bool(_verbs(m))):
                out.extend(self._build(cls, h, impl, prefix, ctrl))
        return out

    def _build(self, cls: ClassFile, h: Handler, impl: MemberInfo | None, prefix: str, ctrl: Annotation) -> list[Endpoint]:
        out = []
        consumes = as_strings(annotation_value(find(h.method.annotations, CONSUMES), "value")) \
            if find(h.method.annotations, CONSUMES) is not None else []
        produces = as_strings(annotation_value(find(h.method.annotations, PRODUCES), "value")) \
            if find(h.method.annotations, PRODUCES) is not None else []
        for ann in h.method.annotations:
            verb = VERBS.get(ann.type_name)
            if verb is None:
                continue
            uris = as_strings(annotation_value(ann, "uris")) or as_strings(annotation_value(ann, "value", "uri")) or ["/"]
            for consume in as_strings(ann.get("consumes")) or [None]:
                for uri in uris:
                    path, query = split_template(uri)
                    e = Endpoint(verb, join_paths(prefix, path), FRAMEWORK, cls.name, h.method.name, h.method.descriptor,
                                 consumes=[consume] if consume else list(consumes),
                                 produces=as_strings(ann.get("produces")) or list(produces))
                    self._parameters(e, h, impl, set(query))
                    out.append(e)
                    if consume is not None:
                        break
        return out

    def _parameters(self, e: Endpoint, h: Handler, impl: MemberInfo | None, query_vars: set[str]) -> None:
        types = h.parameter_types()
        variables = set(path_variables(e.path))
        for i, t in enumerate(types):
            anns = h.parameter_annotations(i)
            names = annotation_names(anns)
            optional = t.kind == "class" and t.name == "java.util.Optional"
            inner = (t.arg(0) or OBJECT) if optional else t
            if inner.kind == "class" and inner.name in IGNORED_TYPES:
                continue
            name = h.parameter_name(i, types, impl) or f"arg{i}"
            if REQUEST_BEAN in names:
                e.add_note(f"parámetro {i} con @RequestBean: sus campos no se incluyen")
                continue
            if BODY in names:
                body_ann = find(anns, BODY)
                field = annotation_value(body_ann, "value") if body_ann is not None else None
                if isinstance(field, str) and field:
                    self._body_property(e, field, inner, anns)
                else:
                    self._body(e, inner, anns)
                continue
            where_ann = next((a for a in anns if a.type_name in PARAMS), None)
            if where_ann is not None:
                given = annotation_value(where_ann, "value", "name")
                where = PARAMS[where_ann.type_name]
                pname = given if isinstance(given, str) and given else (header_name(name) if where == "header" else name)
                self._add(e, pname, where, inner, anns, required=where == "path")
            elif name in variables:
                self._add(e, name, "path", inner, anns, required=True)
            elif name in query_vars or is_simple(inner, self.load):
                self._add(e, name, "query", inner, anns, required=False)
            elif any(n.startswith("io.micronaut.") for n in names):
                continue   # @RequestAttribute, @Value… no vienen de la petición
            elif e.method not in _BODYLESS:
                self._body(e, inner, anns)

    def _add(self, e: Endpoint, name: str, where: str, t: JavaType, anns: tuple[Annotation, ...], *, required: bool) -> None:
        e.add_param(Param(name, where, t.display(), self.schemas.schema(t, anns), required))
        if where == "form" and not e.consumes:
            e.consumes = [MULTIPART]

    def _body(self, e: Endpoint, t: JavaType, anns: tuple[Annotation, ...]) -> None:
        if e.body is None:
            schema = self.schemas.schema(t, anns)
            e.body = Body(t.display(), e.consumes[0] if e.consumes else JSON, schema, example_value(schema))

    def _body_property(self, e: Endpoint, field: str, t: JavaType, anns: tuple[Annotation, ...]) -> None:
        """``@Body("name") String name``: una propiedad del objeto JSON del cuerpo."""
        if e.body is None:
            e.body = Body("java.util.Map", e.consumes[0] if e.consumes else JSON,
                          {"type": "object", "properties": {}, "java_type": "java.util.Map"}, {})
        if isinstance(e.body.schema.get("properties"), dict):
            prop = self.schemas.schema(t, anns)
            e.body.schema["properties"][field] = prop
            e.body.example = {**(e.body.example or {}), field: example_value(prop)}


def _verbs(m: MemberInfo) -> list[str]:
    return [VERBS[a.type_name] for a in m.annotations if a.type_name in VERBS]


def context_path(config: AppConfig, warnings: list[str]) -> str:
    value = config.get("micronaut.server.context-path")
    if not value:
        return ""
    resolved, unresolved = config.resolve(str(value).strip())
    for placeholder in unresolved:
        warnings.append(f"placeholder sin resolver en micronaut.server.context-path: {placeholder}")
    return "" if join_paths(resolved) == "/" else join_paths(resolved)


def find_micronaut_endpoints(classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, config: AppConfig,
                             warnings: list[str]) -> tuple[list[Endpoint], str]:
    found = MicronautScanner(classes, load, schemas, warnings).endpoints()
    return found, context_path(config, warnings) if found else ""
