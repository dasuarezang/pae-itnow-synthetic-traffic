"""Spring Boot más allá de los controladores anotados: rutas funcionales, Spring Data REST y módulos."""

from __future__ import annotations

from typing import Any

import pytest

from morfeo.jar_scanner import scan_jar
from morfeo.jar_scanner.datarest import default_path, plural


@pytest.fixture(scope="module")
def doc(jars: Any) -> dict[str, Any]:
    return scan_jar(jars.extra)


def by_id(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in doc["endpoints"]}


def params(e: dict[str, Any]) -> set[tuple[str, str]]:
    return {(p["name"], p["in"]) for p in e["params"]}


# ---------------------------------------------------------------- rutas funcionales
FUNCTIONAL = {
    "GET /fn/hello", "POST /fn/hello",                         # route(GET(..)).andRoute(POST(..).and(..))
    "GET /accounts", "POST /accounts",                         # builder
    "GET /accounts/{id}/movements",                            # builder.path("/accounts/{id}", b -> ...)
    "PUT /accounts/{id}/cards/{card}",                         # ... .nest(path("/cards"), c -> ...)
    "GET /legacy/a", "POST /legacy/b",                         # nest(path("/legacy"), route(..).andRoute(..))
    "PUT /rx/orders/{id}", "DELETE /rx/orders/{id}",           # WebFlux
}


def test_functional_routes(doc: dict[str, Any]) -> None:
    found = {i for i, e in by_id(doc).items() if "ruta funcional (RouterFunction)" in e["notes"]}
    assert found == FUNCTIONAL


def test_functional_handler_is_read(doc: dict[str, Any]) -> None:
    card = by_id(doc)["PUT /accounts/{id}/cards/{card}"]
    assert params(card) == {("id", "path"), ("card", "path"), ("currency", "query")}
    assert card["body"]["java_type"].endswith("Limit")
    assert card["source"]["method"] == "card"
    order = by_id(doc)["PUT /rx/orders/{id}"]
    assert params(order) == {("id", "path"), ("format", "query")}
    assert order["body"]["java_type"].endswith("Order")


def test_runtime_route_is_reported_not_guessed(doc: dict[str, Any]) -> None:
    assert not any(i.endswith("/x") for i in by_id(doc))
    assert any("construida en tiempo de ejecución" in w for w in doc["warnings"])


# ---------------------------------------------------------------- Spring Data REST
def test_data_rest_resources(doc: dict[str, Any]) -> None:
    ids = {i for i, e in by_id(doc).items() if "publicado por Spring Data REST" in e["notes"]}
    crud = {"GET {p}", "POST {p}", "GET {p}/{{id}}", "PUT {p}/{{id}}", "PATCH {p}/{{id}}", "DELETE {p}/{{id}}"}
    expected = {x.format(p="/api/people") for x in crud} | {x.format(p="/api/categories") for x in crud}
    expected |= {x.format(p="/api/memo") for x in crud} - {"DELETE /api/memo/{id}"}   # deleteById oculto
    expected |= {"GET /api/people/search", "GET /api/people/search/findByLastName", "GET /api/people/search/first"}
    assert ids == expected   # sin SecretRepository (exported = false) ni HiddenRepository (no pública)


def test_data_rest_details(doc: dict[str, Any]) -> None:
    eps = by_id(doc)
    assert params(eps["GET /api/people"]) == {("page", "query"), ("size", "query"), ("sort", "query")}
    assert params(eps["GET /api/categories"]) == set()   # solo CrudRepository: sin paginación
    assert params(eps["GET /api/people/search/findByLastName"]) == {("name", "query"), ("page", "query"),
                                                                  ("size", "query"), ("sort", "query")}
    item = eps["GET /api/people/{id}"]
    assert [(p["name"], p["java_type"]) for p in item["params"]] == [("id", "java.lang.Long")]
    body = eps["POST /api/people"]["body"]
    assert body["java_type"].endswith("Person") and set(body["example"]) == {"id", "firstName", "lastName"}


@pytest.mark.parametrize("name, expected", [
    ("Person", "people"), ("Category", "categories"), ("Address", "addresses"), ("Child", "children"),
    ("Book", "books"), ("BankAccount", "bankAccounts"), ("Day", "days"), ("Box", "boxes"), ("Status", "statuses"),
])
def test_default_path_is_the_plural(name: str, expected: str) -> None:
    # comprobado contra Spring Data REST real: Category, Address, Child, Book (y Person en Evo Inflector)
    assert default_path(f"com.example.{name}") == expected
    assert plural(name)[:1] == name[:1]


def test_without_data_rest_repositories_are_not_endpoints(jars: Any) -> None:
    # bank.jar no trae spring-data-rest-webmvc: un repositorio es solo acceso a datos
    assert not any("Spring Data REST" in " ".join(e["notes"]) for e in scan_jar(jars.spring_boot)["endpoints"])


# ---------------------------------------------------------------- módulos y configuración
def test_controllers_in_an_application_module(doc: dict[str, Any]) -> None:
    eps = by_id(doc)
    assert "GET /transfers/{id}" in eps
    assert "GET /acme/admin" not in eps   # otra librería, otro paquete: Spring no la escanea
    assert any("extra-web-1.0.jar" in w and "acme" not in w for w in doc["warnings"])


def test_include_lib_still_decides_when_given(jars: Any) -> None:
    only = scan_jar(jars.extra, include_lib=["acme-*.jar"], packages=["org.acme"])
    assert {e["id"] for e in only["endpoints"]} == {"GET /acme/admin"}


def test_actuator_is_mentioned(doc: dict[str, Any]) -> None:
    assert any("Actuator" in w for w in doc["warnings"])


def test_webflux_base_path(jars: Any) -> None:
    flux = scan_jar(jars.extra_flux)
    assert flux["context_path"] == "/reactive"
    assert "PUT /reactive/rx/orders/{id}" in {e["id"] for e in flux["endpoints"]}


def test_bank_jar_is_unchanged(jars: Any) -> None:
    # los fixtures de siempre: ningún aviso nuevo ni endpoint de más
    doc = scan_jar(jars.spring_boot)
    assert not any("módulos de la aplicación" in w or "Actuator" in w for w in doc["warnings"])
