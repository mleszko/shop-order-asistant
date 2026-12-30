from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.graph import (
    AnalystOutput,
    StructuredOpenRouterResponder,
    _fallback_analysis,
    run_order_graph,
)
from config import load_settings
from data_layer.erp_repository import ERPRepository, generate_mock_data
from engine.rules_engine import aggregate_supplier_moq, evaluate_inventory
from outputs.html_builder import generate_html_report


MODEL_A = "anthropic/claude-haiku-5.5"
MODEL_B = "anthropic/claude-sonnet-5.6"
REASONING_A = "none"
REASONING_B = "medium"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Porównanie modeli OpenRouter na tym samym wsadzie SKU")
    parser.add_argument("--mock", action="store_true", help="Użyj syntetycznych danych ERP")
    parser.add_argument("--limit", type=int, default=20, help="Maksymalna liczba kandydatów (domyślnie: 20)")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Nie wywołuj API; użyj lokalnego respondera do sprawdzenia raportowania",
    )
    return parser


class OfflineResponder:
    offline = True

    def __init__(
        self,
        model: str,
        candidates: list[dict[str, Any]],
        settings: Any,
    ) -> None:
        self.model_name = model
        self.candidates = candidates
        if model == MODEL_B:
            self.input_rate = settings.llm_sonnet_input_usd_per_million
            self.output_rate = settings.llm_sonnet_output_usd_per_million
        else:
            self.input_rate = settings.llm_fallback_input_usd_per_million
            self.output_rate = settings.llm_fallback_output_usd_per_million

    def invoke(self, prompt: str) -> AnalystOutput:
        return AnalystOutput(
            analyses=[_fallback_analysis(candidate) for candidate in self.candidates]
        )


def collect_candidates(mock: bool, limit: int) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    settings = load_settings()
    if mock:
        inventory = generate_mock_data()
    else:
        repository = ERPRepository(
            connection_string=settings.erp_connection_string,
            allowed_database=settings.erp_allowed_database,
            warehouse=settings.erp_warehouse,
            connection_timeout=settings.sql_connection_timeout,
            query_timeout=settings.sql_query_timeout,
        )
        inventory = repository.fetch_inventory()

    candidates, _ = evaluate_inventory(
        inventory,
        safety_multiplier=settings.safety_multiplier,
        order_cycle_days=settings.order_cycle_days,
        order_grace_days=settings.order_grace_days,
        replenishment_mode=settings.replenishment_mode,
        recently_recommended=(lambda sku: sku == "DYW-001") if mock else None,
    )
    candidates = candidates[:limit]
    return candidates, aggregate_supplier_moq(candidates)


def _write_model_html(
    output_dir: Path,
    filename: str,
    candidates: list[dict[str, Any]],
    result: dict[str, Any],
) -> Path:
    with tempfile.TemporaryDirectory(prefix="model-report-") as temp_dir:
        temp_path, _ = generate_html_report(
            candidates,
            result.get("analyses", []),
            result.get("supplier_summary", {}),
            output_dir=temp_dir,
            report_date=date.today(),
        )
        destination = output_dir / filename
        destination.write_text(temp_path.read_text(encoding="utf-8"), encoding="utf-8")
    return destination


def _analysis_map(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["sku"]): item for item in result.get("analyses", [])}


def _comparison_report(
    candidates: list[dict[str, Any]],
    result_a: dict[str, Any],
    result_b: dict[str, Any],
    *,
    offline: bool,
) -> str:
    usage_a = result_a.get("llm_usage", {})
    usage_b = result_b.get("llm_usage", {})
    analyses_a = _analysis_map(result_a)
    analyses_b = _analysis_map(result_b)

    differing = [
        candidate
        for candidate in candidates
        if (
            analyses_a.get(str(candidate["sku"]), {}).get("adjusted_cartons_qty")
            != analyses_b.get(str(candidate["sku"]), {}).get("adjusted_cartons_qty")
            or analyses_a.get(str(candidate["sku"]), {}).get("priority")
            != analyses_b.get(str(candidate["sku"]), {}).get("priority")
        )
    ]

    def metrics_row(model: str, usage: dict[str, Any]) -> str:
        cost = float(usage.get("cost_usd", 0))
        return (
            f"| `{model}` | {float(usage.get('response_seconds', 0)):.2f} | "
            f"{int(usage.get('calls', 0))} | {int(usage.get('prompt_tokens', 0))} / "
            f"{int(usage.get('completion_tokens', 0))} / {int(usage.get('reasoning_tokens', 0))} | "
            f"${cost:.6f} ({usage.get('cost_source', 'brak')}) | ${cost * 30:.6f} |"
        )

    report = [
        "# Porównanie modeli — PO Assistant",
        "",
        f"- Data: {date.today().isoformat()}",
        f"- Wspólny wsad kandydatów: {len(candidates)}",
        f"- Różniące się pozycje (kartony lub priorytet): {len(differing)}",
        "- Ekstrapolacja miesięczna: koszt jednego przebiegu × 30 (1 przebieg dziennie).",
        f"- Tryb: {'offline responder (bez wywołań modeli)' if offline else 'OpenRouter API'}.",
        "",
        "| Model | Czas [s] | Wywołania LLM (łącznie z retry) | Tokeny in / out / reasoning | Koszt przebiegu | 30 dni |",
        "|---|---:|---:|---:|---:|---:|",
        metrics_row(MODEL_A, usage_a),
        metrics_row(MODEL_B, usage_b),
        "",
        "## Przykładowe pozycje",
        "",
    ]

    candidate_by_sku = {str(item["sku"]): item for item in candidates}
    ranked_skus = sorted(
        candidate_by_sku,
        key=lambda sku: (
            sku not in {str(item["sku"]) for item in differing},
            not (
                candidate_by_sku[sku].get("margin_365d_pct") is not None
                and float(candidate_by_sku[sku]["margin_365d_pct"])
                - float(candidate_by_sku[sku].get("margin_14d_pct", 0))
                >= 10
            ),
            not bool(candidate_by_sku[sku].get("RECENTLY_RECOMMENDED")),
            str(candidate_by_sku[sku].get("category"))
            not in {"zima", "wiosna_ogrod", "lato_upaly", "wielkanoc"},
        ),
    )

    for sku in ranked_skus[:5]:
        candidate = candidate_by_sku[sku]
        annual_margin = candidate.get("margin_365d_pct")
        annual_text = "brak danych" if annual_margin is None else f"{annual_margin}%"
        analysis_a = analyses_a.get(sku, {})
        analysis_b = analyses_b.get(sku, {})
        report.extend(
            (
                f"### {sku} — {candidate.get('product_name', '')}",
                f"- Kategoria: `{candidate.get('category')}`; marża 14d/365d: "
                f"{candidate.get('margin_14d_pct')}% / {annual_text}; "
                f"`RECENTLY_RECOMMENDED={bool(candidate.get('RECENTLY_RECOMMENDED'))}`.",
                f"- Haiku: **{analysis_a.get('adjusted_cartons_qty', 0)} kart.**, "
                f"`{analysis_a.get('priority', 'brak')}` — "
                f"{analysis_a.get('rationale_short', analysis_a.get('rationale', ''))}",
                f"- Sonnet: **{analysis_b.get('adjusted_cartons_qty', 0)} kart.**, "
                f"`{analysis_b.get('priority', 'brak')}` — "
                f"{analysis_b.get('rationale_short', analysis_b.get('rationale', ''))}",
                "",
            )
        )

    return "\n".join(report)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.limit < 1:
        build_parser().error("--limit musi być większe od zera")

    settings = load_settings()
    if not settings.llm_api_key and not args.offline:
        raise RuntimeError("Ustaw OPENROUTER_API_KEY w .env, aby uruchomić porównanie modeli.")

    candidates, supplier_summary = collect_candidates(args.mock, args.limit)
    if not candidates:
        raise RuntimeError("Brak kandydatów do porównania.")

    if args.offline:
        responder_a = OfflineResponder(MODEL_A, candidates, settings)
        responder_b = OfflineResponder(MODEL_B, candidates, settings)
    else:
        responder_a = StructuredOpenRouterResponder(
            model=MODEL_A,
            reasoning_effort=REASONING_A,
            settings=settings,
        )
        responder_b = StructuredOpenRouterResponder(
            model=MODEL_B,
            reasoning_effort=REASONING_B,
            settings=settings,
        )
    result_a = run_order_graph(candidates, supplier_summary, llm_client=responder_a)
    result_b = run_order_graph(candidates, supplier_summary, llm_client=responder_b)

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)
    html_a = _write_model_html(
        output_dir,
        "compare_haiku-5.5.html",
        candidates,
        result_a,
    )
    html_b = _write_model_html(
        output_dir,
        "compare_sonnet-5.6.html",
        candidates,
        result_b,
    )
    report = _comparison_report(
        candidates,
        result_a,
        result_b,
        offline=args.offline,
    )
    report_path = output_dir / "compare_report.md"
    report_path.write_text(report, encoding="utf-8")
    print(report)
    print(f"\nRaporty HTML: {html_a}, {html_b}\nRaport Markdown: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
