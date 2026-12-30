from __future__ import annotations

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
        sku = next((value for value in ("PROMO-1", "TEST-1") if value in prompt_text), "TEST-1")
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


def test_navireo_groups_anonymous_cases_and_keeps_zd_out_of_llm_and_basket() -> None:
    class Advisor:
        def invoke(self, prompt):
            content = prompt[1].content
            assert content.count("C1 |") == 1 and "C2" not in content
            assert "tekstylia domowe" in content and "sprzedaż przyspiesza" in content
            assert not any(text in content for text in ("Dostawca", "SECRET", "9999", "2026", "bombka"))
            return AnalystOutput(analyses=[PositionAnalysis(
                sku="C1", priority="PILNE", adjusted_cartons_qty=1,
                rationale_short="Proponuję zakup, bo rośnie popyt.",
                rationale_detailed="Sprzedaż rośnie. Zapas może się szybko wyczerpać.",
            )])

    first = base_candidate(navireo=True, product_name="Dywan SECRET", sku="SECRET1", last_purchase_price=9999)
    second = dict(first, sku="SECRET2", cartons_qty=5)
    review = dict(first, sku="SECRET3", product_name="bombka", check_order=True, zd_qty_90d=1,
                  later_pz_date="2026-12-12", cartons_qty=0)
    result = run_order_graph([first, second, review], {}, llm_client=Advisor())
    assert [a["adjusted_cartons_qty"] for a in result["analyses"]] == [3, 5, 0]
    assert result["analyses"][2]["priority"] == "SPRAWDZ_W_DRODZE"
    assert result["llm_usage"]["calls"] == 1
    forced = verifier_loop_node({
        "candidates": [review], "analyses": [{"sku": "SECRET3", "adjusted_cartons_qty": 7}]
    })
    assert forced["analyses"][0]["adjusted_units_qty"] == 0
    assert forced["supplier_summary"]["Dostawca Test"]["order_value"] == 0


def test_missing_navireo_advice_cannot_silently_become_a_purchase() -> None:
    with pytest.raises(ValueError, match="jednej oceny"):
        run_order_graph([base_candidate(navireo=True)], {}, llm_client=MockLLM())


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
