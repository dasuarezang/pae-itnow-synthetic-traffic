"""Otros frameworks Java: Jakarta REST (Quarkus, Jersey, Dropwizard…) y Micronaut."""

from __future__ import annotations

from typing import Any

import pytest

from morfeo.jar_scanner import scan_jar
from morfeo.jar_scanner.jaxrs import template
from morfeo.jar_scanner.micronaut import header_name, split_template


def by_id(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in doc["endpoints"]}


def params(e: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(p["name"], p["in"]): p for p in e["params"]}


# ---------------------------------------------------------------- Jakarta REST
@pytest.fixture(scope="module")
def rs(jars: Any) -> dict[str, Any]:
    return scan_jar(jars.jaxrs)


def test_jaxrs_endpoints(rs: dict[str, Any]) -> None:
    assert set(by_id(rs)) == {
        "GET /shop/products", "POST /shop/products", "GET /shop/products/{id:\\d+}", "DELETE /shop/products/{id}",
        "PURGE /shop/products/cache",                                            # @HttpMethod propio
        "GET /shop/products/{id}/reviews", "POST /shop/products/{id}/reviews",   # localizador de subrecursos
        "POST /shop/orders", "GET /shop/orders/search",                          # anotaciones en la interfaz
        "GET /shop/legacy/{id}",                                                 # javax.ws.rs
    }
    assert rs["context_path"] == "/shop"
    assert {e["framework"] for e in rs["endpoints"]} == {"jaxrs"}


def test_jaxrs_parameters(rs: dict[str, Any]) -> None:
    eps = by_id(rs)
    listing = params(eps["GET /shop/products"])
    assert set(listing) == {("q", "query"), ("size", "query")}   # @Context UriInfo no viene de la petición
    assert listing[("size", "query")]["default"] == "20"
    assert set(params(eps["GET /shop/products/{id:\\d+}"])) == {("id", "path"), ("X-Tenant", "header")}
    assert set(params(eps["DELETE /shop/products/{id}"])) == {("id", "path"), ("session", "cookie")}
    assert eps["POST /shop/products"]["body"]["java_type"].endswith("Product")
    orders = eps["POST /shop/orders"]
    assert set(params(orders)) == {("product", "form"), ("units", "form")}
    assert orders["consumes"] == ["application/x-www-form-urlencoded"]
    assert set(params(eps["GET /shop/orders/search"])) == {("status", "query"), ("X-Trace", "header")}  # @BeanParam
    assert eps["POST /shop/products/{id}/reviews"]["body"]["java_type"].endswith("Review")


def test_rest_client_is_not_an_endpoint(rs: dict[str, Any]) -> None:
    assert not any("/rates" in i for i in by_id(rs))
    assert any("RatesClient" in w and "cliente REST" in w for w in rs["warnings"])


@pytest.mark.parametrize("raw, expected", [("{id: \\d+}", "{id:\\d+}"), ("{ a : [a-z]{3} }/{b}", "{a:[a-z]{3}}/{b}"),
                                           ("/x/{id}", "/x/{id}")])
def test_jaxrs_template(raw: str, expected: str) -> None:
    assert template(raw) == expected


# ---------------------------------------------------------------- Quarkus
def test_quarkus_uber_jar(jars: Any) -> None:
    doc = scan_jar(jars.quarkus)
    eps = by_id(doc)
    # la Main-Class es del framework: se buscan los paquetes de la aplicación por sus anotaciones
    assert set(eps) == {"GET /bank/api/accounts", "GET /bank/api/accounts/{iban}",
                        "POST /bank/api/accounts/{iban}/deposit"}
    assert set(params(eps["GET /bank/api/accounts/{iban}"])) == {("iban", "path"), ("X-Channel", "header")}
    deposit = params(eps["POST /bank/api/accounts/{iban}/deposit"])
    assert set(deposit) == {("iban", "path"), ("cents", "form")}
    assert set(params(eps["GET /bank/api/accounts"])) == {("owner", "query")}


def test_quarkus_fast_jar(jars: Any) -> None:
    doc = scan_jar(jars.quarkus_fast)
    assert "GET /bank/api/accounts" in by_id(doc)
    assert any("quarkus-run.jar es solo el lanzador" in w for w in doc["warnings"])


# ---------------------------------------------------------------- Micronaut
@pytest.fixture(scope="module")
def mn(jars: Any) -> dict[str, Any]:
    return scan_jar(jars.micronaut)


def test_micronaut_endpoints(mn: dict[str, Any]) -> None:
    assert set(by_id(mn)) == {
        "GET /m1/cards", "POST /m1/cards", "DELETE /m1/cards/{number}", "GET /m1/cards/{number}",
        "HEAD /m1/cards/{number}", "GET /m1/cards/search", "GET /m1/cards/find", "POST /m1/cards/{number}/limit",
        "GET /m1/ping",
    }
    assert mn["context_path"] == "/m1"
    assert any("RatesClient" in w for w in mn["warnings"])


def test_micronaut_parameters(mn: dict[str, Any]) -> None:
    eps = by_id(mn)
    assert set(params(eps["GET /m1/cards"])) == {("max", "query"), ("offset", "query")}   # {?max,offset}
    assert set(params(eps["GET /m1/cards/{number}"])) == {("number", "path"), ("X-Channel", "header")}
    assert set(params(eps["GET /m1/cards/search"])) == {("holder", "query")}
    assert eps["POST /m1/cards"]["body"]["java_type"].endswith("Card")
    limit = eps["POST /m1/cards/{number}/limit"]
    assert set(params(limit)) == {("number", "path")} and limit["body"]["java_type"].endswith("Card")


@pytest.mark.parametrize("uri, path, query", [("{?max,offset}", "", ["max", "offset"]), ("/x{/id}", "/x/{id}", []),
                                              ("/a/{b}{?c}", "/a/{b}", ["c"])])
def test_micronaut_template(uri: str, path: str, query: list[str]) -> None:
    assert split_template(uri) == (path, query)


def test_micronaut_header_name() -> None:
    assert header_name("contentType") == "Content-Type"
    assert header_name("xChannel") == "X-Channel"
