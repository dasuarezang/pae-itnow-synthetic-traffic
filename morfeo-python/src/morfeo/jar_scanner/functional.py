"""Rutas funcionales de Spring (``RouterFunction``), de Web MVC y de WebFlux.

Estas rutas no llevan anotaciones: se declaran con llamadas dentro de un ``@Bean``::

    route(GET("/fn/hello"), h::hello).andRoute(POST("/fn/hello"), h::create)
    route().path("/orders", b -> b.GET("/{id}", h::get).POST("", h::create)).build()
    route().nest(path("/accounts/{id}"), b -> b.GET("/movements", …)).build()
    nest(path("/api"), route(GET("/x"), h::x))

El detector recorre el bytecode igual que el de Javalin, sin simular la pila de la JVM, pero sí una pila de
predicados:

- Cada ``RequestPredicate`` que se construye se apila con sus alternativas (método y ruta): ``GET("/x")`` da
  ``GET /x``; ``path("/x")``, solo una ruta; ``method(HttpMethod.GET)``, solo un método; ``accept(JSON)`` o ``all()``,
  ninguno de los dos. ``and`` combina los dos de arriba (``method(GET).and(path("/x"))`` es ``GET /x``) y ``or`` da
  una alternativa por cada lado (``GET("/a").or(GET("/b"))``).
- ``RouterFunctions.route``, ``andRoute`` y ``Builder.route`` sacan un predicado y lo convierten en endpoint; uno
  sin método concreto (``route(path("/x"), h)``, ``all()``) se omite con un aviso.
- ``RouterFunctions.nest`` y ``andNest`` sacan un predicado y añaden su ruta a las rutas declaradas desde que se
  construyó, también a las que devuelve otro método de la aplicación (``nest(path("/v1"), common())``). Un
  predicado sin ruta (``nest(accept(JSON), …)``) no añade prefijo y deja el de fuera para su ``nest``.
- ``Builder.GET("/x", handler)`` es un endpoint directo; ``Builder.path("/x", b -> …)`` y
  ``Builder.nest(path("/x"), b -> …)`` se siguen dentro del lambda con el prefijo. ``Builder.nest`` con otro
  predicado (``accept(JSON)``) se sigue sin prefijo.
- Cada llamada consume los textos de sus argumentos ``String`` (``param("k", "v")`` se lleva los dos, ``println``
  el suyo; un método de ``String`` también su receptor), y una llamada, un campo o un cast que da un ``String``
  deja un texto desconocido: un texto anterior nunca pasa por ruta.
- Se siguen las variables locales con un texto (``String p = "/a"; GET(p)``) y los textos con que se llama a un
  método que devuelve rutas (``crud("/users")``).
- Un ``@Bean`` montado por otro también se recorre suelto (Spring registra los dos); un prefijo desconocido
  (``path(variable)``) no se inventa: sus rutas se omiten con un aviso.
- Contra jars corruptos u hostiles: una jerarquía cíclica se corta, cada método montado se calcula una vez (salvo
  que un tope recortara su resultado: entonces se vuelve a calcular donde se monte), como mucho se incluyen
  ``_MAX_ROUTES`` rutas por método y ``_MAX_TOTAL`` en todo el jar, se recorren como mucho ``_MAX_STEPS``
  instrucciones, y un método ilegible solo pierde sus propias rutas.
- Un predicado guardado en una variable (``RequestPredicate api = path("/api")``) se vuelve a apilar donde se usa.
- Del handler (lambda o method reference, hasta tres niveles de llamadas) se leen ``pathVariable("x")``,
  ``param("x")``/``queryParam("x")`` y ``body(X.class)``/``bodyToMono(X.class)``.

Las rutas construidas en tiempo de ejecución no se pueden leer: se omiten con un aviso.
"""

from __future__ import annotations

import copy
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
    ACC_STATIC,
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
_RETURNS_PREDICATE = tuple(f")L{pkg}RequestPredicate;" for pkg in PACKAGES)
_CHECKCAST = OPCODES["checkcast"]
_STRING = "Ljava/lang/String;"
_FIELDS = (OPCODES["getfield"], OPCODES["getstatic"])
# astore/aload con el hueco en el operando (None) o en el propio código de operación (astore_0…)
_ASTORE = {OPCODES["astore"]: None} | {OPCODES[f"astore_{i}"]: i for i in range(4)}
_ALOAD = {OPCODES["aload"]: None} | {OPCODES[f"aload_{i}"]: i for i in range(4)}
_TEXT_TYPES = {"java.lang.String", "java.lang.Object", "java.lang.CharSequence"}
_BEAN = "org.springframework.context.annotation.Bean"
_MAX_ROUTES = 10_000   # rutas funcionales de un método: uno que monta lo mismo una y otra vez no lo agota todo
_MAX_TOTAL = 50_000    # y de todo el jar: cientos de métodos así tampoco
_MAX_STEPS = 3_000_000   # instrucciones recorridas (raíces, montajes y grupos) en todo el jar: unos segundos
_AALOAD = OPCODES["aaload"]
_PREDICATES = {pkg.replace("/", ".") + "RequestPredicate" for pkg in PACKAGES}
_HTTP_METHOD = "org/springframework/http/HttpMethod"
_STRING_CLASS = "java/lang/String"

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
class _Pred:
    """Un ``RequestPredicate``: sus alternativas (método o None si no fija uno; ruta, "" si no fija una o None si es
    desconocida) y cuántas rutas había declaradas cuando se empezó a construir."""
    alts: list[tuple[str | None, str | None]]
    since: int

    def prefixes(self) -> list[str | None]:
        return list(dict.fromkeys(path for _, path in self.alts))


@dataclass
class _State:
    texts: list[str | None] = field(default_factory=list)   # textos cargados desde la última ruta (None: desconocido)
    locals: dict[int, str | None] = field(default_factory=dict)   # variables locales con un texto: String p = "/a"
    fresh: bool = False   # la instrucción anterior dejó un texto encima de la pila
    preds: list[_Pred] = field(default_factory=list)   # predicados construidos y aún sin usar
    pred_fresh: bool = False   # la instrucción anterior construyó un predicado
    pred_locals: dict[int, list[tuple[str | None, str | None]]] = field(default_factory=dict)   # var p = path("/x")
    arrays: set[int] = field(default_factory=set)   # variables locales String[] (los parámetros)
    string_array: bool = False   # hay un String[] cargado: el próximo aaload da un texto desconocido
    http_method: str | None = None   # el último HttpMethod.GET cargado, para method(…)
    target: _Target | None = None

    def take_texts(self, count: int) -> list[str | None]:
        """Los ``count`` últimos textos, en el orden de los argumentos de la llamada que los consume. Si faltan (un
        argumento que viene de una variable), esos argumentos son desconocidos (None)."""
        taken = [self.texts.pop() if self.texts else None for _ in range(count)]
        return taken[::-1]

    def take_preds(self, count: int, routes: int) -> list[_Pred]:
        """Los ``count`` últimos predicados, en orden. Uno que falta (viene de una variable o de otro método) no fija
        ni método ni ruta."""
        taken = [self.preds.pop() if self.preds else _Pred([(None, "")], routes) for _ in range(count)]
        return taken[::-1]

    def reset(self) -> None:
        self.texts, self.target, self.http_method = [], None, None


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
        # lo que da cada método montado con cada argumento, y los métodos de la cadena de montaje que se cortaron
        # por ciclo al calcularlo: el resultado vale donde esos métodos también se estén montando
        self._mounted_routes: dict[tuple[tuple[str, str, str], tuple[str | None, ...]],
                                   tuple[list[Endpoint], frozenset[tuple[str, str, str]]]] = {}
        self._cycles: set[tuple[str, str, str]] = set()
        self._steps = 0       # instrucciones recorridas en todo el jar
        self._tired = False
        self._decoded: dict[tuple[str, str, str], list] = {}  # type: ignore[type-arg]
        self._routes = 0      # rutas del método que se está recorriendo
        self._total = 0       # rutas de los métodos ya recorridos
        self._full = False
        self._total_full = False
        self._cuts = 0       # veces que algo se ha dejado de seguir: un montaje recortado no se guarda

    def endpoints(self) -> list[Endpoint]:
        if not any(_api(name) for cls in self.classes for name in cls.constant_pool.class_names()):
            return []
        skip = self._nested_lambdas() | self._mounted_methods()
        out: list[Endpoint] = []
        for cls in self.classes:
            for m in cls.methods:
                if (cls.this_class, m.name, m.descriptor) in skip:
                    continue
                if self._total >= _MAX_TOTAL:
                    self._warn_total()
                    return out
                found: list[Endpoint] = []
                self._cycles = set()
                self._routes, self._full = 0, False   # el tope de rutas es de cada método: uno hostil no deja sin
                try:                                  # rutas a los demás
                    self._scan(cls, m, "", found, 0)
                except ClassFormatError as exc:   # un operando corrupto: se pierde ese método, no todo el escaneo
                    self.warnings.append(f"{cls.name}.{m.name}: bytecode ilegible ({exc}); sus rutas no se incluyen")
                    continue
                out.extend(found)
                self._total += len(found)
        return out

    # -- bytecode ---------------------------------------------------------------

    def _instructions(self, cls: ClassFile, m: MemberInfo) -> list:  # type: ignore[type-arg]
        """Las instrucciones del método, decodificadas una sola vez aunque se recorra muchas veces."""
        key = (cls.this_class, m.name, m.descriptor)
        found = self._decoded.get(key)
        if found is None:
            found = []
            if m.code is not None:
                try:
                    found = list(iter_instructions(m.code.code))
                except BytecodeError as exc:
                    self.warnings.append(f"{cls.name}.{m.name}: bytecode ilegible ({exc})")
            self._decoded[key] = found
        return found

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
                try:
                    for ins in self._instructions(cls, m):
                        if ins.opcode == INVOKEDYNAMIC:
                            last = self._lambda_target(cls, ins.operands[0]) or last
                        elif ins.opcode in (INVOKEVIRTUAL, INVOKEINTERFACE):
                            ref = cls.constant_pool.member_ref(ins.operands[0])
                            if _api(ref.owner) == "RouterFunctions$Builder" and ref.name in ("path", "nest") and last:
                                found.add((last.owner, last.name, last.descriptor))
                                last = None
                except ClassFormatError:
                    continue   # _scan avisa al recorrer ese método
        return found

    def _mounted_methods(self) -> set[tuple[str, str, str]]:
        """Métodos de la aplicación que devuelven rutas y que otro método monta (``nest(path("/v1"), common())``):
        se recorren desde donde se montan, con su prefijo, no sueltos.

        Un ``@Bean`` siempre se recorre también suelto, porque Spring lo registra aunque otro lo monte. Si un grupo
        de métodos solo se monta entre sí (``a`` monta ``b`` y ``b`` monta ``a``), uno de ellos se recorre suelto
        para que sus rutas no se pierdan."""
        calls: dict[tuple[str, str, str], set[tuple[str, str, str]]] = {}
        beans: set[tuple[str, str, str]] = set()
        for cls in self.classes:
            for m in cls.methods:
                here = (cls.this_class, m.name, m.descriptor)
                if _BEAN in {a.type_name for a in m.annotations}:
                    beans.add(here)
                callees = calls.setdefault(here, set())
                try:
                    for ins in self._instructions(cls, m):
                        if ins.opcode in (INVOKESTATIC, INVOKEVIRTUAL, INVOKEINTERFACE, INVOKESPECIAL):
                            ref = cls.constant_pool.member_ref(ins.operands[0])
                            if not ref.descriptor.endswith(_RETURNS_ROUTES):
                                continue
                            resolved = self._resolve(_Target(ref.owner, ref.name, ref.descriptor))
                            if resolved is not None:
                                owner, method = resolved
                                callee = (owner.this_class, method.name, method.descriptor)
                                if callee != here:   # rec(n) se llama a sí mismo: sigue siendo raíz
                                    callees.add(callee)
                except ClassFormatError:
                    continue
        mounted = set().union(*calls.values()) - beans
        reached: set[tuple[str, str, str]] = set()

        def visit(start: tuple[str, str, str]) -> None:
            todo = [start]
            while todo:
                key = todo.pop()
                if key not in reached:
                    reached.add(key)
                    todo.extend(calls.get(key, ()))

        for key in sorted(calls):
            if key not in mounted:
                visit(key)
        for key in sorted(mounted):   # ciclos que ninguna raíz alcanza: uno de cada uno pasa a ser raíz
            if key not in reached:
                mounted.discard(key)
                visit(key)
        return mounted

    def _resolve(self, target: _Target) -> tuple[ClassFile, MemberInfo] | None:
        """El método de la aplicación al que va la llamada, buscándolo también en las superclases (``this.base()``
        se compila con la subclase como dueña). Una jerarquía cíclica (un jar corrupto) se corta."""
        cls = self.by_name.get(target.owner)
        seen: set[str] = set()
        while cls is not None and cls.this_class not in seen:
            seen.add(cls.this_class)
            method = cls.find_method(target.name, target.descriptor)
            if method is not None:
                return cls, method
            cls = self.by_name.get(cls.super_class) if cls.super_class else None
        return None

    # -- rutas ------------------------------------------------------------------

    def _scan(self, cls: ClassFile, m: MemberInfo, prefix: str, out: list[Endpoint], depth: int,
              mounting: tuple[tuple[str, str, str], ...] = (), given: tuple[str | None, ...] = ()) -> None:
        """Las rutas que declara un método. ``given``: los textos de los argumentos ``String`` con que se llamó (un
        helper ``crud("/users")`` montado desde otro método)."""
        cp = cls.constant_pool
        here = (cls.this_class, m.name, m.descriptor)
        st = _State(locals=_string_parameters(m, given), arrays=_string_array_parameters(m))
        routes: list[_Route] = []
        instructions = self._instructions(cls, m)
        if not self._work(len(instructions)):
            return

        def where() -> str:
            return f"{cls.name}.{m.name}"

        def emit(*found: tuple[str, str | None]) -> None:
            for method, path in found:
                if path is None:
                    self.warnings.append(f"{where()}: ruta funcional {method} construida en tiempo de ejecución; "
                                         "no se incluye")
                elif self._room():
                    routes.append(_Route(self._endpoint(method, cls, m, st.target), path))
            st.reset()

        for ins in instructions:
            op = ins.opcode
            fresh = False   # ¿esta instrucción ha dejado un texto encima de la pila?
            pred_fresh = False   # ¿y un predicado?
            if op in (LDC, LDC_W):
                value = cp.value(ins.operands[0])
                if isinstance(value, str):
                    st.texts.append(value)
                    fresh = True
            elif op in _FIELDS:
                ref = cp.member_ref(ins.operands[0])
                if ref.descriptor == _STRING:
                    st.texts.append(None)   # un campo: su valor se conoce en tiempo de ejecución
                    fresh = True
                elif ref.owner == _HTTP_METHOD:
                    st.http_method = ref.name   # method(HttpMethod.GET)
                elif ref.descriptor == "[" + _STRING:
                    st.string_array = True
            elif op == _AALOAD:
                if st.string_array:
                    st.texts.append(None)   # args[0]: un texto desconocido
                    fresh = True
                st.string_array = False
            elif op == _CHECKCAST:
                if cp.class_name(ins.operands[0]) == _STRING_CLASS:
                    st.texts.append(None)   # (String) map.get("k"): un texto desconocido
                    fresh = True
            elif op in _ASTORE:
                slot = _ASTORE[op] if _ASTORE[op] is not None else ins.operands[0]
                st.locals.pop(slot, None)
                st.pred_locals.pop(slot, None)
                st.arrays.discard(slot)
                st.string_array = False
                if st.fresh and st.texts:
                    st.locals[slot] = st.texts.pop()   # String p = "/a"
                elif st.pred_fresh and st.preds:
                    st.pred_locals[slot] = st.preds.pop().alts   # RequestPredicate p = path("/a")
            elif op in _ALOAD:
                slot = _ALOAD[op] if _ALOAD[op] is not None else ins.operands[0]
                if slot in st.locals:
                    st.texts.append(st.locals[slot])
                    fresh = True
                elif slot in st.pred_locals:   # el predicado empieza donde se usa, no donde se construyó
                    st.preds.append(_Pred(list(st.pred_locals[slot]), len(routes)))
                    pred_fresh = True
                elif slot in st.arrays:
                    st.string_array = True
            elif op == INVOKEDYNAMIC:
                target = self._lambda_target(cls, ins.operands[0])
                if target is not None:
                    st.target = target
                elif self._is_concat(cls, ins.operands[0]):
                    st.take_texts(_string_args(cp.dynamic(ins.operands[0]).descriptor))
                    st.texts.append(None)
                    fresh = True
            elif op in (INVOKESTATIC, INVOKEVIRTUAL, INVOKEINTERFACE, INVOKESPECIAL):
                ref = cp.member_ref(ins.operands[0])
                api = _api(ref.owner)
                name, desc = ref.name, ref.descriptor
                st.string_array = False
                if api is None:
                    # una llamada se lleva sus argumentos String; un último argumento Object (List.of("x"),
                    # map.get("k")) solo si la instrucción anterior acaba de cargar ese texto: requireNonNull(h) de
                    # un h::hello no se lleva la ruta que espera debajo
                    kinds = _text_parameters(desc)
                    last_object = bool(kinds) and not kinds[-1] and st.fresh and _last_is_text(desc)
                    strings = tuple(st.take_texts(kinds.count(True)))
                    if last_object:
                        st.take_texts(1)
                    if ref.owner == _STRING_CLASS and op != INVOKESTATIC and name != "<init>":
                        st.take_texts(1)   # "abc".equals(x): el receptor también es un texto
                    if desc.endswith(_RETURNS_ROUTES):
                        self._mount(cls, m, _Target(ref.owner, name, desc), routes, depth, mounting + (here,), strings)
                    elif desc.endswith(")" + _STRING):
                        st.texts.append(None)   # el resultado de una llamada: desconocido
                        fresh = True
                    st.fresh, st.pred_fresh = fresh, False
                    continue
                args = st.take_texts(_string_args(desc))
                # el receptor de and/or también es un predicado
                preds = st.take_preds(_predicate_args(desc) + (api == "RequestPredicate" and op != INVOKESTATIC),
                                      len(routes))
                if desc.endswith(_RETURNS_PREDICATE):
                    st.preds.append(self._predicate(api, name, args, preds, st, len(routes)))
                    pred_fresh = True
                elif api in ("RouterFunctions", "RouterFunction", "RouterFunctions$Builder") and \
                        name in ("route", "andRoute") and preds:
                    for method, path in preds[0].alts:   # GET("/a").or(GET("/b")): una ruta por cada lado
                        if method is None:
                            self.warnings.append(f"{where()}: ruta funcional {path or '/'} sin un método HTTP "
                                                 "concreto (path(…), all()…); no se incluye")
                    emit(*[(method, path) for method, path in preds[0].alts if method is not None])
                elif api in ("RouterFunctions", "RouterFunction") and name in ("nest", "andNest") and preds:
                    self._prefix(preds[0], routes, where())
                elif api == "RouterFunctions$Builder" and name in HTTP_METHODS:
                    if args:
                        # GET("/x", h) o GET("/x", accept(…), h): el predicado no cambia la ruta
                        emit((name, args[0]))
                    elif preds:
                        emit(*[(name, path) for _, path in preds[0].alts])   # GET(GET("/a").or(GET("/b")), h)
                    else:
                        emit((name, ""))
                elif api == "RouterFunctions$Builder" and name in ("path", "nest"):
                    if name == "path":
                        texts = [args[0] if args else None]
                    else:   # nest(path("/x"), …) añade un prefijo; nest(accept(JSON), …), ninguno
                        texts = preds[0].prefixes() if preds else [""]
                    for text in texts:
                        self._group(cls, m, st.target, text, routes, depth, mounting + (here,))
                    st.reset()
            st.fresh, st.pred_fresh = fresh, pred_fresh
        for r in routes:
            r.endpoint.path = join_paths(prefix, r.path) if (prefix or r.path) else "/"
            out.append(r.endpoint)

    def _predicate(self, api: str, name: str, args: list[str | None], preds: list[_Pred], st: _State,
                   routes: int) -> _Pred:
        """El predicado que construye una llamada, con los que se lleva como argumentos (y como receptor)."""
        since = min((p.since for p in preds), default=routes)
        if api == "RequestPredicate" and name in ("and", "or") and len(preds) == 2:
            a, b = preds
            if name == "or":
                return _Pred(a.alts + b.alts, since)
            return _Pred([(ma or mb, _and_paths(pa, pb)) for ma, pa in a.alts for mb, pb in b.alts], since)
        if api == "RequestPredicates" and name in HTTP_METHODS:
            return _Pred([(name, args[0] if args else None)], since)
        if api == "RequestPredicates" and name == "path":
            return _Pred([(None, args[0] if args else None)], since)
        if api == "RequestPredicates" and name == "method":
            method, st.http_method = st.http_method, None
            return _Pred([(method, "")], since)
        return _Pred([(None, "")], since)   # accept(JSON), param("k", "v"), all(), negate()…

    def _prefix(self, pred: _Pred, routes: list[_Route], where: str) -> None:
        """``nest(predicado, …)``: la ruta del predicado delante de las rutas declaradas desde que se construyó; con
        ``path("/a").or(path("/b"))``, las rutas salen una vez por cada lado."""
        inner = routes[pred.since:]
        prefixes = pred.prefixes()
        if None in prefixes:   # nest(path(variable), …): sin el prefijo, las rutas serían otras
            self.warnings.append(f"{where}: prefijo de nest construido en tiempo de ejecución; "
                                 f"no se incluyen {len(inner)} rutas")
            prefixes.remove(None)
        del routes[pred.since:]
        for i, text in enumerate(prefixes):
            routes.extend(_Route(r.endpoint if i == 0 else _copy(r.endpoint), _and_paths(text, r.path))
                          for r in inner)

    def _group(self, cls: ClassFile, m: MemberInfo, group: _Target | None, text: str | None, routes: list[_Route],
               depth: int, mounting: tuple[tuple[str, str, str], ...]) -> None:
        """``Builder.path("/x", b -> …)`` y ``Builder.nest(…, b -> …)``: las rutas del lambda, con el prefijo."""
        if group is None:
            return
        if text is None:
            self.warnings.append(f"{cls.name}.{m.name}: prefijo de un grupo de rutas construido en tiempo de "
                                 "ejecución; sus rutas no se incluyen")
            return
        if depth >= _MAX_DEPTH:
            self.warnings.append(f"{cls.name}.{m.name}: grupos de rutas anidados a más de {_MAX_DEPTH} niveles; "
                                 "no se siguen")
            self._cuts += 1
            return
        group_cls = self.by_name.get(group.owner)
        group_m = group_cls.find_method(group.name, group.descriptor) if group_cls else None
        if group_cls is not None and group_m is not None:
            nested: list[Endpoint] = []
            self._scan(group_cls, group_m, "", nested, depth + 1, mounting)
            routes.extend(_Route(e, join_paths(text, e.path)) for e in nested)

    def _work(self, steps: int) -> bool:
        """Queda trabajo para recorrer ``steps`` instrucciones más: un jar cuyos métodos se montan unos a otros sin
        declarar rutas no tiene tope de rutas que lo pare, así que también hay un tope de instrucciones recorridas en
        todo el jar."""
        if self._steps + steps <= _MAX_STEPS:
            self._steps += steps
            return True
        self._cuts += 1
        if not self._tired:
            self._tired = True
            self.warnings.append(f"las rutas funcionales piden recorrer más de {_MAX_STEPS} instrucciones: el resto "
                                 "no se incluye")
        return False

    def _warn_total(self) -> None:
        if not self._total_full:
            self._total_full = True
            self.warnings.append(f"el jar declara más de {_MAX_TOTAL} rutas funcionales: el resto no se incluye")

    def _has_room(self) -> bool:
        return self._routes < _MAX_ROUTES and self._total + self._routes < _MAX_TOTAL

    def _room(self) -> bool:
        """Cabe otra ruta: un jar que monta lo mismo una y otra vez se corta en ``_MAX_ROUTES`` rutas por método y
        ``_MAX_TOTAL`` en todo el jar, con un aviso."""
        if self._has_room():
            self._routes += 1
            return True
        self._cuts += 1
        if not self._full:
            self._full = True
            if self._total + self._routes >= _MAX_TOTAL:
                self._warn_total()
            else:
                self.warnings.append(f"un método declara más de {_MAX_ROUTES} rutas funcionales: el resto no se "
                                     "incluye")
        return False

    def _mount(self, cls: ClassFile, m: MemberInfo, target: _Target, routes: list[_Route], depth: int,
               mounting: tuple[tuple[str, str, str], ...], given: tuple[str | None, ...]) -> None:
        """Las rutas que devuelve otro método de la aplicación, en su sitio: un ``nest`` posterior les añade el
        prefijo. Una cadena de métodos se sigue entera; un método que ya se está montando (recursión) no se vuelve
        a montar, y lo que da cada método con cada argumento se calcula una sola vez. Un resultado cortado por un
        ciclo se reutiliza donde los métodos de ese ciclo también se estén montando (el corte sería el mismo); uno
        cortado por un tope (de rutas, de trabajo o de anidamiento) no se guarda, porque depende de desde dónde se
        montó.

        El método montado empieza su propio anidamiento de grupos (``depth`` no pasa): sus rutas son las mismas se
        monte desde donde se monte. Las rutas que declara al calcularse solo cuentan para el tope mientras tanto;
        después cuentan sus copias, que son las que se quedan."""
        resolved = self._resolve(target)
        if resolved is None:
            return
        owner, method = resolved
        key = (owner.this_class, method.name, method.descriptor)
        if key in mounting:
            self._cycles.add(key)   # se corta igual mientras key se esté montando: no impide guardar el resultado
            return
        if not self._has_room():
            self._room()   # avisa y cuenta el corte
            return
        if len(mounting) > _MAX_MOUNTS:
            # como un ciclo: más de _MAX_MOUNTS niveles no es código real, y un resultado que no lo tenga en cuenta
            # al reutilizarse vale; si bloqueara la caché, una cadena larga con varios montajes por nivel sería
            # exponencial
            self.warnings.append(f"{cls.name}.{m.name}: rutas montadas a más de {_MAX_MOUNTS} niveles; no se siguen")
            return
        entry = self._mounted_routes.get((key, given))
        if entry is not None and entry[1] <= set(mounting):
            cached = entry[0]
            self._cycles |= entry[1]
        else:
            cached, cuts, held, outer = [], self._cuts, self._routes, self._cycles
            self._cycles = set()
            try:
                self._scan(owner, method, "", cached, 0, mounting, given)
            except ClassFormatError as exc:   # un helper ilegible pierde sus rutas, no las de quien lo monta
                self.warnings.append(f"{owner.name}.{method.name}: bytecode ilegible ({exc}); sus rutas no se "
                                     "incluyen")
                cached = []
            self._routes = held
            cycles = frozenset(self._cycles - {key})   # volver a sí mismo se corta igual desde cualquier sitio
            self._cycles = outer | cycles
            if self._cuts == cuts:
                self._mounted_routes[(key, given)] = (cached, cycles)
        for e in cached:
            if not self._room():
                break
            routes.append(_Route(_copy(e), e.path))

    # -- handlers ---------------------------------------------------------------

    def _endpoint(self, method: str, cls: ClassFile, m: MemberInfo, target: _Target | None) -> Endpoint:
        if target is None:
            e = Endpoint(method, "", FRAMEWORK_SPRING, cls.name, m.name, m.descriptor)
            e.add_note(NOTE)
            e.add_note("handler no identificado: sin parámetros ni cuerpo")
            return e
        e = Endpoint(method, "", FRAMEWORK_SPRING, target.owner.replace("/", "."), target.name, target.descriptor)
        e.add_note(NOTE)
        try:
            self._analyze(target, e, 0, set())
        except ClassFormatError:
            e.add_note("handler ilegible: sin parámetros ni cuerpo")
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


def _predicate_args(descriptor: str) -> int:
    """Cuántos argumentos ``RequestPredicate`` recibe una llamada."""
    try:
        params, _ = parse_method_descriptor(descriptor)
    except SignatureError:
        return 0
    return sum(1 for p in params if p.kind == "class" and p.name in _PREDICATES)


def _and_paths(a: str | None, b: str | None) -> str | None:
    """Las rutas de dos predicados juntos: desconocida si lo es una; "" si ninguno fija ruta."""
    if a is None or b is None:
        return None
    return join_paths(a, b) if (a or b) else ""


def _copy(e: Endpoint) -> Endpoint:
    """Una copia del endpoint con sus propias listas: los parámetros y el cuerpo no se modifican después."""
    c = copy.copy(e)
    c.consumes, c.produces, c.params, c.notes = list(e.consumes), list(e.produces), list(e.params), list(e.notes)
    return c


def _text_parameters(descriptor: str) -> list[bool]:
    """Los parámetros de una llamada que pueden recibir un texto (String, Object, CharSequence), en orden: True si
    es String."""
    try:
        params, _ = parse_method_descriptor(descriptor)
    except SignatureError:
        return []
    return [p.name == "java.lang.String" for p in params if p.kind == "class" and p.name in _TEXT_TYPES]


def _last_is_text(descriptor: str) -> bool:
    """El último parámetro de la llamada es Object o CharSequence (no un int ni otra clase)."""
    try:
        params, _ = parse_method_descriptor(descriptor)
    except SignatureError:
        return False
    return bool(params) and params[-1].kind == "class" and params[-1].name in _TEXT_TYPES - {"java.lang.String"}


def _string_parameters(m: MemberInfo, given: tuple[str | None, ...]) -> dict[int, str | None]:
    """Huecos de variable local de los parámetros String del método, con el texto con que se le llamó (o None)."""
    try:
        params, _ = parse_method_descriptor(m.descriptor)
    except SignatureError:
        return {}
    slots: dict[int, str | None] = {}
    slot = 0 if m.access_flags & ACC_STATIC else 1
    strings = 0
    for p in params:
        if p.kind == "class" and p.name == "java.lang.String":
            slots[slot] = given[strings] if strings < len(given) else None
            strings += 1
        slot += 2 if p.kind == "primitive" and p.name in ("long", "double") else 1
    return slots


def _string_array_parameters(m: MemberInfo) -> set[int]:
    """Huecos de variable local de los parámetros ``String[]`` (y ``String...``) del método."""
    try:
        params, _ = parse_method_descriptor(m.descriptor)
    except SignatureError:
        return set()
    slots: set[int] = set()
    slot = 0 if m.access_flags & ACC_STATIC else 1
    for p in params:
        if p.kind == "array" and p.args and p.args[0].kind == "class" and p.args[0].name == "java.lang.String":
            slots.add(slot)
        slot += 2 if p.kind == "primitive" and p.name in ("long", "double") else 1
    return slots


def _type(class_desc: str) -> JavaType:
    try:
        return parse_field_descriptor(class_desc)
    except SignatureError:
        return JavaType.of_class("java.lang.Object")


def find_functional_endpoints(
    classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, warnings: list[str]
) -> list[Endpoint]:
    return FunctionalScanner(classes, load, schemas, warnings).endpoints()
