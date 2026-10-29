"""Endpoints que Spring Data REST publica a partir de los repositorios, sin ningún controlador.

Solo se aplica si el jar incluye ``spring-data-rest-webmvc``. Reglas (las de ``RepositoryDetectionStrategies.DEFAULT``
y ``RepositoryResourceMappings``, comprobadas contra una aplicación real):

- Se publica cada interfaz pública que extiende ``Repository``, salvo ``@RepositoryRestResource(exported = false)``;
  una interfaz no pública solo si lleva ``@RepositoryRestResource``.
- Ruta: ``@RepositoryRestResource(path = …)`` o el nombre de la entidad en plural y con minúscula inicial
  (``Category`` da ``/categories``, ``Person`` da ``/people``), bajo ``spring.data.rest.base-path``.
- Con ``CrudRepository`` (o ``ListCrudRepository``, ``JpaRepository``): ``GET`` y ``POST`` de la colección y
  ``GET``, ``PUT``, ``PATCH`` y ``DELETE`` de ``/{id}``. Con ``PagingAndSortingRepository``, la colección admite
  ``page``, ``size`` y ``sort``. ``@RestResource(exported = false)`` en ``save``, ``delete…``, ``findById`` o
  ``findAll`` quita los endpoints que dependen de ese método.
- Cada consulta declarada en el repositorio (``findByLastName``) es ``GET /{ruta}/search/{método}`` (o el
  ``path`` de su ``@RestResource``), con un parámetro de query por ``@Param``.

No se incluyen los recursos de asociación (``/{id}/{propiedad}``), ``/profile`` ni el índice raíz.
"""

from __future__ import annotations

from collections.abc import Iterable

from morfeo.jar_scanner.appconfig import AppConfig
from morfeo.jar_scanner.classfile import (
    ACC_INTERFACE,
    ACC_STATIC,
    ACC_SYNTHETIC,
    Annotation,
    ClassFile,
    MemberInfo,
)
from morfeo.jar_scanner.descriptors import (
    OBJECT,
    JavaType,
    SignatureError,
    parse_method_descriptor,
    parse_method_signature,
)
from morfeo.jar_scanner.dto import SchemaBuilder, annotation_value, example_value
from morfeo.jar_scanner.javalin import ClassLoader
from morfeo.jar_scanner.model import FRAMEWORK_SPRING, JSON, Body, Endpoint, Param
from morfeo.jar_scanner.paths import join_paths
from morfeo.jar_scanner.spring import ancestors

LIBRARY = "spring-data-rest-webmvc"
NOTE = "publicado por Spring Data REST"
ACC_PUBLIC = 0x0001

_REPO = "org/springframework/data/repository/"
REPOSITORY = _REPO + "Repository"
CRUD = {_REPO + "CrudRepository", _REPO + "ListCrudRepository", "org/springframework/data/jpa/repository/JpaRepository"}
PAGING = {_REPO + "PagingAndSortingRepository", _REPO + "ListPagingAndSortingRepository",
          "org/springframework/data/jpa/repository/JpaRepository"}
REST_RESOURCE = "org.springframework.data.rest.core.annotation.RestResource"
REPOSITORY_REST_RESOURCE = "org.springframework.data.rest.core.annotation.RepositoryRestResource"
PARAM = "org.springframework.data.repository.query.Param"
_PAGEABLE = "org.springframework.data.domain.Pageable"
_SORT = "org.springframework.data.domain.Sort"

# los métodos de los que depende cada endpoint estándar
_NEEDS = {("GET", ""): {"findAll"}, ("POST", ""): {"save"}, ("GET", "/{id}"): {"findById"},
          ("PUT", "/{id}"): {"save"}, ("PATCH", "/{id}"): {"save"}, ("DELETE", "/{id}"): {"delete", "deleteById"}}

# Evo Inflector, el pluralizador de Spring Data REST: los casos que aparecen en nombres de entidades
_IRREGULAR = {"person": "people", "man": "men", "woman": "women", "child": "children", "foot": "feet",
              "tooth": "teeth", "goose": "geese", "mouse": "mice", "ox": "oxen", "datum": "data", "index": "indices",
              "matrix": "matrices", "vertex": "vertices", "criterion": "criteria", "analysis": "analyses",
              "crisis": "crises", "thesis": "theses", "leaf": "leaves", "knife": "knives", "life": "lives",
              "wife": "wives", "half": "halves", "shelf": "shelves", "thief": "thieves", "wolf": "wolves"}
_UNCOUNTABLE = {"equipment", "information", "rice", "money", "species", "series", "fish", "sheep", "news",
                "software", "hardware", "metadata", "feedback", "staff", "traffic", "audio", "music"}


def plural(word: str) -> str:
    """Plural inglés de la última palabra de un nombre en CamelCase (``BankAccount`` da ``BankAccounts``)."""
    cut = max((i for i, ch in enumerate(word) if ch.isupper()), default=0)
    head, last = word[:cut], word[cut:]
    low = last.lower()
    if low in _UNCOUNTABLE:
        out = low
    elif low in _IRREGULAR:
        out = _IRREGULAR[low]
    elif low.endswith(("s", "x", "z", "ch", "sh")):
        out = low + "es"
    elif low.endswith("y") and len(low) > 1 and low[-2] not in "aeiou":
        out = low[:-1] + "ies"
    else:
        out = low + "s"
    if last[:1].isupper():
        out = out[:1].upper() + out[1:]
    return head + out


def default_path(domain: str) -> str:
    simple = domain.rsplit(".", 1)[-1].rsplit("$", 1)[-1]
    name = plural(simple)
    return name[:1].lower() + name[1:]


def _ann(annotations: Iterable[Annotation], type_name: str) -> Annotation | None:
    return next((a for a in annotations if a.type_name == type_name), None)


def _exported(ann: Annotation | None) -> bool:
    return ann is None or ann.get("exported", True) is not False


class DataRestScanner:
    def __init__(self, classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, config: AppConfig,
                 warnings: list[str]) -> None:
        self.classes, self.load, self.schemas, self.config, self.warnings = classes, load, schemas, config, warnings

    def endpoints(self) -> list[Endpoint]:
        base, unresolved = self.config.resolve(self.config.get("spring.data.rest.base-path") or "")
        for placeholder in unresolved:
            self.warnings.append(f"placeholder sin resolver en spring.data.rest.base-path: {placeholder}")
        out: list[Endpoint] = []
        seen_domains: set[str] = set()
        for cls in self.classes:
            if not cls.access_flags & ACC_INTERFACE:
                continue
            supers = ancestors(cls, self.load)
            repo = next((b for c, b in supers if c.this_class == REPOSITORY), None)
            if repo is None:
                continue
            rrr = _ann(cls.annotations, REPOSITORY_REST_RESOURCE)
            public = bool(cls.access_flags & ACC_PUBLIC)
            if not (_exported(rrr) if public else rrr is not None and _exported(rrr)):
                continue
            domain = repo.get("T") or OBJECT
            id_type = repo.get("ID") or JavaType.of_class("java.lang.String")
            if domain.name in seen_domains:
                self.warnings.append(f"{cls.name}: otro repositorio publica ya {domain.name}; se ignora")
                continue
            seen_domains.add(domain.name)
            given = annotation_value(rrr, "path") if rrr is not None else None
            path = join_paths(base, given if isinstance(given, str) and given else default_path(domain.name))
            names = {c.this_class for c, _ in supers}
            out.extend(self._standard(cls, path, domain, id_type, bool(names & CRUD), bool(names & PAGING)))
            out.extend(self._searches(cls, path))
        return out

    # -- recursos estándar ----------------------------------------------------------

    def _hidden(self, cls: ClassFile) -> set[str]:
        """Métodos que el repositorio redeclara con ``@RestResource(exported = false)``."""
        return {m.name for m in cls.methods if not _exported(_ann(m.annotations, REST_RESOURCE))}

    def _standard(self, cls: ClassFile, path: str, domain: JavaType, id_type: JavaType, crud: bool,
                  paging: bool) -> list[Endpoint]:
        hidden = self._hidden(cls)
        out = []
        for (method, suffix), needs in _NEEDS.items():
            if not crud and not (paging and (method, suffix) == ("GET", "")):
                continue
            if needs & hidden:
                continue
            e = self._endpoint(method, join_paths(path, suffix), cls, min(needs))
            if suffix:
                e.add_param(Param("id", "path", id_type.display(), self.schemas.schema(id_type), True))
            if method in ("POST", "PUT", "PATCH"):
                schema = self.schemas.schema(domain)
                e.body = Body(domain.display(), JSON, schema, example_value(schema))
            if (method, suffix) == ("GET", "") and paging:
                self._paging(e)
            out.append(e)
        return out

    # -- consultas -----------------------------------------------------------------

    def _searches(self, cls: ClassFile, path: str) -> list[Endpoint]:
        out = []
        for m in cls.methods:
            if m.access_flags & (ACC_STATIC | ACC_SYNTHETIC) or m.code is not None or m.name.startswith("<"):
                continue   # solo los métodos abstractos son consultas (los default no se publican)
            if m.name in _CRUD_METHODS:
                continue
            rr = _ann(m.annotations, REST_RESOURCE)
            if not _exported(rr):
                continue
            given = annotation_value(rr, "path") if rr is not None else None
            name = given if isinstance(given, str) and given else m.name
            e = self._endpoint("GET", join_paths(path, "search", name), cls, m.name, m.descriptor)
            self._query_params(e, m)
            out.append(e)
        if out:
            index = self._endpoint("GET", join_paths(path, "search"), cls, "search")
            index.add_note("lista de consultas del repositorio")
            out.insert(0, index)
        return out

    def _query_params(self, e: Endpoint, m: MemberInfo) -> None:
        try:
            types = (parse_method_signature(m.signature).parameters if m.signature
                     else parse_method_descriptor(m.descriptor)[0])
        except SignatureError:
            return
        for i, t in enumerate(types):
            if t.kind == "class" and t.name in (_PAGEABLE, _SORT):
                self._paging(e, sort_only=t.name == _SORT)
                continue
            groups = m.parameter_annotations
            param = _ann(groups[i] if i < len(groups) else (), PARAM)
            name = annotation_value(param, "value") if param is not None else None
            if not isinstance(name, str) or not name:
                name = m.parameters[i].name if i < len(m.parameters) and m.parameters[i].name else f"arg{i}"
                e.add_note(f"parámetro {i} sin @Param: Spring Data REST lo espera como '{name}' solo si se compiló "
                           "con -parameters")
            e.add_param(Param(name, "query", t.display(), self.schemas.schema(t), False))

    def _paging(self, e: Endpoint, sort_only: bool = False) -> None:
        integer = {"type": "integer", "format": "int32", "java_type": "int"}
        string = {"type": "string", "java_type": "java.lang.String"}
        for name, schema in (() if sort_only else (("page", integer), ("size", integer))) + (("sort", string),):
            e.add_param(Param(name, "query", schema["java_type"], dict(schema), False))

    def _endpoint(self, method: str, path: str, cls: ClassFile, source: str, descriptor: str = "") -> Endpoint:
        e = Endpoint(method, path, FRAMEWORK_SPRING, cls.name, source, descriptor)
        e.add_note(NOTE)
        return e


# Métodos de CrudRepository y compañía: no son consultas aunque el repositorio los redeclare
_CRUD_METHODS = {"save", "saveAll", "findById", "existsById", "findAll", "findAllById", "count", "deleteById",
                 "delete", "deleteAllById", "deleteAll", "flush", "saveAndFlush", "saveAllAndFlush",
                 "deleteAllInBatch", "deleteAllByIdInBatch", "deleteInBatch", "getOne", "getById",
                 "getReferenceById"}


def find_data_rest_endpoints(classes: list[ClassFile], load: ClassLoader, schemas: SchemaBuilder, config: AppConfig,
                             warnings: list[str]) -> list[Endpoint]:
    return DataRestScanner(classes, load, schemas, config, warnings).endpoints()
