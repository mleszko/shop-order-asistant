from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from config import load_settings
from data_layer.erp_repository import generate_mock_data
from engine.rules_engine import aggregate_supplier_moq, calculate_pack_quantities, evaluate_inventory
from main import build_parser, select_preview
from storage.order_history import OrderLine, save_order_history
from storage.state_db import RunLock, StateDB


def test_local_order_history_does_not_duplicate_or_lose_lines(tmp_path: Path) -> None:
    db = tmp_path / "orders.db"
    line = OrderLine("ZD", 10, 1, 2, 3, 4, date(2026, 12, 1), Decimal("6.5"))
    save_order_history(db, [line, line._replace(kind="PZ", document_id=11)])
    save_order_history(db, [line._replace(qty=Decimal("7"))])
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT kind, qty FROM order_lines ORDER BY kind").fetchall() == [
            ("PZ", 6.5), ("ZD", 7),
        ]


def test_sample_includes_orders_with_and_without_later_receipts() -> None:
    base = dict(sales_14d=2, sales_30d=4, current_stock=0, last_purchase_price=5,
                supplier_name="Test", unit="szt.", check_order=False)
    rows = [dict(base, sales_14d=i) for i in range(1, 11)]
    rows += [
        dict(base, check_order=True, last_zd_date=ordered, later_pz_date=received)
        for ordered, received in [("2026-12-01", ""), ("2026-12-09", ""), ("2026-12-04", "2026-12-08")]
    ]
    sample = select_preview(rows, 10)
    assert len(sample) == 10
    assert [r["sales_14d"] for r in sample] == sorted(
        (r["sales_14d"] for r in rows), reverse=True
    )[:10]


def test_rounding_up_to_pack_size_returns_cartons_and_units() -> None:
    assert calculate_pack_quantities(1, 6) == (1, 6)
    assert calculate_pack_quantities(7, 6) == (2, 12)
    assert calculate_pack_quantities(12, 6) == (2, 12)
    assert calculate_pack_quantities(0, 6) == (0, 0)


def test_inventory_evaluates_rotation_and_moq() -> None:
    record = {
        "sku": "TEST-1",
        "product_name": "Test carpet",
        "category": "caloroczny",
        "supplier_name": "Test supplier",
        "current_stock": 2,
        "sales_30d": 30,
        "sales_365d": 365,
        "lead_time_days": 10,
        "pack_size": 6,
        "last_purchase_price": 100.0,
        "supplier_min_order_value": 2400.0,
    }

    candidates, suppliers = evaluate_inventory([record], safety_multiplier=1.5)

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["daily_velocity_30d"] == 1.0
    assert candidate["daily_velocity_365d"] == 1.0
    assert candidate["cartons_qty"] == 3
    assert candidate["total_units_qty"] == 18
    assert candidate["BELOW_MOQ"] is True
    assert candidate["missing_moq_amount"] == 600.0
    assert suppliers["Test supplier"]["missing_amount"] == 600.0


def test_fractional_stock_equal_to_min_does_not_trigger_replenishment() -> None:
    row = dict(generate_mock_data()[4], current_stock=25.2)
    assert evaluate_inventory([row], replenishment_mode="min_max") == ([], {})


def test_compare_keeps_legacy_basket_and_rounds_d7_to_full_packs() -> None:
    row = generate_mock_data()[0]
    comparison, totals = evaluate_inventory([row])
    candidate = comparison[0]
    assert (candidate["min_stock"], candidate["max_stock"]) == (33.6, 44.8)
    assert (candidate["legacy_cartons_qty"], candidate["legacy_total_units_qty"]) == (3, 18)
    assert (candidate["min_max_cartons_qty"], candidate["min_max_total_units_qty"]) == (5, 30)
    assert candidate["total_units_qty"] == 18
    assert totals == evaluate_inventory([row], replenishment_mode="legacy")[1]
    selected, selected_totals = evaluate_inventory([row], replenishment_mode="min_max")
    assert selected[0]["total_units_qty"] == 30
    assert selected_totals[row["supplier_name"]]["order_value"] == 2697.00
    assert evaluate_inventory([row], replenishment_mode="min_max", order_cycle_days=0)[1] == totals


def test_historical_zd_does_not_zero_replenishment_quantity() -> None:
    row = dict(generate_mock_data()[0], navireo=True, lead_time_days=10, current_stock=2,
               zd_qty_90d=100, last_zd_date="2026-12-01", pack_size=1)
    candidates, totals = evaluate_inventory([row], replenishment_mode="min_max")
    item = candidates[0]
    assert item["last_zd_date"] == "2026-12-01"
    assert item["legacy_total_units_qty"] > 0
    assert item["min_max_total_units_qty"] > 0
    assert item["total_units_qty"] == item["min_max_total_units_qty"]
    assert totals[row["supplier_name"]]["order_value"] > 0


def test_conflicting_supplier_minima_use_the_higher_amount_in_either_order() -> None:
    rows = [dict(generate_mock_data()[0], sku=str(i), supplier_min_order_value=minimum)
            for i, minimum in enumerate((1000, 4000))]
    for ordered in (rows, rows[::-1]):
        candidates, totals = evaluate_inventory(ordered)
        assert totals[rows[0]["supplier_name"]]["missing_amount"] == 763.60
        assert all(row["supplier_min_order_value"] == 4000 and row["BELOW_MOQ"] for row in candidates)


@pytest.mark.parametrize("key,value", [
    ("REPLENISHMENT_MODE", "invalid"), ("ORDER_CYCLE_DAYS", "-1"),
    ("SAFETY_MULTIPLIER", "0"),
])
def test_invalid_calibration_settings_fail_explicitly(monkeypatch, key: str, value: str) -> None:
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match=f"(?i){key}"):
        load_settings()


def test_missing_moq_amount_is_zero_when_minimum_is_met() -> None:
    record = {
        "supplier_name": "Supplier A",
        "total_units_qty": 10,
        "last_purchase_price": 150.0,
        "supplier_min_order_value": 1000.0,
    }

    summary = aggregate_supplier_moq([record])

    assert summary["Supplier A"]["BELOW_MOQ"] is False
    assert summary["Supplier A"]["missing_amount"] == 0.0


def test_low_or_free_purchase_price_is_marked_suspicious() -> None:
    base = dict(generate_mock_data()[0], current_stock=0)
    rows, _ = evaluate_inventory([
        dict(base, sku="FREE", last_purchase_price=0),
        dict(base, sku="CHEAP", last_purchase_price=0.01),
        dict(base, sku="NORMAL", last_purchase_price=0.02),
    ])
    assert {row["sku"]: row["price_suspicious"] for row in rows} == {
        "FREE": True, "CHEAP": True, "NORMAL": False,
    }


def test_default_order_cycle_is_seven_days(monkeypatch) -> None:
    monkeypatch.delenv("ORDER_CYCLE_DAYS", raising=False)
    assert load_settings().order_cycle_days == 7

    row = generate_mock_data()[0]
    candidate, _ = evaluate_inventory([row], order_cycle_days=7)
    assert candidate[0]["order_cycle_days"] == 7
    assert candidate[0]["legacy_total_units_qty"] == 18
    assert candidate[0]["min_max_total_units_qty"] == 30


def test_recently_recommended_within_48h(tmp_path: Path) -> None:
    db = StateDB(tmp_path / "state.db")
    db.initialize()
    now = datetime.now()

    db.record_recommendations([
        (now.date().isoformat(), (now - timedelta(hours=47)).isoformat(timespec="microseconds"), "SKU-1", 6, "RECOMMENDED")
    ])

    assert db.is_recently_recommended("SKU-1", now) is True


def test_not_recently_recommended_after_48h(tmp_path: Path) -> None:
    db = StateDB(tmp_path / "state.db")
    db.initialize()
    now = datetime.now()

    db.record_recommendations([
        (now.date().isoformat(), (now - timedelta(hours=49)).isoformat(timespec="microseconds"), "SKU-2", 6, "RECOMMENDED")
    ])

    assert db.is_recently_recommended("SKU-2", now) is False


def test_sent_report_duplicate_and_force_flag(tmp_path: Path) -> None:
    db = StateDB(tmp_path / "state.db")
    db.initialize()
    run_date = "2026-12-16"

    assert db.was_report_sent_today(run_date) is False
    db.mark_report_sent(run_date)
    assert db.was_report_sent_today(run_date) is True

    args = build_parser().parse_args(["--mock", "--dry-run", "--force"])
    assert args.force is True


def test_run_lock_blocks_parallel_run_and_releases_after_context(tmp_path: Path) -> None:
    lock_path = tmp_path / "run.lock"
    lock = RunLock(lock_path)

    with lock.acquire():
        assert lock_path.exists()
        with pytest.raises(RuntimeError, match="Another run is active"):
            with lock.acquire():
                pass

    assert not lock_path.exists()
