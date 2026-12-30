from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from config import load_settings
from data_layer.erp_repository import ERPRepository
from engine.rules_engine import aggregate_supplier_moq, evaluate_inventory
from agents.graph import run_order_graph
from storage.state_db import RunLock, StateDB
from storage.order_history import save_order_history
from outputs.html_builder import generate_html_report
from outputs.notifier import generate_excel_report, send_smtp_summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PO Assistant")
    parser.add_argument("--mock", action="store_true", help="Use synthetic ERP data")
    parser.add_argument("--dry-run", action="store_true", help="Do not record recommendations or send mail")
    parser.add_argument("--save-order-history", action="store_true", help="Save ZD/PZ locally, even in a dry run")
    parser.add_argument("--preview", action="store_true", help="Local sample with and without prior orders")
    parser.add_argument("--force", action="store_true", help="Override duplicate-send protection")
    parser.add_argument("--warehouse", help="Warehouse/store symbol (defaults to ERP_WAREHOUSE)")
    parser.add_argument("--supplier", help="Restrict the report to one exact supplier name")
    parser.add_argument("--model", help="Override the configured OpenRouter model")
    parser.add_argument(
        "--reasoning-effort",
        choices=("none", "low", "medium", "high"),
        help="Override OpenRouter reasoning effort",
    )
    return parser


def select_preview(candidates: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Select a bounded preview without treating historical orders as open quantities."""
    eligible = [
        r for r in candidates
        if r["sales_14d"] > 0 and r["sales_30d"] > 0 and r["current_stock"] >= 0
        and r["last_purchase_price"] > 0 and r["supplier_name"] != "Nieznany dostawca"
        and r["unit"].strip(". ").casefold() == "szt"
    ]
    eligible.sort(key=lambda r: (r["sales_14d"], r["sales_30d"]), reverse=True)
    return eligible[: min(limit, 100)]


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.save_order_history and args.mock:
        parser.error("--save-order-history wymaga odczytu ERP")
    if args.preview and (args.mock or not args.dry_run):
        parser.error("--preview wymaga --dry-run i odczytu ERP")
    settings = load_settings()
    warehouse = args.warehouse.strip() if args.warehouse else settings.erp_warehouse
    if not args.mock and not warehouse:
        parser.error("Podaj --warehouse albo skonfiguruj ERP_WAREHOUSE")
    report_warehouse = warehouse or "mock"
    lock = RunLock(Path("data/run.lock"))

    try:
        with lock.acquire():
            temporary_directory = tempfile.TemporaryDirectory() if args.dry_run else None
            try:
                if temporary_directory is not None:
                    state_db = StateDB(Path(temporary_directory.name) / "state.db")
                else:
                    state_db = StateDB(Path("data/state.db"))
                state_db.initialize()

                if not args.force and state_db.was_report_sent_today():
                    print(json.dumps({"status": "BLOCKED_DUPLICATE", "message": "Raport dla bieżącego dnia został już wysłany. Użyj --force."}, ensure_ascii=False))
                    return 0

                repository = ERPRepository(
                    mock=args.mock,
                    connection_string=settings.erp_connection_string,
                    allowed_database=settings.erp_allowed_database,
                    connection_timeout=settings.sql_connection_timeout,
                    query_timeout=settings.sql_query_timeout,
                    warehouse=warehouse,
                )
                inventory = repository.fetch_inventory()
                if args.supplier:
                    selected_supplier = args.supplier.strip().casefold()
                    inventory = [
                        row for row in inventory
                        if str(row.get("supplier_name", "")).strip().casefold() == selected_supplier
                    ]
                    if not inventory:
                        raise ValueError("Brak towarów dla wskazanego dostawcy")
                if args.save_order_history:
                    save_order_history(Path("data/orders.db"), repository.order_lines)
                candidates, _ = evaluate_inventory(
                    inventory,
                    safety_multiplier=settings.safety_multiplier,
                    order_cycle_days=settings.order_cycle_days,
                    replenishment_mode=settings.replenishment_mode,
                    recently_recommended=state_db.is_recently_recommended if args.mock else None,
                )
                preview = args.preview or len(candidates) > settings.max_llm_candidates
                output_dir = Path("output")
                if args.preview:
                    candidates = select_preview(candidates, settings.max_llm_candidates)
                    if not candidates:
                        raise ValueError("Brak pozycji spełniających warunki próbki")
                    output_dir /= "preview"
                else:
                    candidates = candidates[: settings.max_llm_candidates]
                supplier_summary = aggregate_supplier_moq(candidates)
                graph_state = run_order_graph(
                    candidates,
                    supplier_summary,
                    model=args.model,
                    reasoning_effort=args.reasoning_effort,
                )
                adjusted_summary = graph_state.get("supplier_summary", supplier_summary)
                html_path, report_rows = generate_html_report(
                    candidates,
                    graph_state.get("analyses", []),
                    adjusted_summary,
                    output_dir=output_dir,
                    preview=preview,
                    warehouse=report_warehouse,
                )
                xlsx_path = generate_excel_report(
                    report_rows,
                    adjusted_summary,
                    output_dir=output_dir,
                    preview=preview,
                    warehouse=report_warehouse,
                )

                if not args.dry_run:
                    now = datetime.now()
                    analyses_by_sku = {
                        str(analysis["sku"]): analysis
                        for analysis in graph_state.get("analyses", [])
                    }
                    state_db.record_recommendations([
                        (
                            now.date().isoformat(),
                            now.isoformat(timespec="microseconds"),
                            str(record["sku"]),
                            int(analyses_by_sku.get(str(record["sku"]), {}).get("adjusted_units_qty", record["total_units_qty"])),
                            "RECOMMENDED",
                        )
                        for record in candidates
                    ])
                    send_smtp_summary(settings, html_path, xlsx_path)
                    state_db.mark_report_sent(now.date().isoformat())

                print(json.dumps(
                    {
                        "mode": "mock" if args.mock else "erp",
                        "dry_run": args.dry_run,
                        "force": args.force,
                        "warehouse": report_warehouse,
                        "supplier_filter": args.supplier,
                        "inventory_records": len(inventory),
                        "candidates": candidates,
                        "supplier_summary": adjusted_summary,
                        "analyses": graph_state.get("analyses", []),
                        "html_path": str(html_path),
                        "xlsx_path": str(xlsx_path),
                        "critique_notes": graph_state.get("critique_notes", []),
                        "retry_count": graph_state.get("retry_count", 0),
                        "llm_usage": graph_state.get("llm_usage", {}),
                    },
                    ensure_ascii=False,
                    indent=2,
                ))
                usage = graph_state.get("llm_usage", {})
                print(
                    "LLM: model={model}, wywołania={calls}, tokeny in/out/reasoning="
                    "{prompt_tokens}/{completion_tokens}/{reasoning_tokens}, czas={response_seconds}s, "
                    "koszt=${cost_usd:.6f} ({cost_source})".format(
                        model=usage.get("model", settings.llm_model),
                        calls=usage.get("calls", 0),
                        prompt_tokens=usage.get("prompt_tokens", 0),
                        completion_tokens=usage.get("completion_tokens", 0),
                        reasoning_tokens=usage.get("reasoning_tokens", 0),
                        response_seconds=usage.get("response_seconds", 0),
                        cost_usd=usage.get("cost_usd", 0),
                        cost_source=usage.get("cost_source", "brak"),
                    ),
                    file=sys.stderr,
                )
                return 0
            finally:
                if temporary_directory is not None:
                    temporary_directory.cleanup()
    except RuntimeError as exc:
        print(json.dumps({"status": "LOCKED", "message": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
