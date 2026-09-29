from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from morfeo.cli import main
from morfeo.common import read_json
from morfeo.jar_scanner import scan_jar

BACKEND_JAR = Path(__file__).resolve().parents[3] / "backend-java" / "target" / "bank-api-stress.jar"


def params(endpoint: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(p["name"], p["in"]): p for p in endpoint["params"]}


@pytest.mark.javac
def test_javalin_fixture(jars: Any) -> None:
    doc = scan_jar(jars.javalin)
    e = {x["id"]: x for x in doc["endpoints"]}
    assert set(e) == {
        "GET /admin/stats",
        "POST /admin",
        "GET /admin/users/{userId}",
        "GET /api/products",
        "GET /api/products/{id}",
        "POST /api/orders",
        "PUT /api/orders/{id}",
        "DELETE /api/orders/{id}",
    }
    assert doc["frameworks"] == ["javalin"]
    # base + "/stock" no es constante: se omite con aviso en vez de inventar la ruta
    assert not any("stock" in k or k == "GET /api/v2" for k in e)
    assert any("construida en tiempo de ejecución" in w for w in doc["warnings"])
    assert doc["jar"]["layout"] == "plain"
    # ApiBuilder anidado, <param> pasa a {param}
    assert ("userId", "path") in params(e["GET /admin/users/{userId}"])
    assert ("note", "form") in params(e["POST /admin"])
    # queryParamAsClass con tipo; header(nombre, valor) de la respuesta no cuenta
    products = params(e["GET /api/products"])
    assert products[("page", "query")]["java_type"] == "java.lang.Integer"
    assert ("X-Page", "header") not in products
    # method reference
    assert set(params(e["GET /api/products/{id}"])) == {("id", "path"), ("currency", "query"), ("X-Trace", "header")}
    # cuerpo directo y a través de dos métodos auxiliares
    for key in ("POST /api/orders", "PUT /api/orders/{id}"):
        body = e[key]["body"]
        assert body["java_type"] == "com.example.shop.OrderRequest"
        assert list(body["schema"]["properties"]) == ["customer_id", "products", "total"]
    # clase que implementa Handler
    delete = e["DELETE /api/orders/{id}"]
    assert delete["source"]["class"] == "com.example.shop.DeleteHandler"
    assert set(params(delete)) == {("id", "path"), ("session", "cookie")}


@pytest.mark.javac
def test_no_javalin_flag(jars: Any) -> None:
    assert scan_jar(jars.javalin, detect_javalin=False)["endpoints"] == []


@pytest.mark.skipif(not BACKEND_JAR.exists(), reason="no está el jar del backend")
def test_backend_jar(tmp_path: Any) -> None:
    out = tmp_path / "endpoints.json"
    assert main(["scan", str(BACKEND_JAR), "-o", str(out)]) == 0
    doc = read_json(out)
    e = {x["id"]: x for x in doc["endpoints"]}
    assert set(e) == {"GET /api/saldo/{id}", "POST /api/ingreso", "POST /api/retirada", "POST /api/usuario/crear"}
    assert params(e["GET /api/saldo/{id}"])[("id", "path")]["required"] is True
    for key in ("POST /api/ingreso", "POST /api/retirada"):
        assert e[key]["body"]["java_type"] == "com.example.bankapi.dto.MovimientoRequest"
        assert e[key]["body"]["example"] == {"id": "string", "cantidad": 1.0}
    crear = e["POST /api/usuario/crear"]["body"]["schema"]["properties"]
    assert crear["saldo_inicial"]["format"] == "decimal"  # renombrado por @JsonProperty
    assert doc["jar"]["class_versions"] == {"min": 61, "max": 61}


def test_cli_reports_bad_jar(tmp_path: Any, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "roto.jar"
    bad.write_bytes(b"esto no es un zip")
    assert main(["scan", str(bad), "-o", str(tmp_path / "e.json")]) == 1
    assert "no es un fichero zip" in capsys.readouterr().err
