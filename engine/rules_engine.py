from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from typing import Any, Iterable

import pandas as pd

from config import ReplenishmentMode


def calculate_daily_velocity(record: dict[str, Any]) -> dict[str, float]:
    sales_30d = float(record["sales_30d"])
    sales_365d = float(record["sales_365d"])
    return {
        "daily_velocity_30d": sales_30d / 30.0,
        "daily_velocity_365d": sales_365d / 365.0,
    }


def calculate_pack_quantities(units_needed: int, pack_size: int) -> tuple[int, int]:
    if pack_size < 1:
        raise ValueError("pack_size must be at least 1")
    if units_needed <= 0:
        return 0, 0
    cartons = math.ceil(units_needed / pack_size)
    return cartons, cartons * pack_size


def aggregate_supplier_moq(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, float | bool]]:
    totals: dict[str, float] = defaultdict(float)
    minimums: dict[str, float] = {}

    for record in records:
        supplier = str(record["supplier_name"])
        totals[supplier] += float(record["total_units_qty"] * float(record["last_purchase_price"]))
        minimums[supplier] = max(minimums.get(supplier, 0.0), float(record["supplier_min_order_value"]))

    result: dict[str, dict[str, float | bool]] = {}
    for supplier, total in totals.items():
        minimum = minimums[supplier]
        result[supplier] = {
            "order_value": round(total, 2),
            "minimum_order_value": round(minimum, 2),
            "missing_amount": round(max(0.0, minimum - total), 2),
            "BELOW_MOQ": total < minimum,
        }
    return result


def evaluate_inventory(
    records: Iterable[dict[str, Any]],
    *,
    safety_multiplier: float = 1.5,
    order_cycle_days: int = 14,
    order_grace_days: int = 7,
    replenishment_mode: ReplenishmentMode = "compare",
    as_of: date | None = None,
    recently_recommended: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, float | bool]]]:
    today = as_of or date.today()
    candidates: list[dict[str, Any]] = []
    frame = records if isinstance(records, pd.DataFrame) else pd.DataFrame(list(records))

    for source in frame.to_dict(orient="records"):
        record = dict(source)
        velocities = calculate_daily_velocity(record)
        velocity = max(velocities.values())
        stock = float(record["current_stock"])
        lead = float(record["lead_time_days"])
        # Ignore floating-point noise at the trigger and full-pack boundaries (ERP quantities have 4 decimals).
        min_stock = round(velocity * lead * safety_multiplier, 10)

        if stock >= min_stock:
            continue

        max_stock = round(min_stock + velocity * order_cycle_days, 10)
        check_order = float(record.get("zd_qty_90d", 0)) > 0
        last_zd = record.get("last_zd_date")
        overdue = False
        if check_order and pd.notna(last_zd) and last_zd:
            age = (today - date.fromisoformat(str(last_zd))).days
            overdue = age > lead + order_grace_days

        pack = int(record["pack_size"])
        legacy = calculate_pack_quantities(0 if check_order else math.ceil(round(min_stock - stock, 10)), pack)
        min_max = calculate_pack_quantities(0 if check_order else math.ceil(round(max_stock - stock, 10)), pack)
        cartons, total_units = min_max if replenishment_mode == "min_max" else legacy

        is_recent = False
        if not record.get("navireo") and not check_order and callable(recently_recommended):
            is_recent = bool(recently_recommended(str(record["sku"])))

        record.update(velocities)
        record["planning_velocity"] = velocity
        record["stock_cover_days"] = max(0.0, stock) / velocity if velocity > 0 else None
        record["shortage_before_delivery"] = max(0.0, round(velocity * lead - stock, 10))
        record["order_overdue"] = overdue
        record["min_stock"] = min_stock
        record["max_stock"] = max_stock
        record["safety_stock_threshold"] = round(min_stock, 2)
        record["replenishment_mode"] = replenishment_mode
        record["order_cycle_days"] = order_cycle_days
        record["legacy_cartons_qty"], record["legacy_total_units_qty"] = legacy
        record["min_max_cartons_qty"], record["min_max_total_units_qty"] = min_max
        record["cartons_qty"] = cartons
        record["total_units_qty"] = total_units
        record["check_order"] = check_order
        record["RECENTLY_RECOMMENDED"] = is_recent
        candidates.append(record)

    supplier_summary = aggregate_supplier_moq(candidates)
    for record in candidates:
        supplier = str(record["supplier_name"])
        record["supplier_min_order_value"] = supplier_summary[supplier]["minimum_order_value"]
        record["BELOW_MOQ"] = supplier_summary[supplier]["BELOW_MOQ"]
        record["missing_moq_amount"] = supplier_summary[supplier]["missing_amount"]

    return candidates, supplier_summary
