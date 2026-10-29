"""Piezas comunes de los frameworks que declaran endpoints con anotaciones en métodos (Jakarta REST, Micronaut).

Spring tiene su propio módulo (spring.py) por sus reglas particulares; aquí está lo que comparten los demás:
qué métodos de una clase y de sus ancestros son el mismo handler, el tipo y el nombre de cada parámetro, y qué
clases son código generado por el framework y no de la aplicación.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from morfeo.jar_scanner.classfile import (
    ACC_BRIDGE,
    ACC_STATIC,
    ACC_SYNTHETIC,
    Annotation,
    ClassFile,
    MemberInfo,
)
from morfeo.jar_scanner.descriptors import (
    JavaType,
    SignatureError,
    parameter_slots,
    parse_method_descriptor,
    parse_method_signature,
)

ClassLoader = Callable[[str], ClassFile | None]

# Clases que generan Quarkus (ArC, Quarkus REST), Micronaut y los proxies de CDI: llevan copias de las anotaciones
# de la clase original y no son endpoints propios.
GENERATED_MARKERS = ("$$", "_Bean", "_ClientProxy", "_Subclass", "$quarkusrestinvoker$", "$Definition",
                     "$Introspection", "$Exec", "$InterceptedDefinition", "$Intercepted", "_ResourceMethod")


def is_generated(cls: ClassFile) -> bool:
    if cls.access_flags & ACC_SYNTHETIC:
        return True
    simple = cls.this_class.rsplit("/", 1)[-1]
    # "$$" and "$quarkusrestinvoker$" can be anywhere; the rest end the name or a nested part ("Foo_Bean",
    # "Foo$Definition$Exec"), so that "CoffeeBean" or "Foo$Executor" are application classes
    return "$$" in simple or "$quarkusrestinvoker$" in simple or any(
        simple.endswith(m) or f"{m}$" in simple for m in GENERATED_MARKERS if m not in ("$$", "$quarkusrestinvoker$"))


def annotation_names(items: Iterable[Annotation]) -> set[str]:
    return {a.type_name for a in items}


def find(items: Iterable[Annotation], *names: str) -> Annotation | None:
    return next((a for a in items if a.type_name in names), None)


@dataclass
class Handler:
    """Un método de la clase concreta y la declaración (en ella o en un ancestro) que lleva las anotaciones."""

    cls: ClassFile           # clase concreta
    owner: ClassFile         # clase o interfaz donde están las anotaciones
    method: MemberInfo
    bindings: dict[str, JavaType]

    def parameter_types(self) -> list[JavaType]:
        try:
            if self.method.signature:
                params = parse_method_signature(self.method.signature).parameters
            else:
                params = parse_method_descriptor(self.method.descriptor)[0]
        except SignatureError:
            return []
        return [p.substitute(self.bindings) for p in params]

    def return_type(self) -> JavaType | None:
        try:
            if self.method.signature:
                return parse_method_signature(self.method.signature).return_type.substitute(self.bindings)
            return parse_method_descriptor(self.method.descriptor)[1]
        except SignatureError:
            return None

    def parameter_annotations(self, index: int) -> tuple[Annotation, ...]:
        groups = self.method.parameter_annotations
        return groups[index] if index < len(groups) else ()

    def parameter_name(self, index: int, types: list[JavaType], fallback: MemberInfo | None = None) -> str | None:
        """Nombre del parámetro: MethodParameters (-parameters) o LocalVariableTable (-g), del método anotado o del
        que lo implementa (las interfaces no tienen código del que sacar nombres)."""
        for m in (self.method, fallback):
            if m is None:
                continue
            if index < len(m.parameters) and m.parameters[index].name:
                return m.parameters[index].name
            if m.code is not None and m.code.local_variables:
                slot = parameter_slots(tuple(types), bool(m.access_flags & ACC_STATIC))[index]
                for lv in m.code.local_variables:
                    if lv.index == slot and lv.start_pc == 0:
                        return lv.name
        return None


def handlers(cls: ClassFile, ancestors: list[tuple[ClassFile, dict[str, JavaType]]],
             annotated: Callable[[MemberInfo], bool]) -> list[tuple[Handler, MemberInfo | None]]:
    """Por cada método de la clase concreta (y los heredados), la primera declaración con anotaciones del framework,
    buscando en la clase y después en sus ancestros, como hace Jakarta REST. Devuelve también el método concreto
    que la implementa, de donde salen los nombres de los parámetros."""
    out: list[tuple[Handler, MemberInfo | None]] = []
    seen: list[tuple[str, tuple[str | None, ...] | None]] = []
    chain = [(cls, {})] + ancestors
    for c, bindings in chain:
        for m in c.methods:
            if m.access_flags & (ACC_STATIC | ACC_BRIDGE | ACC_SYNTHETIC) or m.name.startswith("<"):
                continue
            key = (m.name, _erased_parameters(m, bindings))
            if any(name == key[0] and _same_parameters(params, key[1]) for name, params in seen):
                continue
            decl = next(((o, b, om) for o, b in chain for om in o.methods if om.name == m.name and annotated(om)
                         and _same_parameters(_erased_parameters(om, b), key[1])), None)
            if decl is None:
                continue
            seen.append(key)
            impl = next((om for om in cls.methods if om.name == m.name and not om.access_flags & (ACC_BRIDGE | ACC_SYNTHETIC)
                         and _same_parameters(_erased_parameters(om, {}), key[1])), None)
            out.append((Handler(cls, decl[0], decl[2], decl[1]), impl))
    return out


def _erased_parameters(m: MemberInfo, bindings: dict[str, JavaType]) -> tuple[str | None, ...] | None:
    """Tipos de los parámetros sin genéricos (None: una variable de tipo sin ligar, que casa con cualquiera)."""
    try:
        if m.signature:
            params = parse_method_signature(m.signature).parameters
        else:
            params = parse_method_descriptor(m.descriptor)[0]
    except SignatureError:
        return None
    return tuple(_erasure(p.substitute(bindings)) for p in params)


def _erasure(t: JavaType) -> str | None:
    if t.kind in ("class", "primitive"):
        return t.name
    if t.kind == "array" and t.component() is not None:
        inner = _erasure(t.component())
        return inner + "[]" if inner is not None else None
    return None


def _same_parameters(a: tuple[str | None, ...] | None, b: tuple[str | None, ...] | None) -> bool:
    if a is None or b is None:   # firma ilegible: como antes, basta con el nombre
        return True
    return len(a) == len(b) and all(x is None or y is None or x == y or "java.lang.Object" in (x, y)
                                    for x, y in zip(a, b))
