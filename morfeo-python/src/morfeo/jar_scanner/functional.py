"""Rutas funcionales de Spring (``RouterFunction``), de Web MVC y de WebFlux.

Estas rutas no llevan anotaciones: se declaran con llamadas dentro de un ``@Bean``::

    route(GET("/fn/hello"), h::hello).andRoute(POST("/fn/hello"), h::create)
    route().path("/orders", b -> b.GET("/{id}", h::get).POST("", h::create)).build()
    route().nest(path("/accounts/{id}"), b -> b.GET("/movements", …)).build()
    nest(path("/api"), route(GET("/x"), h::x))

El detector recorre el bytecode igual que el de Javalin, sin simular la pila:

- ``RequestPredicates.GET("/x")`` (y POST, PUT…) deja pendiente un método y una ruta; ``RouterFunctions.route`` o
  ``andRoute`` la convierten en endpoint.
- ``Builder.GET("/x", handler)`` es un endpoint directo; ``Builder.path("/x", b -> …)`` y
  ``Builder.nest(path("/x"), b -> …)`` se siguen dentro del lambda con el prefijo. ``Builder.nest`` con otro
  predicado (``accept(JSON)``) se sigue sin prefijo.
- ``RouterFunctions.nest(path("/x"), …)`` y ``andNest`` añaden el prefijo a las rutas declaradas desde ese
  ``path``, también a las que devuelve otro método de la aplicación (``nest(path("/v1"), common())``).
- Cada llamada consume los textos de sus argumentos ``String`` (``param("k", "v")`` se lleva los dos, ``println``
  el suyo), y una llamada o un campo que da un ``String`` deja un texto desconocido: un texto anterior nunca pasa
  por ruta.
- Un predicado con ``or`` (``GET("/a").or(GET("/b"))``) da una ruta por cada lado.
- Del handler (lambda o method reference, hasta tres niveles de llamadas) se leen ``pathVariable("x")``,
  ``param("x")``/``queryParam("x")`` y ``body(X.class)``/``bodyToMono(X.class)``.

Las rutas construidas en tiempo de ejecución no se pueden leer: se omiten con un aviso.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from morfeo.jar_scanner.bytecode import (
    INVOKEDYNAMIC,
    INVOKEINTERFACE,
    INVOKESPECIAL,
    INVOKESTATIC,
    INVOKEVIRTUAL,
    LDC,
    LDC_W,
    OPCODES,
    BytecodeError,
    iter_instructions,
)
from morfeo.jar_scanner.classfile import (
    ClassFile,
    ClassFormatError,
    ClassRef,
    MemberInfo,
    MethodHandleRef,
)
from morfeo.jar_scanner.descriptors import (
    JavaType,
    SignatureError,
    parse_field_descriptor,
    parse_method_descriptor,
)
from morfeo.jar_scanner.dto import SchemaBuilder, example_value
from morfeo.jar_scanner.javalin import ClassLoader
from morfeo.jar_scanner.model import FRAMEWORK_SPRING, JSON, Body, Endpoint, Param
from morfeo.jar_scanner.paths import join_paths

PACKAGES = ("org/springframework/web/servlet/function/", "org/springframework/web/reactive/function/server/")
HTTP_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
_LAMBDA_FACTORY = "java/lang/invoke/LambdaMetafactory"
_CONCAT_FACTORY = "java/lang/invoke/StringConcatFactory"
_MAX_DEPTH = 3
_MAX_MOUNTS = 16   # métodos montados uno dentro de otro: más que eso no es código real, y corta los ciclos largos
NOTE = "ruta funcional (RouterFunction)"
_RETURNS_ROUTES = tuple(f")L{pkg}RouterFunction;" for pkg in PACKAGES)
_STRING = "Ljava/lang/String;"
_FIELDS = (OPCODES["getfield"], OPCODES["getstatic"])

_PARAM_CALLS = {"pathVariable": "path", "param": "query", "queryParam": "query", "queryParams": "query"}
_BODY_CALLS = {"body", "bodyToMono", "bodyToFlux"}


@dataclass(frozen=True)
class _Target:
    owner: str
    name: str
    descriptor: str


@dataclass
class _Route:
    endpoint: Endpoint
    path: str   # relativa al prefijo del método que la declara


@dataclass
class _State:
    texts: list[str | None] = field(default_factory=list)   # textos cargados desde la última ruta (None: concatenación)
    pending: list[tuple[str, str | None]] = field(default_factory=list)   # RequestPredicates.GET("/x")…
    paths: list[tuple[str | None, int]] = field(default_factory=list)     # RequestPredicates.path("/x"), posición
    target: _Target | None = None

    def take_texts(self, count: int) -> list[str | None]:
        """Los ``count`` últimos textos, en el orden de los argumentos de la llamada que los consume. Si faltan (un
        argumento que viene de una variable), esos argumentos son desconocidos (None)."""
        taken = [self.texts.pop() if self.texts else None for _ in range(count)]
        return taken[::-1]

    def reset(self) -> None:
        self.texts, self.pending, self.target = [], [], None


def _api(owner: str) -> str | None:
    """``RouterFunctions$Builder`` si ``owner`` es una clase de la API funcional, o None."""
    for pkg in PACKAGES:
        if owner.startswith(pkg):
            return owner[len(pkg):]
    return None


class FunctionalScanner:
    def __init__(self, classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, warnings: list[str]) -> None:
        self.classes = classes
        self.by_name = {c.this_class: c for c in classes}
        self.load = load
        self.schemas = schemas
        self.warnings = warnings

    def endpoints(self) -> list[Endpoint]:
        if not any(_api(name) for cls in self.classes for name in cls.constant_pool.class_names()):
            return []
        nested = self._nested_lambdas() | self._mounted_methods()
        out: list[Endpoint] = []
        for cls in self.classes:
            for m in cls.methods:
                if (cls.this_class, m.name, m.descriptor) not in nested:
                    self._scan(cls, m, "", out, 0)
        return out

    # -- bytecode ---------------------------------------------------------------

    def _instructions(self, cls: ClassFile, m: MemberInfo) -> list:  # type: ignore[type-arg]
        if m.code is None:
            return []
        try:
            return list(iter_instructions(m.code.code))
        except BytecodeError as exc:
            self.warnings.append(f"{cls.name}.{m.name}: bytecode ilegible ({exc})")
            return []

    def _bootstrap_owner(self, cls: ClassFile, index: int):  # type: ignore[no-untyped-def]
        try:
            dyn = cls.constant_pool.dynamic(index)
        except ClassFormatError:
            return None
        if dyn.bootstrap_index >= len(cls.bootstrap_methods):
            return None
        return cls.bootstrap_methods[dyn.bootstrap_index]

    def _lambda_target(self, cls: ClassFile, index: int) -> _Target | None:
        bsm = self._bootstrap_owner(cls, index)
        if bsm is None or bsm.method.ref.owner != _LAMBDA_FACTORY or len(bsm.arguments) < 2:
            return None
        impl = bsm.arguments[1]
        if not isinstance(impl, MethodHandleRef):
            return None
        return _Target(impl.ref.owner, impl.ref.name, impl.ref.descriptor)

    def _is_concat(self, cls: ClassFile, index: int) -> bool:
        bsm = self._bootstrap_owner(cls, index)
        return bsm is not None and bsm.method.ref.owner == _CONCAT_FACTORY

    def _nested_lambdas(self) -> set[tuple[str, str, str]]:
        """Lambdas pasados a ``Builder.path`` o ``Builder.nest``: se recorren con su prefijo, no sueltos."""
        found: set[tuple[str, str, str]] = set()
        for cls in self.classes:
            for m in cls.methods:
                last: _Target | None = None
                for ins in self._instructions(cls, m):
                    if ins.opcode == INVOKEDYNAMIC:
                        last = self._lambda_target(cls, ins.operands[0]) or last
                    elif ins.opcode in (INVOKEVIRTUAL, INVOKEINTERFACE):
                        ref = cls.constant_pool.member_ref(ins.operands[0])
                        if _api(ref.owner) == "RouterFunctions$Builder" and ref.name in ("path", "nest") and last:
                            found.add((last.owner, last.name, last.descriptor))
                            last = None
        return found

    def _mounted_methods(self) -> set[tuple[str, str, str]]:
        """Métodos de la aplicación que devuelven rutas y que otro método monta (``nest(path("/v1"), common())``):
        se recorren desde donde se montan, con su prefijo, no sueltos."""
        found: set[tuple[str, str, str]] = set()
        for cls in self.classes:
            for m in cls.methods:
                for ins in self._instructions(cls, m):
                    if ins.opcode in (INVOKESTATIC, INVOKEVIRTUAL, INVOKEINTERFACE, INVOKESPECIAL):
                        ref = cls.constant_pool.member_ref(ins.operands[0])
                        if not ref.descriptor.endswith(_RETURNS_ROUTES):
                            continue
                        resolved = self._resolve(_Target(ref.owner, ref.name, ref.descriptor))
                        if resolved is None:
                            continue
                        owner, method = resolved
                        if (owner.this_class, method.name) != (cls.this_class, m.name):   # rec(n) llama a rec
                            found.add((owner.this_class, method.name, method.descriptor))
        return found

    def _resolve(self, target: _Target) -> tuple[ClassFile, MemberInfo] | None:
        """El método de la aplicación al que va la llamada, buscándolo también en las superclases (``this.base()``
        se compila con la subclase como dueña)."""
        cls = self.by_name.get(target.owner)
        while cls is not None:
            method = cls.find_method(target.name, target.descriptor)
            if method is not None:
                return cls, method
            cls = self.by_name.get(cls.super_class) if cls.super_class else None
        return None

    # -- rutas ------------------------------------------------------------------

    def _scan(self, cls: ClassFile, m: MemberInfo, prefix: str, out: list[Endpoint], depth: int,
              mounting: tuple[tuple[str, str, str], ...] = ()) -> None:
        cp = cls.constant_pool
        here = (cls.this_class, m.name, m.descriptor)
        st = _State()
        routes: list[_Route] = []

        def emit(*found: tuple[str, str | None]) -> None:
            for method, path in found:
                if path is None:
                    self.warnings.append(
                        f"{cls.name}.{m.name}: ruta funcional {method} construida en tiempo de ejecución; no se incluye")
                else:
                    routes.append(_Route(self._endpoint(method, cls, m, st.target), path))
            st.reset()

        for ins in self._instructions(cls, m):
            op = ins.opcode
            if op in (LDC, LDC_W):
                value = cp.value(ins.operands[0])
                if isinstance(value, str):
                    st.texts.append(value)
            elif op in _FIELDS:
                if cp.member_ref(ins.operands[0]).descriptor == _STRING:
                    st.texts.append(None)   # un campo: su valor se conoce en tiempo de ejecución
            elif op == INVOKEDYNAMIC:
                target = self._lambda_target(cls, ins.operands[0])
                if target is not None:
                    st.target = target
                elif self._is_concat(cls, ins.operands[0]):
                    st.take_texts(_string_args(cp.dynamic(ins.operands[0]).descriptor))
                    st.texts.append(None)
            elif op in (INVOKESTATIC, INVOKEVIRTUAL, INVOKEINTERFACE, INVOKESPECIAL):
                ref = cp.member_ref(ins.operands[0])
                api = _api(ref.owner)
                name, desc = ref.name, ref.descriptor
                args = st.take_texts(_string_args(desc))   # cada llamada se lleva sus argumentos String
                if api is None:
                    if desc.endswith(_RETURNS_ROUTES):
                        self._mount(cls, m, _Target(ref.owner, name, desc), routes, depth, mounting + (here,))
                    elif desc.endswith(")" + _STRING):
                        st.texts.append(None)   # el resultado de una llamada: desconocido
                    continue
                if api == "RequestPredicates":
                    if name in HTTP_METHODS and args:
                        st.pending.append((name, args[0]))
                    elif name == "path" and args:
                        st.paths.append((args[0], len(routes)))
                elif api in ("RouterFunctions", "RouterFunction") and name in ("route", "andRoute") and st.pending:
                    emit(*st.pending)   # GET("/a").or(GET("/b")): una ruta por cada lado
                elif api in ("RouterFunctions", "RouterFunction") and name in ("nest", "andNest") and st.paths:
                    text, since = st.paths.pop()
                    for r in routes[since:]:
                        r.path = join_paths(text or "", r.path)
                elif api == "RouterFunctions$Builder" and name in HTTP_METHODS:
                    if args:
                        # GET("/x", h) o GET("/x", accept(…), h): el predicado ya se llevó sus textos
                        emit((name, args[0]))
                    elif st.pending:
                        emit(*[(name, path) for _, path in st.pending])   # GET(GET("/a").or(GET("/b")), h)
                    elif st.paths:
                        emit((name, st.paths.pop()[0]))
                    else:
                        emit((name, ""))
                elif api == "RouterFunctions$Builder" and name in ("path", "nest"):
                    if name == "path":
                        text = args[0] if args else None
                    else:   # nest(path("/x"), …) añade un prefijo; nest(accept(JSON), …), ninguno
                        text = st.paths.pop()[0] if st.paths else ""
                    group = st.target
                    if text is not None and group is not None and depth < _MAX_DEPTH:
                        group_cls = self.by_name.get(group.owner)
                        group_m = group_cls.find_method(group.name, group.descriptor) if group_cls else None
                        if group_cls is not None and group_m is not None:
                            nested: list[Endpoint] = []
                            self._scan(group_cls, group_m, "", nested, depth + 1)
                            routes.extend(_Route(e, join_paths(text, e.path)) for e in nested)
                    st.reset()
        for r in routes:
            r.endpoint.path = join_paths(prefix, r.path) if (prefix or r.path) else "/"
            out.append(r.endpoint)

    def _mount(self, cls: ClassFile, m: MemberInfo, target: _Target, routes: list[_Route], depth: int,
               mounting: tuple[tuple[str, str, str], ...]) -> None:
        """Las rutas que devuelve otro método de la aplicación, en su sitio: un ``nest`` posterior les añade el
        prefijo. No tiene límite de profundidad propio (una cadena de métodos se sigue entera); un método que ya se
        está montando (recursión) no se vuelve a montar."""
        resolved = self._resolve(target)
        if resolved is None:
            return
        owner, method = resolved
        key = (owner.this_class, method.name, method.descriptor)
        if key in mounting or len(mounting) > _MAX_MOUNTS:
            if key not in mounting:
                self.warnings.append(f"{cls.name}.{m.name}: rutas montadas a más de {_MAX_MOUNTS} niveles; no se siguen")
            return
        mounted: list[Endpoint] = []
        self._scan(owner, method, "", mounted, depth, mounting)
        routes.extend(_Route(e, e.path) for e in mounted)

    # -- handlers ---------------------------------------------------------------

    def _endpoint(self, method: str, cls: ClassFile, m: MemberInfo, target: _Target | None) -> Endpoint:
        if target is None:
            e = Endpoint(method, "", FRAMEWORK_SPRING, cls.name, m.name, m.descriptor)
            e.add_note(NOTE)
            e.add_note("handler no identificado: sin parámetros ni cuerpo")
            return e
        e = Endpoint(method, "", FRAMEWORK_SPRING, target.owner.replace("/", "."), target.name, target.descriptor)
        e.add_note(NOTE)
        self._analyze(target, e, 0, set())
        return e

    def _analyze(self, target: _Target, e: Endpoint, depth: int, seen: set[_Target]) -> None:
        if depth > _MAX_DEPTH or target in seen:
            return
        seen.add(target)
        cls = self.by_name.get(target.owner) or self.load(target.owner)
        method = cls.find_method(target.name, target.descriptor) if cls else None
        if cls is None or method is None:
            return
        cp = cls.constant_pool
        last_text: str | None = None
        last_class: str | None = None
        for ins in self._instructions(cls, method):
            op = ins.opcode
            if op in (LDC, LDC_W):
                value = cp.value(ins.operands[0])
                if isinstance(value, str):
                    last_text = value
                elif isinstance(value, ClassRef):
                    last_class = value.descriptor
            elif op in (INVOKEVIRTUAL, INVOKEINTERFACE, INVOKESTATIC, INVOKESPECIAL):
                ref = cp.member_ref(ins.operands[0])
                if _api(ref.owner) == "ServerRequest":
                    self._request_call(e, ref.name, ref.descriptor, last_text, last_class)
                elif ref.owner in self.by_name and "ServerRequest;" in ref.descriptor:
                    self._analyze(_Target(ref.owner, ref.name, ref.descriptor), e, depth + 1, seen)
            elif op == INVOKEDYNAMIC:
                inner = self._lambda_target(cls, ins.operands[0])
                if inner is not None and inner.owner in self.by_name and "ServerRequest;" in inner.descriptor:
                    self._analyze(inner, e, depth + 1, seen)

    def _request_call(self, e: Endpoint, name: str, descriptor: str, text: str | None, class_desc: str | None) -> None:
        if name in _BODY_CALLS and descriptor.startswith("(Ljava/lang/Class;") and class_desc:
            t = _type(class_desc)
            schema = self.schemas.schema(t)
            e.body = Body(t.display(), JSON, schema, example_value(schema))
            return
        location = _PARAM_CALLS.get(name)
        if location is None or text is None or not descriptor.startswith("(Ljava/lang/String;"):
            return
        t = JavaType.of_class("java.lang.String")
        e.add_param(Param(text, location, t.display(), self.schemas.schema(t), location == "path"))


def _string_args(descriptor: str) -> int:
    """Cuántos argumentos ``String`` recibe una llamada."""
    try:
        params, _ = parse_method_descriptor(descriptor)
    except SignatureError:
        return 0
    return sum(1 for p in params if p.kind == "class" and p.name == "java.lang.String")


def _type(class_desc: str) -> JavaType:
    try:
        return parse_field_descriptor(class_desc)
    except SignatureError:
        return JavaType.of_class("java.lang.Object")


def find_functional_endpoints(
    classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, warnings: list[str]
) -> list[Endpoint]:
    return FunctionalScanner(classes, load, schemas, warnings).endpoints()
