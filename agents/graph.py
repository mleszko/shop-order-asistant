from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Literal, Protocol, TypedDict
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

from config import Settings, load_settings
from engine.rules_engine import aggregate_supplier_moq

try:
    from langgraph.graph import END, StateGraph
except ImportError as exc:
    raise RuntimeError("LangGraph is required; install requirements.txt") from exc


Priority = Literal["PILNE", "STANDARD", "WSTRZYMAJ_PROMOCJA", "SPRAWDZ_W_DRODZE", "WSTRZYMAJ"]

POLISH_MONTHS = (
    "",
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
)
FORBIDDEN_EXPLANATION_TERMS = (
    "yoy",
    "p.p.",
    "sku",
    "moq",
    "recently_recommended",
    "wstrzymano promocję",
    "wstrzymanie promocji",
    "wstrzymać promocję",
    "wstrzymano",
    "wstrzymana promocja",
    "wstrzymano zamówienie",
    "skorygowano",
    "skorygowana",
    "skorygowaliśmy",
    "zablokowano",
    "zablokowana",
    "korekta krytyka",
    "wyłączono promocję",
    "wyłączono",
    "wyłączenie promocji",
    "wyłączyć promocję",
    "wyłączona promocja",
    "zamówiono",
    "wysłano",
    "anulowano",
    "zrealizowano",
)


def _easter_sunday(year: int) -> date:
    """Return Easter Sunday using the Gregorian computus."""

    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _next_easter_sunday(today: date) -> date:
    easter = _easter_sunday(today.year)
    return easter if easter >= today else _easter_sunday(today.year + 1)


def _polish_date_context(now: datetime | None = None) -> str:
    local_now = now or datetime.now(ZoneInfo("Europe/Warsaw"))
    if local_now.tzinfo is not None:
        local_now = local_now.astimezone(ZoneInfo("Europe/Warsaw"))
    today = local_now.date()
    next_easter = _next_easter_sunday(today)
    season = {
        12: "zima",
        1: "zima",
        2: "zima",
        3: "wiosna",
        4: "wiosna",
        5: "wiosna",
        6: "lato",
        7: "lato",
        8: "lato",
        9: "jesień",
        10: "jesień",
        11: "jesień",
    }[today.month]
    return (
        f"Dzisiejsza data w Polsce: {today.isoformat()} "
        f"({today.day} {POLISH_MONTHS[today.month]} {today.year}), pora roku: {season}. "
        f"Najbliższa Wielkanoc: {next_easter.isoformat()} "
        f"({next_easter.day} {POLISH_MONTHS[next_easter.month]} {next_easter.year})."
    )


def _validate_explanation(text: str, *, field_name: str) -> str:
    lowered = text.casefold()
    for term in FORBIDDEN_EXPLANATION_TERMS:
        if term.casefold() in {"yoy", "p.p.", "sku", "moq", "recently_recommended"}:
            forbidden = re.search(
                rf"(?<!\w){re.escape(term)}(?!\w)",
                text,
                flags=re.IGNORECASE,
            )
        else:
            forbidden = term.casefold() in lowered
        if forbidden:
            raise ValueError(f"{field_name} zawiera niedozwolone sformułowanie: {term}")
    return text


class PositionAnalysis(BaseModel):
    sku: str
    adjusted_cartons_qty: int = Field(ge=0)
    priority: Priority
    rationale_short: str = Field(
        min_length=1,
        max_length=200,
        description="Jedno krótkie zdanie po polsku, maksymalnie 15 słów.",
    )
    rationale_detailed: str = Field(
        min_length=1,
        max_length=900,
        description="Dwa do czterech naturalnych zdań po polsku z pełnym uzasadnieniem.",
    )

    @field_validator("rationale_short")
    @classmethod
    def validate_short_rationale(cls, value: str) -> str:
        _validate_explanation(value, field_name="rationale_short")
        words = re.findall(r"\b[\w-]+\b", value, flags=re.UNICODE)
        if len(words) > 15:
            raise ValueError("rationale_short może zawierać najwyżej 15 słów")
        if len(re.findall(r"[.!?](?:\s|$)", value.strip())) > 1:
            raise ValueError("rationale_short musi być jednym zdaniem")
        return value

    @field_validator("rationale_detailed")
    @classmethod
    def validate_detailed_rationale(cls, value: str) -> str:
        _validate_explanation(value, field_name="rationale_detailed")
        sentence_count = len(re.findall(r"[.!?](?:\s|$)", value.strip()))
        if not 2 <= sentence_count <= 4:
            raise ValueError("rationale_detailed musi zawierać od 2 do 4 zdań")
        return value


class AnalystOutput(BaseModel):
    analyses: list[PositionAnalysis]


class OrderGraphState(TypedDict, total=False):
    candidates: list[dict[str, Any]]
    supplier_summary: dict[str, dict[str, float | bool]]
    analyses: list[dict[str, Any]]
    retry_count: int
    critique_notes: list[str]
    needs_retry: bool
    llm_calls: list[dict[str, Any]]
    llm_usage: dict[str, Any]


class LLMResponder(Protocol):
    def invoke(self, prompt: Any) -> Any:
        ...


@dataclass
class LLMCallResult:
    parsed: AnalystOutput
    raw_response: Any


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "model_dump"):
        dumped = value.model_dump()
        if isinstance(dumped, Mapping):
            return dumped
    return {}


def _first_value(mappings: Iterable[Mapping[str, Any]], *keys: str) -> Any:
    for mapping in mappings:
        for key in keys:
            if mapping.get(key) is not None:
                return mapping[key]
    return None


def parse_usage_metrics(
    response: Any,
    *,
    model_name: str,
    response_seconds: float,
    prompt_text: str = "",
    completion_text: str = "",
    input_usd_per_million: float = 0.10,
    output_usd_per_million: float = 0.50,
) -> dict[str, Any]:
    """Normalize OpenRouter/LangChain usage metadata and estimate missing cost."""

    envelope = _as_mapping(response)
    raw = envelope.get("raw", response)
    raw_mapping = _as_mapping(raw)
    response_metadata = _as_mapping(
        raw_mapping.get("response_metadata", getattr(raw, "response_metadata", {}))
    )
    usage_metadata = _as_mapping(
        raw_mapping.get("usage_metadata", getattr(raw, "usage_metadata", {}))
    )
    raw_usage = _as_mapping(
        envelope.get("usage")
        or raw_mapping.get("usage")
        or response_metadata.get("usage")
        or response_metadata.get("token_usage")
        or _as_mapping(
            raw_mapping.get("additional_kwargs", getattr(raw, "additional_kwargs", {}))
        ).get("usage")
    )

    completion_details = _as_mapping(
        raw_usage.get("completion_tokens_details")
        or raw_usage.get("output_tokens_details")
        or usage_metadata.get("output_token_details")
    )

    prompt_value = _first_value(
        (raw_usage, usage_metadata), "prompt_tokens", "input_tokens"
    )
    completion_value = _first_value(
        (raw_usage, usage_metadata), "completion_tokens", "output_tokens"
    )
    reasoning_value = _first_value(
        (raw_usage, completion_details, usage_metadata),
        "reasoning_tokens",
        "reasoning",
    )

    prompt_tokens = int(prompt_value) if prompt_value is not None else math.ceil(len(prompt_text) / 4)
    completion_tokens = (
        int(completion_value)
        if completion_value is not None
        else math.ceil(len(completion_text) / 4)
    )
    reasoning_tokens = int(reasoning_value or 0)

    cost_value = _first_value((raw_usage, usage_metadata), "cost")
    if cost_value is not None:
        cost_usd = float(cost_value)
        cost_source = "API"
    else:
        cost_usd = (
            prompt_tokens * input_usd_per_million
            + completion_tokens * output_usd_per_million
        ) / 1_000_000
        cost_source = "szacowany"

    response_model = _first_value(
        (response_metadata, raw_usage, envelope), "model_name", "model"
    )
    token_source = (
        "API"
        if prompt_value is not None and completion_value is not None
        else "szacowany"
    )
    return {
        "model": str(response_model or model_name),
        "calls": 1,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
        "response_seconds": round(max(0.0, response_seconds), 3),
        "cost_usd": round(cost_usd, 10),
        "cost_source": cost_source,
        "token_source": token_source,
    }


def summarize_llm_usage(calls: Iterable[dict[str, Any]]) -> dict[str, Any]:
    call_list = list(calls)
    models = list(dict.fromkeys(str(call.get("model", "unknown")) for call in call_list))
    sources = set(str(call.get("cost_source", "brak")) for call in call_list)
    cost_source = (
        next(iter(sources))
        if len(sources) == 1
        else "mieszany" if sources else "brak"
    )
    return {
        "model": ", ".join(models) if models else "offline-fallback",
        "calls": sum(int(call.get("calls", 1)) for call in call_list),
        "prompt_tokens": sum(int(call.get("prompt_tokens", 0)) for call in call_list),
        "completion_tokens": sum(int(call.get("completion_tokens", 0)) for call in call_list),
        "reasoning_tokens": sum(int(call.get("reasoning_tokens", 0)) for call in call_list),
        "response_seconds": round(sum(float(call.get("response_seconds", 0)) for call in call_list), 3),
        "cost_usd": round(sum(float(call.get("cost_usd", 0)) for call in call_list), 10),
        "cost_source": cost_source,
    }


class StructuredOpenRouterResponder:
    """OpenRouter-backed Pydantic Structured Output responder."""

    def __init__(
        self,
        model: str | None = None,
        reasoning_effort: str | None = None,
        settings: Settings | None = None,
        fallback_rates: tuple[float, float] | None = None,
    ) -> None:
        settings = settings or load_settings()
        self.model_name = model or settings.llm_model
        self.reasoning_effort = reasoning_effort or settings.llm_reasoning_effort
        self.input_rate, self.output_rate = fallback_rates or self._rates_for_model(settings)
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise RuntimeError("langchain-openai is required for live LLM mode") from exc

        if not settings.llm_api_key:
            raise ValueError("OPENROUTER_API_KEY (or OPENAI_API_KEY fallback) is required")

        reasoning = (
            {"enabled": False}
            if self.reasoning_effort == "none"
            else {"effort": self.reasoning_effort}
        )
        self.model = ChatOpenAI(
            model=self.model_name,
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            temperature=0,
            extra_body={"reasoning": reasoning},
        ).with_structured_output(AnalystOutput, include_raw=True)

    def _rates_for_model(self, settings: Settings) -> tuple[float, float]:
        if self.model_name == "anthropic/claude-sonnet-5.6":
            return (
                settings.llm_sonnet_input_usd_per_million,
                settings.llm_sonnet_output_usd_per_million,
            )
        return (
            settings.llm_fallback_input_usd_per_million,
            settings.llm_fallback_output_usd_per_million,
        )

    def invoke(self, prompt: Any) -> LLMCallResult:
        response = self.model.invoke(prompt)
        parsed = response.get("parsed") if isinstance(response, Mapping) else None
        if isinstance(parsed, AnalystOutput):
            output = parsed
        elif isinstance(parsed, Mapping):
            output = AnalystOutput.model_validate(parsed)
        else:
            parse_error = response.get("parsing_error") if isinstance(response, Mapping) else None
            raise ValueError(f"OpenRouter returned no valid structured output: {parse_error}")
        return LLMCallResult(parsed=output, raw_response=response)


def _configured_responder(
    model: str | None = None,
    reasoning_effort: str | None = None,
    settings: Settings | None = None,
) -> StructuredOpenRouterResponder | None:
    settings = settings or load_settings()
    if not settings.llm_api_key:
        return None
    return StructuredOpenRouterResponder(
        model=model,
        reasoning_effort=reasoning_effort,
        settings=settings,
    )


def is_promotion(record: dict[str, Any]) -> bool:
    if record.get("margin_365d_pct") is None or record.get("margin_14d_pct") is None:
        return False
    margin_14d = float(record["margin_14d_pct"])
    margin_365d = float(record["margin_365d_pct"])
    return margin_365d - margin_14d >= 10.0 and margin_14d <= margin_365d * 0.60


def _format_pln(amount: float) -> str:
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",")


def _fallback_analysis(record: dict[str, Any], _critique_notes: Iterable[str] = ()) -> PositionAnalysis:
    if record.get("check_order"):
        receipt = record.get("later_pz_date")
        hint = (
            f"Późniejsze przyjęcie z {receipt} od tego samego dostawcy nie potwierdza realizacji tego zamówienia."
            if receipt else "Nie widać późniejszego przyjęcia tego towaru od tego samego dostawcy."
        )
        return PositionAnalysis(
            sku=str(record["sku"]), adjusted_cartons_qty=0, priority="SPRAWDZ_W_DRODZE",
            rationale_short="Przed kolejnym zakupem sprawdź wcześniejsze zamówienie u dostawcy.",
            rationale_detailed=(
                f"Łączna ilość na zamówieniach z 90 dni: {record['zd_qty_90d']:g} "
                f"{str(record.get('unit', 'j.m.')).rstrip('.')}. {hint} "
                "Sprawdź, ile jeszcze ma dotrzeć, zanim zamówisz ponownie."
            ),
        )
    if record.get("navireo"):
        return _navireo_decision(record, None)
    pack_size = max(1, int(record.get("pack_size", 1)))
    cartons = max(0, int(record.get("cartons_qty", 0)))
    margin_14d = float(record.get("margin_14d_pct", 0))
    margin_365d = record.get("margin_365d_pct")
    stock = max(0.0, float(record.get("current_stock", 0)))
    daily_velocity = float(record.get("planning_velocity", float(record.get("sales_30d", 0)) / 30))
    stock_days = stock / daily_velocity if daily_velocity > 0 else None
    lead_time = max(0, int(record.get("lead_time_days", 0)))
    purchase_price = max(0.0, float(record.get("last_purchase_price", 0)))
    supplier_minimum = max(0.0, float(record.get("supplier_min_order_value", 0)))
    category = str(record.get("category", "caloroczny"))
    recently_recommended = bool(record.get("RECENTLY_RECOMMENDED"))

    if stock_days is None:
        stock_sentence = (
            "Brak ostatniej sprzedaży, więc nie da się wiarygodnie oszacować "
            "na ile dni wystarczy zapas."
        )
    else:
        stock_sentence = (
            f"Zapas wystarczy na około {stock_days:.0f} dni, a dostawa trwa "
            f"{lead_time} dni; ryzyko braku {'jest podwyższone' if stock_days < lead_time else 'jest ograniczone'}."
        )

    if margin_365d is None:
        margin_sentence = "Marża roczna: brak danych do porównania."
    elif margin_14d < margin_365d:
        margin_sentence = (
            f"Marża z ostatnich 14 dni wynosi {margin_14d:g}%, wobec "
            f"{margin_365d:g}% w roku, co może wskazywać na promocję lub zmianę kosztów."
        )
    elif margin_14d > margin_365d:
        margin_sentence = (
            f"Marża z ostatnich 14 dni wzrosła do {margin_14d:g}% wobec "
            f"{margin_365d:g}% w roku; warto sprawdzić, czy wzrost utrzyma się."
        )
    else:
        margin_sentence = (
            f"Marża z ostatnich 14 dni wynosi {margin_14d:g}% i jest zbliżona "
            f"do poziomu rocznego {margin_365d:g}%."
        )

    seasonal_sentence: str | None = None
    if category == "wielkanoc":
        today = datetime.now(ZoneInfo("Europe/Warsaw")).date()
        seasonal_sentence = (
            f"Najbliższa Wielkanoc przypada {_next_easter_sunday(today).isoformat()}; "
            "sprawdź, czy dostawa zdąży przed sezonowym szczytem sprzedaży."
        )
    elif category in {"zima", "wiosna_ogrod", "lato_upaly"}:
        seasonal_sentence = (
            "To towar sezonowy; porównaj termin dostawy z okresem największego popytu."
        )

    if is_promotion(record):
        adjusted = 0
        priority: Priority = "WSTRZYMAJ_PROMOCJA"
        rationale_short = (
            "Proponuję wstrzymać zamówienie; spadek marży może wynikać z promocji."
        )
    elif recently_recommended:
        adjusted = cartons
        priority = "SPRAWDZ_W_DRODZE"
        rationale_short = "Proponuję sprawdzić dostawę przed kolejnym zamówieniem."
    elif str(record.get("category")) in {"zima", "wiosna_ogrod", "lato_upaly", "wielkanoc"}:
        adjusted = cartons
        priority = "STANDARD"
        rationale_short = "Proponuję uzupełnić sezonowo po sprawdzeniu terminu dostawy."
    else:
        adjusted = cartons
        priority = "PILNE" if float(record.get("current_stock", 0)) == 0 else "STANDARD"
        rationale_short = (
            "Zapas nie wystarczy do dostawy; sugeruję szybko uzupełnić zamówienie."
            if priority == "PILNE"
            else "Proponuję uzupełnić zamówienie do wyliczonej liczby kartonów."
        )

    adjusted = adjusted * pack_size // pack_size
    proposed_value = adjusted * pack_size * purchase_price
    if supplier_minimum <= 0:
        supplier_value_detail = (
            f"wartość zamówienia wyniesie {_format_pln(proposed_value)} zł, "
            "a dostawca nie ma podanego minimum"
        )
    elif proposed_value < supplier_minimum:
        supplier_value_detail = (
            f"wartość zamówienia wyniesie {_format_pln(proposed_value)} zł przy minimum "
            f"{_format_pln(supplier_minimum)} zł; brakuje {_format_pln(supplier_minimum - proposed_value)} zł"
        )
    else:
        supplier_value_detail = (
            f"wartość zamówienia wyniesie {_format_pln(proposed_value)} zł i spełni "
            f"minimum dostawcy {_format_pln(supplier_minimum)} zł"
        )

    if is_promotion(record):
        order_sentence = (
            "Proponuję wstrzymać zamówienie do wyjaśnienia marży; przy tej decyzji "
            f"{supplier_value_detail}."
        )
    elif recently_recommended:
        order_sentence = (
            "Ta pozycja ma sugestię z ostatnich 48 godzin, a system może nie widzieć "
            f"zamówień spoza niego; przed zakupem sprawdź dostawę, a {supplier_value_detail}."
        )
    else:
        order_sentence = (
            f"Proponuję zamówić {adjusted} kartonów; {supplier_value_detail}."
        )

    details = [stock_sentence, margin_sentence]
    if seasonal_sentence:
        details.append(seasonal_sentence)
    details.append(order_sentence)
    rationale_detailed = " ".join(details[:4])
    return PositionAnalysis(
        sku=str(record["sku"]),
        adjusted_cartons_qty=adjusted,
        priority=priority,
        rationale_short=rationale_short,
        rationale_detailed=rationale_detailed,
    )


def _normalise_analysis(record: dict[str, Any], analysis: PositionAnalysis) -> dict[str, Any]:
    pack_size = max(1, int(record.get("pack_size", 1)))
    cartons = max(0, int(analysis.adjusted_cartons_qty))
    units = cartons * pack_size
    return {
        "sku": analysis.sku,
        "adjusted_cartons_qty": cartons,
        "adjusted_units_qty": units,
        "priority": analysis.priority,
        "rationale_short": analysis.rationale_short,
        "rationale_detailed": analysis.rationale_detailed,
        "rationale": analysis.rationale_short,
    }


def _purchase_case(record: dict[str, Any]) -> tuple[str, str, str]:
    """Only fixed vocabulary leaves the application, never free text from ERP."""
    name = str(record["product_name"]).casefold()
    families = {
        "dekoracje bożonarodzeniowe": ("bombk", "choink", "bożonarodz", "mikołaj", "świątecz"),
        "dekoracje wielkanocne": ("wielkanoc", "pisank"),
        "artykuły sylwestrowe": ("zimne ognie", "sylwest", "fajerwerk"),
        "akcesoria zimowe": ("śnieg", "skrobaczka do szyb", "odmrażacz", "sanki"),
        "dekoracje": ("gwiazda", "gałązka", "kokarda", "dekorac", "zawieszka", "kwiat"),
        "wyposażenie kuchni": ("talerz", "szklanka", "kubek", "butelka", "sztuć"),
        "artykuły gospodarcze": ("płyn", "mydło", "szczotka", "mop ", "reklamówka", "papier"),
        "tekstylia domowe": ("dywan", "wycieracz", "obrus", "poduszka", "ręcznik"),
        "artykuły techniczne": ("żarówka", "płytka", "panel ", "siekiera", "emalia", "uchwyt"),
    }
    family = next((label for label, terms in families.items() if any(t in name for t in terms)), "nieustalony")
    stock = float(record["current_stock"])
    sales = float(record["sales_30d"])
    if sales <= 0:
        return family, "brak sprzedaży przez miesiąc", "brak podstaw do oceny tempa"
    coverage = stock / (sales / 30 * record["lead_time_days"])
    supply = (
        "brak zapasu" if stock <= 0 else "zapas na mniej niż połowę czasu dostawy" if coverage < 0.5
        else "zapas krótszy od dostawy" if coverage < 1 else "zapas wystarczy do dostawy"
    )
    recent = record["sales_14d"] / 14
    previous = (sales - record["sales_14d"]) / 16
    trend = (
        "brak sprzedaży przez dwa tygodnie" if recent <= 0 else "sprzedaż przyspiesza" if recent > previous * 1.2
        else "sprzedaż zwalnia" if recent < previous * 0.8 else "sprzedaż stabilna"
    )
    return family, supply, trend


def _navireo_decision(record: dict[str, Any], advice: PositionAnalysis | None) -> PositionAnalysis:
    sales = float(record["sales_30d"])
    velocity = float(record.get("planning_velocity", sales / 30))
    days = max(0, float(record["current_stock"])) / velocity if velocity > 0 else None
    lead = int(record["lead_time_days"])
    hold = advice.adjusted_cartons_qty == 0 if advice else sales <= 0
    urgent = days is not None and days < lead
    coverage = (
        "Brak sprzedaży w ostatnich 30 dniach" if days is None
        else "Brak zapasu" if days == 0
        else "Zapas na mniej niż jeden dzień" if days < 1
        else "Zapas na około jeden dzień" if days < 1.5
        else f"Zapas na około {days:.0f} dni"
    )
    detail = f"{coverage}; przyjęty czas dostawy: {lead} dni. "
    if advice:
        short = advice.rationale_short
        detail += advice.rationale_detailed
    elif hold:
        short = "Proponuję poczekać na potwierdzenie popytu."
        detail += "Sprawdź, czy sprzedaż z poprzednich miesięcy ma szansę się powtórzyć."
    else:
        short = "Proponuję uzupełnić zapas." if not urgent else "Zapas nie wystarczy do dostawy; proponuję zamówić teraz."
        detail += "Wielkość zakupu uwzględnia tempo sprzedaży i zapas bezpieczeństwa."
    return PositionAnalysis(
        sku=str(record["sku"]), adjusted_cartons_qty=0 if hold else record["cartons_qty"],
        priority="WSTRZYMAJ" if hold else "PILNE" if urgent else "STANDARD",
        rationale_short=short, rationale_detailed=detail,
    )


def _navireo_analyses(
    candidates: list[dict[str, Any]], client: LLMResponder | None, calls: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if client is None or getattr(client, "offline", False):
        return [_normalise_analysis(row, _fallback_analysis(row)) for row in candidates]

    cases: dict[tuple[str, str, str], str] = {}
    for row in candidates:
        if not row.get("check_order"):
            cases.setdefault(_purchase_case(row), f"C{len(cases) + 1}")
    advice: dict[str, PositionAnalysis] = {}
    if cases:
        system = (
            "Doradzasz polskiemu kupcowi, czy warto uzupełniać zapas dziś. " + _polish_date_context()
            + " Oceniasz scenariusze, nie zamówienia. Dla każdego kodu zwróć jedną analizę, kod w polu sku. "
            "Pole adjusted_cartons_qty jest decyzją dla jednej umownej partii: 1 = proponujesz zakup, "
            "0 = proponujesz poczekać. Ilości wylicza kupiec lokalnie. Nie wymieniaj liczb, kodów, partii, "
            "kartonów, marży, promocji, cen, dostawców ani dokumentów. Nie twierdź, że wykonano operację. "
            "Oceń, czy dotychczasowa sprzedaż powtórzy się po dostawie. Po świętach odróżnij końcówkę "
            "sezonu od zwykłych towarów zimowych. Nie zgaduj przeznaczenia ani sezonu dla nieustalonego rodzaju. "
            "Trend porównuje średnie dzienne z ostatnich dwóch tygodni i poprzednich szesnastu dni. "
            "Wybierz WSTRZYMAJ przy decyzji 0, a PILNE lub STANDARD przy decyzji 1. "
            "rationale_short: konkretna sugestia do 12 słów, zacznij od „Proponuję” lub „Sugeruję”, "
            "np. „Proponuję poczekać, bo po świętach popyt na ozdoby zwykle spada.” "
            "Nie używaj trybu rozkazującego. Pisz, że słabnie sprzedaż lub popyt, a nie sam towar. "
            "Mów o zakupie konkretnego towaru, nie o przywracaniu ani odnawianiu oferty. "
            "rationale_detailed: dokładnie dwa krótkie naturalne zdania po polsku o popycie i ryzyku, "
            "bez skrótów i żargonu. Nie powtarzaj rady ani danych o czasie pokrycia zapasu."
        )
        human = "\n".join(" | ".join((code, *case)) for case, code in cases.items())
        result = _invoke_analyst(client, system, human, calls)
        advice = {item.sku: item for item in result.analyses}
        if len(result.analyses) != len(cases) or set(advice) != set(cases.values()):
            raise ValueError("LLM nie zwrócił dokładnie jednej oceny dla każdego przypadku")
        if any(
            (item.adjusted_cartons_qty, item.priority) not in {(0, "WSTRZYMAJ"), (1, "PILNE"), (1, "STANDARD")}
            for item in advice.values()
        ):
            raise ValueError("Niespójna decyzja LLM dla przypadku zakupowego")
    return [
        _normalise_analysis(
            row, _fallback_analysis(row) if row.get("check_order")
            else _navireo_decision(row, advice[cases[_purchase_case(row)]]),
        )
        for row in candidates
    ]


def analyst_agent_node(
    state: OrderGraphState,
    llm_client: LLMResponder | None = None,
) -> dict[str, Any]:
    candidates = state.get("candidates", [])

    if llm_client is None:
        settings = load_settings()
        llm_client = _configured_responder(settings=settings)

    llm_calls = list(state.get("llm_calls", []))
    if any(row.get("navireo") or row.get("check_order") for row in candidates):
        return {"analyses": _navireo_analyses(candidates, llm_client, llm_calls), "llm_calls": llm_calls}
    if llm_client is not None:
        supplier_summary = state.get("supplier_summary", {})
        prompt_rows = []
        for candidate in candidates:
            supplier = str(candidate["supplier_name"])
            supplier_totals = supplier_summary.get(supplier, {})
            prompt_rows.append(
                {
                    "kod pozycji (tylko do wyniku)": candidate["sku"],
                    "nazwa towaru": candidate.get("product_name", ""),
                    "rodzaj sezonu": {
                        "caloroczny": "całoroczny",
                        "wiosna_ogrod": "wiosna i ogród",
                        "lato_upaly": "lato",
                        "wielkanoc": "Wielkanoc",
                        "zima": "zima",
                    }.get(str(candidate.get("category")), "całoroczny"),
                    "zapas sztuk": candidate.get("current_stock", 0),
                    "sprzedaż 14 dni": candidate.get("sales_14d", 0),
                    "sprzedaż 30 dni": candidate.get("sales_30d", 0),
                    "sprzedaż rok": candidate.get("sales_365d", 0),
                    "sprzedaż w poprzednim analogicznym roku": candidate.get("sales_yoy_window", 0),
                    "marża 14 dni procent": candidate.get("margin_14d_pct", 0),
                    "marża roczna procent": candidate.get("margin_365d_pct"),
                    "cena zakupu sztuki": candidate.get("last_purchase_price", 0),
                    "sztuk w kartonie": candidate.get("pack_size", 1),
                    "wstępnie sugerowane kartony": candidate.get("cartons_qty", 0),
                    "czas dostawy dni": candidate.get("lead_time_days", 0),
                    "dostawca": supplier,
                    "wartość koszyka dostawcy zł": supplier_totals.get("order_value", 0),
                    "minimum dostawcy zł": supplier_totals.get(
                        "minimum_order_value", candidate.get("supplier_min_order_value", 0)
                    ),
                    "brakuje do minimum zł": supplier_totals.get("missing_amount", 0),
                    "pozycja proponowana w ostatnich 48 godzinach": bool(
                        candidate.get("RECENTLY_RECOMMENDED")
                    ),
                }
            )

        system_prompt = "\n".join(
            (
                "Jesteś doradcą zakupowym dla polskiego handlowca. Tylko proponujesz decyzje dotyczące zamówień; "
                "nigdy nie twierdź, że cokolwiek już zablokowano, zmieniono, zamówiono, wysłano lub wyłączono.",
                _polish_date_context(),
                "Uwzględnij aktualną porę roku i Wielkanoc. Nie oceniaj zimy jako poza sezonem, gdy w Polsce trwa zima.",
                "Odpowiadaj po polsku prostym językiem. W uzasadnieniach nie używaj żargonu ani skrótów: "
                "YoY, p.p., SKU, MOQ, RECENTLY_RECOMMENDED.",
                "Nie używaj zwrotów: „wstrzymano promocję”, „wstrzymanie promocji”, „wstrzymać promocję”, "
                "„skorygowano”, „zablokowano”, „korekta krytyka” ani „wyłączono promocję”.",
                "Promocja może uzasadniać sugestię wstrzymania zamówienia, nigdy wstrzymania promocji w sklepie.",
                "rationale_short: jedno zdanie, maksymalnie 15 słów, do szybkiego skanowania.",
                "rationale_detailed: 2–4 logiczne zdania. Porównaj dni zapasu z czasem dostawy, zmianę marży, "
                "sezon i Wielkanoc (jeśli istotne), minimum dostawcy oraz ryzyko decyzji.",
                "Wyrażaj decyzje jako sugestie dotyczące zamówienia. Nie opisuj sugestii jako wykonanej czynności.",
                "Zwróć po jednej analizie dla każdego kodu pozycji. Pole sku ma zawierać dokładny kod z danych, "
                "ale nie powtarzaj kodu ani technicznych nazw pól w uzasadnieniach.",
                "adjusted_cartons_qty musi być nieujemną liczbą całkowitą. priority wybierz ze schematu.",
            )
        )
        human_prompt = (
            "Oceń poniższe zagregowane dane towarów i przygotuj sugestie zamówień. "
            "Kwota koszyka/minimum odnosi się do całego dostawcy, nie pojedynczej pozycji.\n"
            + "\n".join(json.dumps(row, ensure_ascii=False) for row in prompt_rows)
        )
        critique_notes = state.get("critique_notes", [])
        if critique_notes:
            human_prompt += "\nUwzględnij dodatkowe wskazówki do ponownej oceny zamówienia: " + " ".join(critique_notes)

        analyst_output = _invoke_analyst(llm_client, system_prompt, human_prompt, llm_calls)
    else:
        analyst_output = AnalystOutput(analyses=[
            _fallback_analysis(candidate, state.get("critique_notes", []))
            for candidate in candidates
        ])

    candidates_by_sku = {str(candidate["sku"]): candidate for candidate in candidates}
    analyses: list[dict[str, Any]] = []
    for analysis in analyst_output.analyses:
        record = candidates_by_sku.get(analysis.sku)
        if record is not None:
            analyses.append(_normalise_analysis(record, analysis))

    for record in candidates:
        if str(record["sku"]) not in {item["sku"] for item in analyses}:
            analyses.append(_normalise_analysis(record, _fallback_analysis(record, state.get("critique_notes", []))))

    return {"analyses": analyses, "llm_calls": llm_calls}


def _invoke_analyst(
    client: LLMResponder, system_prompt: str, human_prompt: str, calls: list[dict[str, Any]],
) -> AnalystOutput:
    from langchain_core.messages import HumanMessage, SystemMessage

    prompt = [SystemMessage(content=system_prompt), HumanMessage(content=human_prompt)]
    started = time.monotonic()
    response = client.invoke(prompt)
    elapsed = time.monotonic() - started
    if isinstance(response, LLMCallResult):
        output = response.parsed
        raw_response = response.raw_response
    elif isinstance(response, AnalystOutput):
        output = response
        raw_response = response
    elif isinstance(response, Mapping):
        output = AnalystOutput.model_validate(response.get("parsed", response))
        raw_response = response
    else:
        raise TypeError("LLM returned unsupported structured response")

    settings = load_settings()
    calls.append(parse_usage_metrics(
        raw_response, model_name=str(getattr(client, "model_name", settings.llm_model)),
        response_seconds=elapsed, prompt_text=f"{system_prompt}\n{human_prompt}",
        completion_text=output.model_dump_json(),
        input_usd_per_million=float(getattr(client, "input_rate", settings.llm_fallback_input_usd_per_million)),
        output_usd_per_million=float(getattr(client, "output_rate", settings.llm_fallback_output_usd_per_million)),
    ))
    return output


def verifier_loop_node(state: OrderGraphState) -> dict[str, Any]:
    candidates = state.get("candidates", [])
    analyses = state.get("analyses", [])
    candidates_by_sku = {str(candidate["sku"]): candidate for candidate in candidates}
    notes = list(state.get("critique_notes", []))
    inconsistent = False

    verified: list[dict[str, Any]] = []
    for analysis in analyses:
        sku = str(analysis["sku"])
        candidate = candidates_by_sku.get(sku)
        if candidate is None:
            continue
        if candidate.get("check_order"):
            verified.append(_normalise_analysis(candidate, _fallback_analysis(candidate)))
            continue

        pack_size = max(1, int(candidate.get("pack_size", 1)))
        cartons = max(0, int(analysis.get("adjusted_cartons_qty", 0)))
        units = cartons * pack_size

        item = dict(analysis)
        item["adjusted_cartons_qty"] = cartons
        item["adjusted_units_qty"] = units

        if is_promotion(candidate) and cartons > 0:
            item["adjusted_cartons_qty"] = 0
            item["adjusted_units_qty"] = 0
            item["priority"] = "WSTRZYMAJ_PROMOCJA"
            revised = _fallback_analysis(candidate)
            item["rationale_short"] = revised.rationale_short
            item["rationale_detailed"] = revised.rationale_detailed
            item["rationale"] = revised.rationale_short
            notes.append(
                f"Przy silnym spadku marży rozważ wstrzymanie zamówienia do wyjaśnienia przyczyny."
            )
            inconsistent = True

        verified.append(item)

    by_sku = {item["sku"]: item for item in verified}
    supplier_summary = aggregate_supplier_moq(
        {**candidate, "total_units_qty": by_sku.get(candidate["sku"], {}).get("adjusted_units_qty", 0)}
        for candidate in candidates
    )

    retry_count = int(state.get("retry_count", 0))
    needs_retry = False
    if inconsistent and retry_count < 1:
        retry_count += 1
        needs_retry = True

    return {
        "analyses": verified,
        "supplier_summary": supplier_summary,
        "critique_notes": notes,
        "retry_count": retry_count,
        "needs_retry": needs_retry,
    }


def route_after_verifier(state: OrderGraphState) -> Literal["analyst", "end"]:
    if bool(state.get("needs_retry")):
        return "analyst"
    return "end"


def build_order_graph(
    llm_client: LLMResponder | None = None,
    *,
    model: str | None = None,
    reasoning_effort: str | None = None,
):
    if llm_client is None:
        llm_client = _configured_responder(model, reasoning_effort)

    graph = StateGraph(OrderGraphState)

    def analyst(state: OrderGraphState) -> dict[str, Any]:
        return analyst_agent_node(state, llm_client)

    graph.add_node("analyst", analyst)
    graph.add_node("verifier", verifier_loop_node)
    graph.set_entry_point("analyst")
    graph.add_edge("analyst", "verifier")
    graph.add_conditional_edges(
        "verifier",
        route_after_verifier,
        {"analyst": "analyst", "end": END},
    )
    return graph.compile()


def run_order_graph(
    candidates: list[dict[str, Any]],
    supplier_summary: dict[str, dict[str, float | bool]],
    llm_client: LLMResponder | None = None,
    *,
    model: str | None = None,
    reasoning_effort: str | None = None,
) -> OrderGraphState:
    app = build_order_graph(
        llm_client,
        model=model,
        reasoning_effort=reasoning_effort,
    )
    result = app.invoke({
        "candidates": candidates,
        "supplier_summary": supplier_summary,
        "retry_count": 0,
        "critique_notes": [],
        "needs_retry": False,
        "analyses": [],
        "llm_calls": [],
    })
    result["llm_usage"] = summarize_llm_usage(result.get("llm_calls", []))
    return result
