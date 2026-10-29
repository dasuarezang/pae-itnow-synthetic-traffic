"""Endpoints de Jakarta REST (JAX-RS): Quarkus, Jersey, Dropwizard, RESTEasy, Helidon MP, Open Liberty, WildFly.

Reglas (las de la especificación, comprobadas con Jersey y con Quarkus REST):

- Recursos raíz: clases concretas con ``@Path``, en la propia clase o en una interfaz o superclase que implementan.
  Las interfaces con ``@Path`` que nadie implementa en el jar no son endpoints: suelen ser clientes REST (las de
  ``@RegisterRestClient`` de MicroProfile nunca lo son). Salen en un aviso.
- Métodos: ``@GET``, ``@POST``, ``@PUT``, ``@DELETE``, ``@PATCH``, ``@HEAD``, ``@OPTIONS`` o una anotación propia
  con ``@HttpMethod``. Las anotaciones de un método se toman de una sola declaración: la de la clase o, si no tiene
  ninguna, la de la interfaz o superclase.
- Ruta: ``@ApplicationPath`` (o ``quarkus.rest.path``), más el ``@Path`` de la clase y el del método. Con Quarkus,
  delante va ``quarkus.http.root-path``.
- Un método con ``@Path`` y sin método HTTP es un localizador de subrecursos: su tipo de retorno atiende el resto de
  la ruta, y se recorre con ese prefijo.
- Parámetros: ``@PathParam``, ``@QueryParam``, ``@HeaderParam``, ``@CookieParam``, ``@FormParam``, ``@BeanParam``
  (sus campos anotados), ``@DefaultValue``, y los de Quarkus REST (``@RestPath``, ``@RestQuery``, ``@RestHeader``,
  ``@RestCookie``, ``@RestForm``). En Quarkus un parámetro sin anotar que se llama como una variable de la ruta es
  esa variable. El resto sin anotar es el cuerpo. ``@Context`` y los tipos de infraestructura se ignoran.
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
)
from morfeo.jar_scanner.model import (
    FORM_URLENCODED,
    JSON,
    MULTIPART,
    Body,
    Endpoint,
    Param,
)
from morfeo.jar_scanner.paths import join_paths, path_variables
from morfeo.jar_scanner.spring import ancestors

FRAMEWORK = "jaxrs"
HTTP_METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")
_PKGS = ("jakarta.ws.rs.", "javax.ws.rs.")
_REST = "org.jboss.resteasy.reactive."
_MAX_DEPTH = 4
_VARIABLE = re.compile(r"\{\s*([A-Za-z_][\w.-]*)\s*(:\s*)?")


def template(text: str) -> str:
    """``{ id : \\d+ }`` (espacios permitidos en Jakarta REST) a ``{id:\\d+}``."""
    out = _VARIABLE.sub(lambda m: "{" + m.group(1) + (":" if m.group(2) else ""), text)
    return re.sub(r"\s+\}", "}", out)


def _names(simple: str) -> set[str]:
    return {p + simple for p in _PKGS}


PATH = _names("Path")
APPLICATION_PATH = _names("ApplicationPath")
HTTP_METHOD = _names("HttpMethod")
CONSUMES, PRODUCES = _names("Consumes"), _names("Produces")
DEFAULT_VALUE = _names("DefaultValue")
CONTEXT = _names("core.Context") | {"jakarta.ws.rs.container.Suspended", "javax.ws.rs.container.Suspended"}
BEAN_PARAM = _names("BeanParam") | {_REST + "RestBeanParam"}
REGISTER_CLIENT = "org.eclipse.microprofile.rest.client.inject.RegisterRestClient"
PARAMS = {}
for _simple, _where in (("PathParam", "path"), ("QueryParam", "query"), ("HeaderParam", "header"),
                        ("CookieParam", "cookie"), ("FormParam", "form")):
    for _n in _names(_simple):
        PARAMS[_n] = _where
for _simple, _where in (("RestPath", "path"), ("RestQuery", "query"), ("RestHeader", "header"),
                        ("RestCookie", "cookie"), ("RestForm", "form"), ("PartType", None)):
    PARAMS[_REST + _simple] = _where
_MATRIX = _names("MatrixParam") | {_REST + "RestMatrix"}
PARAMS["org.glassfish.jersey.media.multipart.FormDataParam"] = "form"   # subida de ficheros con Jersey
# Anotaciones de parámetro que inyectan algo que no viene del cuerpo. Las demás (documentación OpenAPI o Swagger,
# @Nonnull, validación…) no cambian que el parámetro sin anotar de @PathParam y compañía sea el cuerpo.
NOT_BODY = {"io.dropwizard.auth.Auth", "io.quarkus.security.identity.SecurityIdentity",
            "org.jboss.resteasy.annotations.Suspend", "jakarta.inject.Named", "javax.inject.Named"}

# Tipos que el framework inyecta desde la infraestructura, no desde la petición
IGNORED_TYPES = {f"{p}{t}" for p in _PKGS for t in (
    "core.UriInfo", "core.HttpHeaders", "core.Request", "core.SecurityContext", "core.Application",
    "container.AsyncResponse", "container.ContainerRequestContext", "container.ResourceInfo", "ext.Providers",
    "sse.Sse", "sse.SseEventSink")} | {
    "io.vertx.core.http.HttpServerRequest", "io.vertx.core.http.HttpServerResponse", "io.vertx.ext.web.RoutingContext",
    "org.jboss.resteasy.reactive.server.ServerRequestContext", "org.jboss.resteasy.reactive.server.SimpleResourceInfo",
    "java.security.Principal", "jakarta.servlet.http.HttpServletRequest", "jakarta.servlet.http.HttpServletResponse",
    "javax.servlet.http.HttpServletRequest", "javax.servlet.http.HttpServletResponse"}
_BODYLESS = {"GET", "HEAD", "DELETE", "OPTIONS"}


class JaxRsScanner:
    def __init__(self, classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, warnings: list[str]) -> None:
        self.classes = [c for c in classes if not is_generated(c)]
        self.load = load
        self.schemas = schemas
        self.warnings = warnings
        self._verbs: dict[str, str | None] = {}

    # -- entrada pública -----------------------------------------------------------

    def application_path(self) -> str | None:
        """``@ApplicationPath`` de la subclase de ``Application`` de la aplicación, si hay una."""
        for cls in self.classes:
            ann = find(cls.annotations, *APPLICATION_PATH)
            if ann is not None:
                return str(annotation_value(ann, "value") or "")
        return None

    def endpoints(self) -> list[Endpoint]:
        out: list[Endpoint] = []
        implemented: set[str] = set()
        for cls in self.classes:
            if cls.access_flags & (ACC_INTERFACE | ACC_ABSTRACT):
                continue
            supers = ancestors(cls, self.load)
            root = next((find(c.annotations, *PATH) for c in [cls] + [a for a, _ in supers]
                         if find(c.annotations, *PATH) is not None), None)
            if root is None:
                continue
            implemented.update(a.this_class for a, _ in supers)
            out.extend(self._resource(cls, supers, template(str(annotation_value(root, "value") or "")), 0, set()))
        for cls in self.classes:
            if (cls.access_flags & ACC_INTERFACE and cls.this_class not in implemented
                    and find(cls.annotations, *PATH) is not None):
                kind = "cliente REST (@RegisterRestClient)" if find(cls.annotations, REGISTER_CLIENT) else \
                    "sin implementación en el jar, probablemente un cliente REST"
                self.warnings.append(f"{cls.name}: interfaz con @Path {kind}; sus métodos no son endpoints")
        return out

    # -- recursos ---------------------------------------------------------------------

    def _verb(self, ann: Annotation, depth: int = 0) -> str | None:
        """``GET`` para ``@GET``, o el valor de ``@HttpMethod`` en una anotación propia."""
        name = ann.type_name
        for p in _PKGS:
            if name.startswith(p) and name[len(p):] in HTTP_METHODS:
                return name[len(p):]
        if depth or name.startswith(("java.", "kotlin.")):
            return None
        if name not in self._verbs:
            cls = self.load(name.replace(".", "/"))
            meta = find(cls.annotations, *HTTP_METHOD) if cls is not None else None
            self._verbs[name] = str(annotation_value(meta, "value")) if meta is not None else None
        return self._verbs[name]

    def _is_resource_method(self, m: MemberInfo) -> bool:
        return any(self._verb(a) for a in m.annotations) or find(m.annotations, *PATH) is not None

    def _resource(self, cls: ClassFile, supers: list[tuple[ClassFile, dict[str, JavaType]]], prefix: str, depth: int,
                  seen: set[str]) -> list[Endpoint]:
        seen = seen | {cls.this_class}
        class_anns = [cls.annotations] + [a.annotations for a, _ in supers]
        class_consumes = next((as_strings(annotation_value(x, "value")) for anns in class_anns
                               if (x := find(anns, *CONSUMES)) is not None), [])
        class_produces = next((as_strings(annotation_value(x, "value")) for anns in class_anns
                               if (x := find(anns, *PRODUCES)) is not None), [])
        out: list[Endpoint] = []
        for h, impl in handlers(cls, supers, self._is_resource_method):
            sub = find(h.method.annotations, *PATH)
            path = join_paths(prefix, template(str(annotation_value(sub, "value") or ""))) if sub is not None else prefix or "/"
            verbs = [v for a in h.method.annotations if (v := self._verb(a))]
            if not verbs:
                out.extend(self._locator(h, path, depth, seen))
                continue
            consumes = as_strings(annotation_value(find(h.method.annotations, *CONSUMES), "value")) \
                if find(h.method.annotations, *CONSUMES) is not None else class_consumes
            produces = as_strings(annotation_value(find(h.method.annotations, *PRODUCES), "value")) \
                if find(h.method.annotations, *PRODUCES) is not None else class_produces
            for verb in verbs:
                e = Endpoint(verb, path, FRAMEWORK, cls.name, h.method.name, h.method.descriptor,
                             consumes=list(consumes), produces=list(produces))
                self._parameters(e, h, impl)
                out.append(e)
        return out

    def _locator(self, h: Handler, path: str, depth: int, seen: set[str]) -> list[Endpoint]:
        ret = h.return_type()
        target = self.load(ret.name.replace(".", "/")) if ret is not None and ret.kind == "class" else None
        if target is None or depth >= _MAX_DEPTH or target.this_class in seen:
            self.warnings.append(f"{h.cls.name}.{h.method.name}: localizador de subrecursos en {path} sin clase "
                                 "conocida; no se incluyen sus rutas")
            return []
        found = self._resource(target, ancestors(target, self.load), path, depth + 1, seen)
        for e in found:
            e.add_note(f"subrecurso a través de {h.cls.name}.{h.method.name}")
        return found

    # -- parámetros -------------------------------------------------------------------

    def _parameters(self, e: Endpoint, h: Handler, impl: MemberInfo | None) -> None:
        types = h.parameter_types()
        variables = set(path_variables(e.path))
        for i, t in enumerate(types):
            anns = h.parameter_annotations(i)
            names = annotation_names(anns)
            if names & CONTEXT or (t.kind == "class" and t.name in IGNORED_TYPES):
                continue
            if names & _MATRIX:
                e.add_note(f"parámetro {i} de matriz (;nombre=valor): no se incluye")
                continue
            if names & BEAN_PARAM:
                self._bean_param(e, t)
                continue
            fallback = h.parameter_name(i, types, impl)
            where_ann = next((a for a in anns if PARAMS.get(a.type_name)), None)
            if where_ann is not None:
                name = annotation_value(where_ann, "value")
                name = name if isinstance(name, str) and name else fallback or f"arg{i}"
                self._add(e, name, PARAMS[where_ann.type_name], t, anns)
            elif fallback and fallback in variables:   # Quarkus REST: nombre igual que la variable de la ruta
                self._add(e, fallback, "path", t, anns)
            elif names & NOT_BODY:
                continue   # @Auth y compañía: lo inyecta el framework, no viene del cuerpo
            else:
                self._body(e, t, anns)

    def _add(self, e: Endpoint, name: str, where: str, t: JavaType, anns: tuple[Annotation, ...]) -> None:
        optional = t.kind == "class" and t.name == "java.util.Optional"
        inner = (t.arg(0) or OBJECT) if optional else t
        default = annotation_value(find(anns, *DEFAULT_VALUE), "value") if find(anns, *DEFAULT_VALUE) is not None else None
        required = where == "path"
        e.add_param(Param(name, where, inner.display(), self.schemas.schema(inner, anns), required,
                          str(default) if default is not None else None))
        if where == "form" and not e.consumes:
            e.consumes = [MULTIPART if self._binary(inner) else FORM_URLENCODED]

    @staticmethod
    def _binary(t: JavaType) -> bool:
        return t.kind == "class" and any(x in t.name for x in ("File", "InputStream", "FileUpload", "byte"))

    def _bean_param(self, e: Endpoint, t: JavaType) -> None:
        cls = self.load(t.name.replace(".", "/")) if t.kind == "class" else None
        if cls is None:
            e.add_note(f"@BeanParam {t.display()} sin clase: sus parámetros no se conocen")
            return
        for c in [cls] + [a for a, _ in ancestors(cls, self.load)]:
            for f in c.fields:
                where_ann = next((a for a in f.annotations if PARAMS.get(a.type_name)), None)
                if where_ann is None:
                    continue
                name = annotation_value(where_ann, "value")
                ft = _field_type(f.descriptor)
                self._add(e, name if isinstance(name, str) and name else f.name, PARAMS[where_ann.type_name], ft,
                          f.annotations)

    def _body(self, e: Endpoint, t: JavaType, anns: tuple[Annotation, ...]) -> None:
        if e.body is not None:
            return
        if e.method in _BODYLESS:
            e.add_note("parámetro sin anotar en un método sin cuerpo: se ignora")
            return
        schema = self.schemas.schema(t, anns)
        e.body = Body(t.display(), e.consumes[0] if e.consumes else JSON, schema, example_value(schema))


def _field_type(descriptor: str) -> JavaType:
    from morfeo.jar_scanner.descriptors import SignatureError, parse_field_descriptor
    try:
        return parse_field_descriptor(descriptor)
    except SignatureError:
        return JavaType.of_class("java.lang.String")


def application_prefix(scanner: JaxRsScanner, config: AppConfig, warnings: list[str]) -> str:
    """Prefijo de todos los recursos: ``quarkus.http.root-path`` más ``@ApplicationPath`` o ``quarkus.rest.path``.

    Spring Boot con Jersey (spring-boot-starter-jersey): ``server.servlet.context-path`` más
    ``spring.jersey.application-path``, que manda sobre ``@ApplicationPath`` si está."""
    parts = []
    for key in ("quarkus.http.root-path", "server.servlet.context-path"):
        if config.get(key):
            parts.append(_resolved(config, key, warnings))
    app_path = scanner.application_path()
    if config.get("spring.jersey.application-path"):
        parts.append(_resolved(config, "spring.jersey.application-path", warnings))
    elif app_path:
        parts.append(app_path)
    else:
        for key in ("quarkus.rest.path", "quarkus.resteasy-reactive.path", "quarkus.resteasy.path"):
            if config.get(key):
                parts.append(_resolved(config, key, warnings))
                break
    joined = join_paths(*parts) if parts else ""
    return "" if joined == "/" else joined


def _resolved(config: AppConfig, key: str, warnings: list[str]) -> str:
    value, unresolved = config.resolve(str(config.get(key)).strip())
    for placeholder in unresolved:
        warnings.append(f"placeholder sin resolver en {key}: {placeholder}")
    return value


def find_jaxrs_endpoints(classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, config: AppConfig,
                         warnings: list[str]) -> tuple[list[Endpoint], str]:
    scanner = JaxRsScanner(classes, load, schemas, warnings)
    found = scanner.endpoints()
    return found, application_prefix(scanner, config, warnings) if found else ""
