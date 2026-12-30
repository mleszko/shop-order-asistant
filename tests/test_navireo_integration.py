from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from agents.graph import is_promotion
from config import load_settings
from data_layer.erp_repository import ERPRepository, _read_select
from engine.rules_engine import evaluate_inventory
from storage.order_history import OrderLine


def test_navireo_ten_column_mapping_and_defaults() -> None:
    rows = [{
        "SKU": "NAV-001",
        "Nazwa": "Dywan Navireo",
        "Dostawca": "Dostawca SQL",
        "Stan obecny": 5,
        "Ilość zamówiona (ZD)": 3,
        "Sprzedaż 14 dni": 20,
        "Sprzedaż 30 dni": 45,
        "Sprzedaż 365 dni": 500,
        "Ostatnia cena zakupu netto": 80.0,
        "Średnia cena sprzedaży netto 14 dni": 120.0,
    }]

    records, defaulted = ERPRepository.map_navireo_rows(rows)

    assert len(records) == 1
    record = records[0]
    assert record["sku"] == "NAV-001"
    assert record["product_name"] == "Dywan Navireo"
    assert record["supplier_name"] == "Dostawca SQL"
    assert record["current_stock"] == 5
    assert record["zd_qty_90d"] == 3
    assert record["sales_14d"] == 20
    assert record["sales_30d"] == 45
    assert record["sales_365d"] == 500
    assert record["last_purchase_price"] == 80.0
    assert record["avg_sale_price_14d"] == 120.0
    assert record["pack_size"] == 1
    assert record["lead_time_days"] == 7
    assert record["supplier_min_order_value"] == 0.0
    assert record["sales_yoy_window"] == 500
    assert record["margin_14d_pct"] == 33.3333
    assert record["margin_365d_pct"] is None
    assert not is_promotion(record)
    assert "pack_size=1" in defaulted


def test_later_receipt_is_not_fulfillment_or_permission_to_reorder() -> None:
    rows = [
        {"SKU": str(product), "TowarId": product, "Sprzedaż 30 dni": 60, "Stan obecny": 1,
         "Ostatnia cena zakupu netto": 10, "Dostawca": "Test"}
        for product in (1, 2, 3)
    ]
    lines = [
        OrderLine("ZD", 1, 1, 2, 1, 5, date(2026, 12, 1), Decimal("3")),
        OrderLine("ZD", 2, 2, 2, 1, 5, date(2026, 12, 7), Decimal("2.5")),
        OrderLine("PZ", 3, 3, 2, 1, 5, date(2026, 12, 9), Decimal("12")),
        OrderLine("ZD", 4, 4, 2, 2, 6, date(2026, 12, 7), Decimal("1")),
        OrderLine("PZ", 5, 5, 2, 2, 6, date(2026, 12, 7), Decimal("2")),
        OrderLine("PZ", 6, 6, 2, 2, 5, date(2026, 12, 9), Decimal("3")),
        OrderLine("PZ", 7, 7, 1, 2, 6, date(2026, 12, 9), Decimal("4")),
    ]
    inventory, _ = ERPRepository.map_navireo_rows(rows, lines)
    candidates, totals = evaluate_inventory(inventory, recently_recommended=lambda _: True)
    assert candidates[0]["zd_qty_90d"] == 5.5
    assert candidates[0]["last_zd_date"] == "2026-12-07"
    assert candidates[0]["later_pz_date"] == "2026-12-09"
    assert not candidates[1]["later_pz_date"]
    assert [r["total_units_qty"] for r in candidates] == [0, 0, 20]
    assert not any(r["RECENTLY_RECOMMENDED"] for r in candidates)
    assert totals["Test"]["order_value"] == 200


@pytest.mark.parametrize("filename", ["query.sql", "orders.sql"])
def test_navireo_queries_are_local_selects(filename: str) -> None:
    query = _read_select(Path(__file__).parents[1] / filename)
    assert query.count("?") == (3 if filename == "query.sql" else 2)


@pytest.mark.parametrize("query", ["SELECT 1; DELETE FROM x", "SELECT * INTO x FROM y", "EXEC anything"])
def test_non_readonly_sql_is_rejected_before_connection(tmp_path: Path, query: str) -> None:
    script = tmp_path / "query.sql"
    script.write_text(query)
    with pytest.raises(ValueError, match="SELECT"):
        ERPRepository(query_path=script).fetch_inventory()


def test_wrong_database_is_rejected_before_connection(monkeypatch) -> None:
    monkeypatch.setattr("pyodbc.connect", lambda *a, **kw: pytest.fail("unexpected SQL connection"))
    with pytest.raises(ValueError, match="DB_NAME"):
        ERPRepository(connection_string="DATABASE={other}", allowed_database="approved", warehouse="WH").fetch_inventory()


def test_missing_source_configuration_is_rejected_before_connection(monkeypatch) -> None:
    monkeypatch.setattr("pyodbc.connect", lambda *a, **kw: pytest.fail("unexpected SQL connection"))
    with pytest.raises(ValueError, match="ERP_ALLOWED_DATABASE"):
        ERPRepository(connection_string="DATABASE={approved}").fetch_inventory()


def test_inventory_uses_only_approved_database_and_bound_warehouse(monkeypatch) -> None:
    class Cursor:
        description = [("TowarId",), ("SKU",)]

        def __init__(self) -> None:
            self.calls = []

        def execute(self, query, *params):
            self.calls.append((query, params))
            return self

        def fetchval(self):
            return "approved"

        def fetchall(self):
            return [(1, "TEST")]

        def __iter__(self):
            return iter([])

        def close(self):
            pass

    class Connection:
        def __init__(self) -> None:
            self.result = Cursor()

        def cursor(self):
            return self.result

        def close(self):
            pass

    connection = Connection()
    monkeypatch.setattr("pyodbc.connect", lambda *a, **kw: connection)
    repository = ERPRepository(
        connection_string="DATABASE={approved}", allowed_database="approved", warehouse="W'H",
    )
    repository.fetch_inventory()
    assert connection.result.calls[1][1] == ("W'H",) * 3
    assert connection.result.calls[2][1] == ("W'H",) * 2
    assert all("W'H" not in query for query, _ in connection.result.calls)


def test_unexpected_active_database_is_rejected(monkeypatch) -> None:
    class Cursor:
        def execute(self, query):
            assert query == "SELECT DB_NAME()"
            return self

        def fetchval(self):
            return "other"

        def close(self):
            pass

    class Connection:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr("pyodbc.connect", lambda *a, **kw: Connection())
    with pytest.raises(ValueError, match="Nieoczekiwana baza"):
        ERPRepository(
            connection_string="DATABASE={approved}", allowed_database="approved", warehouse="WH",
        ).fetch_inventory()


def test_sql_timeout_and_llm_limit_defaults(monkeypatch) -> None:
    monkeypatch.delenv("SQL_CONNECTION_TIMEOUT", raising=False)
    monkeypatch.delenv("SQL_QUERY_TIMEOUT", raising=False)
    monkeypatch.delenv("MAX_LLM_CANDIDATES", raising=False)

    settings = load_settings()

    assert settings.sql_connection_timeout == 60
    assert settings.sql_query_timeout == 60
    assert settings.max_llm_candidates == 100


def test_sql_pass_builds_connection_string_for_dedicated_login(monkeypatch) -> None:
    monkeypatch.setenv("SQL_PASS", "p;ass}word")
    monkeypatch.setenv("DB_SERVER", "db.example")
    monkeypatch.setenv("DB_PORT", "1433")
    monkeypatch.setenv("DB_NAME", "example_db")
    monkeypatch.setenv("DB_DRIVER", "ODBC Driver 18 for SQL Server")
    monkeypatch.setenv("DB_USER", "sa")
    monkeypatch.setenv("SQL_USER", "report_reader")
    monkeypatch.setenv("SQL_ENCRYPT", "no")
    monkeypatch.setenv("SQL_TRUST_SERVER_CERTIFICATE", "no")
    monkeypatch.setenv("SQL_CONNECTION_STRING", "stale connection string")
    monkeypatch.delenv("ERP_CONNECTION_STRING", raising=False)

    connection_string = load_settings().erp_connection_string

    assert "SERVER={db.example,1433}" in connection_string
    assert "DATABASE={example_db}" in connection_string
    assert "UID={report_reader}" in connection_string
    assert "PWD={p;ass}}word}" in connection_string
    assert "Encrypt=no" in connection_string
    assert "TrustServerCertificate=no" in connection_string
    assert "UID={sa}" not in connection_string


def test_freetds_connection_string_uses_explicit_legacy_test_mode(monkeypatch) -> None:
    monkeypatch.setenv("SQL_PASS", "test-password")
    monkeypatch.setenv("DB_SERVER", "db.example")
    monkeypatch.setenv("DB_NAME", "example_db")
    monkeypatch.setenv("SQL_DRIVER", "FreeTDS")
    monkeypatch.setenv("SQL_ENCRYPT", "no")
    monkeypatch.setenv("SQL_USER", "report_reader")
    monkeypatch.delenv("ERP_CONNECTION_STRING", raising=False)

    connection_string = load_settings().erp_connection_string

    assert "DRIVER={FreeTDS}" in connection_string
    assert "TDS_Version=7.4" in connection_string
    assert "Encryption=off" in connection_string
    assert "UID={report_reader}" in connection_string


def test_llm_api_key_uses_openrouter_key_or_only_openrouter_format_fallback(monkeypatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-project-not-for-openrouter")
    assert load_settings().llm_api_key == ""

    monkeypatch.setenv("OPENAI_API_KEY", "sk-or-v1-test-openrouter-token")
    assert load_settings().llm_api_key == "sk-or-v1-test-openrouter-token"

    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-dedicated-token")
    assert load_settings().llm_api_key == "openrouter-dedicated-token"


def test_llm_defaults_and_reasoning_effort_validation(monkeypatch) -> None:
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    assert load_settings().llm_model == "anthropic/claude-sonnet-5.6"
    assert load_settings().llm_reasoning_effort == "low"

    monkeypatch.setenv("LLM_REASONING_EFFORT", "extreme")
    with pytest.raises(ValueError, match="LLM_REASONING_EFFORT"):
        load_settings()
