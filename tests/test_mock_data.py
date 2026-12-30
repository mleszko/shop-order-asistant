from __future__ import annotations

from main import build_parser, main
from data_layer.erp_repository import EXPECTED_COLUMNS, ERPRepository, generate_mock_data


def test_generate_mock_data_returns_25_unique_records() -> None:
    records = generate_mock_data()

    assert len(records) == 25
    assert len({record["sku"] for record in records}) == 25


def test_mock_records_have_expected_columns() -> None:
    records = generate_mock_data()

    for record in records:
        assert set(record) == set(EXPECTED_COLUMNS)
        assert record["pack_size"] >= 1
        assert record["supplier_min_order_value"] > 0


def test_mock_contains_promotions_and_seasonal_categories() -> None:
    records = generate_mock_data()

    promotional = [record for record in records if record["margin_14d_pct"] < record["margin_365d_pct"]]
    seasonal_categories = {record["category"] for record in records}

    assert len(promotional) >= 1
    assert {"caloroczny", "zima", "wiosna_ogrod", "lato_upaly", "wielkanoc"}.issubset(seasonal_categories)


def test_repository_mock_mode_returns_mock_data() -> None:
    repository = ERPRepository(mock=True)

    assert repository.fetch_inventory() == generate_mock_data()


def test_mock_and_dry_run_flags_are_supported(capsys: object, monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert build_parser().parse_args(["--mock", "--dry-run", "--force"])

    assert main(["--mock", "--dry-run", "--force"]) == 0
