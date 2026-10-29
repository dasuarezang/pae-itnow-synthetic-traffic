"""Casos que el escáner perdía o leía mal, encontrados en la revisión de código de analyzer-spring (29 Oct 2026).

Cada test reproduce un patrón habitual de la documentación de cada framework.
"""

from __future__ import annotations

from typing import Any

import pytest

from morfeo.jar_scanner import scan_jar


def by_id(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in doc["endpoints"]}


@pytest.fixture(scope="module")
def fn(jars: Any) -> dict[str, Any]:
    return scan_jar(jars.regress_fn)


def test_nest_with_a_predicate_that_is_not_a_path(fn: dict[str, Any]) -> None:
    # route().path("/person", b -> b.nest(accept(JSON), b2 -> b2.GET("/{id}", h).GET(h)).POST(h))
    ids = set(by_id(fn))
    assert {"GET /person/{id}", "GET /person", "POST /person"} <= ids


def test_a_text_loaded_before_the_route_is_not_the_route(fn: dict[str, Any]) -> None:
    ids = set(by_id(fn))
    assert "GET /three" in ids
    assert not any("registering" in i for i in ids)


def test_routes_mounted_from_another_method_keep_the_prefix(fn: dict[str, Any]) -> None:
    ids = set(by_id(fn))
    assert "GET /v1/items" in ids
    assert "GET /items" not in ids   # common() is only mounted under /v1


def test_or_predicate_gives_both_routes(fn: dict[str, Any]) -> None:
    assert {"GET /a", "GET /b"} <= set(by_id(fn))


def test_a_predicate_with_two_texts_takes_both(fn: dict[str, Any]) -> None:
    # route().GET("/p1", param("k", "v"), h): "k" and "v" belong to param()
    ids = set(by_id(fn))
    assert "GET /p1" in ids
    assert "GET /k" not in ids and "GET /v" not in ids


def test_a_chain_of_five_mounted_methods(fn: dict[str, Any]) -> None:
    assert "GET /a/b/c/d/e" in set(by_id(fn))


def test_a_method_that_calls_itself_keeps_its_route(fn: dict[str, Any]) -> None:
    assert "GET /rec" in set(by_id(fn))


def test_an_inherited_method_mounted_with_a_prefix(fn: dict[str, Any]) -> None:
    ids = set(by_id(fn))
    assert "GET /v9/b9" in ids and "GET /b9" not in ids


def test_or_predicate_in_the_builder(fn: dict[str, Any]) -> None:
    assert {"GET /g1", "GET /g2"} <= set(by_id(fn))


def test_a_route_from_a_field_is_not_an_earlier_text(fn: dict[str, Any]) -> None:
    assert not any("hello" in i for i in by_id(fn))
    assert any("fromField" in w and "tiempo de ejecución" in w for w in fn["warnings"])


def test_functional_regressions_have_exactly_these_routes(fn: dict[str, Any]) -> None:
    assert set(by_id(fn)) == {"GET /person/{id}", "GET /person", "POST /person", "GET /three", "GET /p1",
                              "GET /v1/items", "GET /a/b/c/d/e", "GET /rec", "GET /v9/b9", "GET /a", "GET /b",
                              "GET /g1", "GET /g2"}


@pytest.fixture(scope="module")
def rs(jars: Any) -> dict[str, Any]:
    return scan_jar(jars.regress_rs)


def test_a_documented_body_is_still_the_body(rs: dict[str, Any]) -> None:
    # @org.eclipse.microprofile.openapi.annotations.parameters.RequestBody only documents the body
    body = by_id(rs)["POST /res/mp"]["body"]
    assert body is not None and body["java_type"].endswith("Dto")


def test_overloads_with_the_same_arity_are_two_endpoints(rs: dict[str, Any]) -> None:
    assert {"GET /res/a/{id}", "GET /res/b/{n}", "GET /res/o", "GET /res/s"} <= set(by_id(rs))


def test_array_parameters(rs: dict[str, Any]) -> None:
    eps = by_id(rs)
    assert eps["POST /res/bytes"]["body"]["java_type"] == "byte[]"
    assert {(p["name"], p["in"]) for p in eps["GET /res/tags"]["params"]} == {("tag", "query")}


def test_jersey_multipart_parts_are_form_parameters(rs: dict[str, Any]) -> None:
    up = by_id(rs)["POST /res/up"]
    assert up["body"] is None
    assert {(p["name"], p["in"]) for p in up["params"]} == {("file", "form"), ("name", "form")}
    assert up["consumes"] == ["multipart/form-data"]


@pytest.fixture(scope="module")
def mn(jars: Any) -> dict[str, Any]:
    return scan_jar(jars.regress_mn)


def test_micronaut_several_uris_with_one_consumes(mn: dict[str, Any]) -> None:
    eps = by_id(mn)
    assert {"POST /mn/a", "POST /mn/b"} <= set(eps)
    assert eps["POST /mn/a"]["consumes"] == ["application/json"]


def test_micronaut_array_parameter(mn: dict[str, Any]) -> None:
    assert {(p["name"], p["in"]) for p in by_id(mn)["GET /mn/tags"]["params"]} == {("tag", "query")}


def test_micronaut_several_consumes_are_one_endpoint(mn: dict[str, Any]) -> None:
    eps = by_id(mn)
    assert eps["POST /mn/c"]["consumes"] == ["application/json", "application/xml"]
    assert not any("duplicado" in w for w in mn["warnings"])


def test_spring_boot_with_jersey_uses_the_context_path_and_the_jersey_path(jars: Any) -> None:
    doc = scan_jar(jars.regress_jersey)
    assert set(by_id(doc)) == {"GET /bank/api/accounts/{id}"}
    assert doc["context_path"] == "/bank/api"


class _Cls:
    """Lo mínimo de un ClassFile para is_generated y ancestors."""

    def __init__(self, name: str, super_class: str = "java/lang/Object") -> None:
        self.this_class, self.super_class, self.access_flags = name, super_class, 0
        self.interfaces, self.signature = (), None


@pytest.mark.parametrize("name, generated", [
    ("org/acme/CardResource_Bean", True), ("org/acme/CardResource_ClientProxy", True),
    ("com/example/$CardController$Definition", True), ("com/example/$CardController$Definition$Exec", True),
    ("org/acme/Foo$$Lambda", True),
    ("com/example/CoffeeBean", False), ("com/example/Foo$Executor", False), ("com/example/Order$Definitions", False),
])
def test_generated_classes_by_suffix_not_substring(name: str, generated: bool) -> None:
    from morfeo.jar_scanner.annotated import is_generated
    assert is_generated(_Cls(name)) is generated  # type: ignore[arg-type]


def test_an_endless_inheritance_chain_does_not_exhaust_the_stack() -> None:
    from morfeo.jar_scanner.spring import ancestors
    chain = {f"c/C{i}": _Cls(f"c/C{i}", f"c/C{i + 1}") for i in range(5000)}
    found = ancestors(chain["c/C0"], chain.get)  # type: ignore[arg-type]
    assert 0 < len(found) <= 70
