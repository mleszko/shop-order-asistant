from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from agents.graph import (
    AnalystOutput,
    PositionAnalysis,
    _easter_sunday,
    _polish_date_context,
    analyst_agent_node,
    parse_usage_metrics,
    run_order_graph,
    verifier_loop_node,
)


class MockLLM:
    def __init__(self, cartons: int = 3) -> None:
        self.cartons = cartons
        self.prompt: object | None = None

    def invoke(self, prompt: object) -> AnalystOutput:
        self.prompt = prompt
        prompt_text = "\n".join(
            str(getattr(message, "content", message))
            for message in prompt
        )
        rows = [json.loads(line) for line in prompt_text.splitlines() if line.startswith("{")]
        sku = str(rows[0].get("sku", rows[0].get("kod pozycji (tylko do wyniku)"))) if rows else "TEST-1"
        return AnalystOutput(analyses=[
            PositionAnalysis(
                sku=sku,
                adjusted_cartons_qty=self.cartons,
                priority="STANDARD",
                rationale_short="Proponuję uzupełnić zamówienie.",
                rationale_detailed=(
                    "Zapas jest niski względem czasu dostawy. "
                    "Proponuję uzupełnić zamówienie i sprawdzić minimum dostawcy."
                ),
            )
        ])


def base_candidate(**overrides: object) -> dict[str, object]:
    candidate: dict[str, object] = {
        "sku": "TEST-1",
        "product_name": "Testowy dywan",
        "category": "caloroczny",
        "supplier_name": "Dostawca Test",
        "current_stock": 2,
        "sales_14d": 30,
        "sales_30d": 30,
        "sales_365d": 365,
        "sales_yoy_window": 350,
        "last_purchase_price": 100.0,
        "margin_14d_pct": 28.0,
        "margin_365d_pct": 30.0,
        "pack_size": 6,
        "lead_time_days": 10,
        "cartons_qty": 3,
        "total_units_qty": 18,
        "supplier_min_order_value": 500.0,
        "RECENTLY_RECOMMENDED": False,
    }
    candidate.update(overrides)
    return candidate


def test_fallback_detects_promotional_margin_drop(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    candidate = base_candidate(sku="PROMO-1", margin_14d_pct=4.0, margin_365d_pct=28.0)

    state = run_order_graph([candidate], {})
    analysis = state["analyses"][0]

    assert analysis["adjusted_cartons_qty"] == 0
    assert analysis["adjusted_units_qty"] == 0
    assert analysis["priority"] == "WSTRZYMAJ_PROMOCJA"
    assert "promoc" in analysis["rationale_short"].lower()
    assert analysis["rationale"] == analysis["rationale_short"]
    assert len(analysis["rationale_short"].split()) <= 15
    assert 2 <= analysis["rationale_detailed"].count(".") <= 4


def test_mocked_llm_correction_remains_full_cartons() -> None:
    candidate = base_candidate(sku="TEST-1", margin_14d_pct=28.0, margin_365d_pct=30.0)

    state = run_order_graph([candidate], {}, llm_client=MockLLM(cartons=2))
    analysis = state["analyses"][0]

    assert analysis["adjusted_cartons_qty"] == 2
    assert analysis["adjusted_units_qty"] == 12


def test_verifier_retry_loop_is_limited_to_one(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    candidate = base_candidate(sku="PROMO-1", margin_14d_pct=4.0, margin_365d_pct=28.0, cartons_qty=5)

    state = run_order_graph([candidate], {}, llm_client=MockLLM(cartons=5))

    assert state["retry_count"] == 1
    assert state["llm_usage"]["calls"] == 2
    assert state["analyses"][0]["adjusted_cartons_qty"] == 0
    assert any("wstrzymanie zamówienia" in note for note in state["critique_notes"])


def test_fallback_without_api_key_does_not_require_authorization(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    candidate = base_candidate(RECENTLY_RECOMMENDED=True)

    state = run_order_graph([candidate], {})

    assert state["analyses"][0]["priority"] == "SPRAWDZ_W_DRODZE"
    assert "ostatnich 48 godzin" in state["analyses"][0]["rationale_detailed"].lower()
    assert state["analyses"][0]["rationale_short"]
    assert state["analyses"][0]["rationale"] == state["analyses"][0]["rationale_short"]


def test_analyst_accepts_mocked_structured_output() -> None:
    candidate = base_candidate()
    responder = MockLLM(cartons=2)

    result = analyst_agent_node({
        "candidates": [candidate],
        "retry_count": 0,
        "critique_notes": [],
    }, responder)

    assert result["analyses"][0]["adjusted_cartons_qty"] == 2
    assert result["analyses"][0]["adjusted_units_qty"] == 12
    messages = responder.prompt
    assert isinstance(messages, list)
    assert messages[0].type == "system"
    assert "pora roku:" in messages[0].content
    assert "Najbliższa Wielkanoc:" in messages[0].content


def test_navireo_llm_explains_but_cannot_change_quantity_or_priority() -> None:
    class Responder(MockLLM):
        def invoke(self, prompt):
            output = super().invoke(prompt)
            output.analyses[0].sku = "1"
            output.analyses[0].adjusted_cartons_qty = 0
            return output

    responder = Responder()
    candidate = base_candidate(
        navireo=True,
        cartons_qty=3,
        total_units_qty=18,
        pack_size=6,
        shortage_before_delivery=4,
        stock_cover_days=5.0,
        last_zd_date="2026-12-10",
        zd_qty_90d=900,
    )
    result = run_order_graph([candidate], {}, llm_client=responder)
    analysis = result["analyses"][0]

    assert analysis["adjusted_cartons_qty"] == 3
    assert analysis["adjusted_units_qty"] == 18
    assert analysis["priority"] == "PILNE"
    assert analysis["rationale_short"] == "Proponuję uzupełnić zamówienie."
    assert result["llm_usage"]["calls"] == 1
    assert "Dostawca Test" not in "".join(message.content for message in responder.prompt)

    forged = verifier_loop_node({
        "candidates": [candidate],
        "analyses": [{
            "sku": candidate["sku"],
            "adjusted_cartons_qty": 0,
            "priority": "WSTRZYMAJ",
        }],
    })
    assert forged["analyses"][0]["adjusted_cartons_qty"] == 3
    assert forged["analyses"][0]["priority"] == "PILNE"


@pytest.mark.parametrize("navireo", [True, False])
def test_llm_receives_product_name_without_separate_erp_identifiers(navireo: bool) -> None:
    responder = MockLLM()
    candidate = base_candidate(
        navireo=navireo,
        sku="SECRET-SKU-492",
        product_name="Choinka świąteczna MarkaSekretna 190 cm",
        supplier_name="Tajny Dostawca",
        unit="Sekretna Jednostka",
    )
    run_order_graph([candidate], {}, llm_client=responder)

    prompt = "\n".join(message.content for message in responder.prompt)
    assert "Choinka świąteczna MarkaSekretna 190 cm" in prompt
    assert "100.0" in prompt
    for secret in ("SECRET-SKU-492", "Tajny Dostawca", "Sekretna Jednostka"):
        assert secret not in prompt


@pytest.mark.parametrize("navireo", [True, False])
def test_previously_unrecognized_product_is_sent_to_llm(navireo: bool) -> None:
    responder = MockLLM(cartons=2)
    unknown = base_candidate(
        navireo=navireo, sku="UNKNOWN", product_name="MarkaSekretna XZ-123",
    )
    known = base_candidate(
        navireo=navireo, sku="KNOWN", product_name="Dywan inna marka",
    )
    result = run_order_graph([unknown, known], {}, llm_client=responder)

    assert [item["sku"] for item in result["analyses"]] == ["UNKNOWN", "KNOWN"]
    assert result["analyses"][0]["adjusted_cartons_qty"] == (3 if navireo else 2)
    prompt = "\n".join(message.content for message in responder.prompt)
    assert "MarkaSekretna XZ-123" in prompt
    assert "UNKNOWN" not in prompt
    assert "dywan" in prompt.lower()


def test_navireo_batches_keep_anonymous_numbers_mapped_to_original_products() -> None:
    class BatchResponder:
        def __init__(self) -> None:
            self.prompts: list[str] = []

        def invoke(self, prompt):
            text = "\n".join(message.content for message in prompt)
            self.prompts.append(text)
            rows = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
            return AnalystOutput(analyses=[
                PositionAnalysis(
                    sku=row["sku"], adjusted_cartons_qty=0, priority="STANDARD",
                    rationale_short=f"Proponuję uzupełnić pozycję numer {row['sku']}.",
                    rationale_detailed="Zapas jest niski. Sprawdź termin dostawy.",
                )
                for row in rows
            ])

    responder = BatchResponder()
    candidates = [
        base_candidate(
            navireo=True, sku=f"SKU-{number}", product_name="Nieznany" if number == 12 else "Dywan",
        )
        for number in range(27)
    ]
    result = run_order_graph(candidates, {}, llm_client=responder)

    assert len(responder.prompts) == 2
    assert result["llm_usage"]["calls"] == 2
    assert result["analyses"][11]["rationale_short"].endswith("numer 12.")
    assert result["analyses"][12]["rationale_short"].endswith("numer 13.")
    assert result["analyses"][24]["rationale_short"].endswith("numer 25.")
    assert result["analyses"][25]["rationale_short"].endswith("numer 1.")
    assert result["analyses"][26]["rationale_short"].endswith("numer 2.")
    assert all("SKU-" not in text for text in responder.prompts)
    assert "Nieznany" in responder.prompts[0]


def test_polish_date_context_includes_easter_and_season() -> None:
    now = datetime(2026, 12, 29, 11, 0, tzinfo=ZoneInfo("Europe/Warsaw"))

    context = _polish_date_context(now)

    assert "2026-12-29" in context
    assert "29 grudnia 2026" in context
    assert "pora roku: zima" in context
    assert "2027-03-28" in context
    assert _easter_sunday(2027).isoformat() == "2027-03-28"


@pytest.mark.parametrize(
    "rationale",
    [
        "Wstrzymano promocję, więc nie zamawiamy.",
        "Skorygowano do zera.",
        "Pozycja ma niski stan względem YoY.",
        "Wartość poniżej MOQ.",
    ],
)
def test_explanation_schema_rejects_completed_actions_and_technical_jargon(rationale: str) -> None:
    with pytest.raises(ValueError):
        PositionAnalysis(
            sku="TEST-1",
            adjusted_cartons_qty=0,
            priority="STANDARD",
            rationale_short=rationale,
            rationale_detailed="Zapas wystarczy na kilka dni. "
            "Proponuję sprawdzić dostawę przed kolejnym zamówieniem.",
        )


def test_fallback_reasoning_is_advisory_and_has_both_levels(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    state = run_order_graph(
        [base_candidate(sku="PROMO-1", margin_14d_pct=4, margin_365d_pct=28)],
        {},
    )
    analysis = state["analyses"][0]

    assert analysis["rationale_short"].startswith("Proponuję")
    assert "wstrzymać zamówienie" in analysis["rationale_short"]
    assert "wstrzymano promocję" not in analysis["rationale_detailed"].lower()
    assert 2 <= len(
        [sentence for sentence in analysis["rationale_detailed"].split(".") if sentence.strip()]
    ) <= 4
    assert analysis["rationale"] == analysis["rationale_short"]


def test_parse_openrouter_tokens_reasoning_cost_and_duration() -> None:
    response = {
        "raw": {
            "response_metadata": {
                "model_name": "anthropic/claude-haiku-5.5",
                "token_usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 45,
                    "completion_tokens_details": {"reasoning_tokens": 9},
                    "cost": 0.000123,
                },
            }
        }
    }

    usage = parse_usage_metrics(
        response,
        model_name="fallback-model",
        response_seconds=1.23456,
    )

    assert usage == {
        "model": "anthropic/claude-haiku-5.5",
        "calls": 1,
        "prompt_tokens": 120,
        "completion_tokens": 45,
        "reasoning_tokens": 9,
        "response_seconds": 1.235,
        "cost_usd": 0.000123,
        "cost_source": "API",
        "token_source": "API",
    }
