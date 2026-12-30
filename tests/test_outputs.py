from __future__ import annotations

from datetime import date
from pathlib import Path

from openpyxl import load_workbook

from engine.rules_engine import evaluate_inventory
from main import main
from outputs.html_builder import generate_html_report
from outputs.notifier import generate_excel_report


def sample_candidate() -> dict[str, object]:
    return {
        "sku": "DYW-TEST",
        "product_name": "Dywan testowy",
        "supplier_name": "Dostawca Test",
        "category": "caloroczny",
        "current_stock": 2,
        "sales_14d": 20,
        "sales_30d": 40,
        "sales_365d": 400,
        "margin_14d_pct": 20.0,
        "margin_365d_pct": 30.0,
        "pack_size": 6,
        "cartons_qty": 3,
        "total_units_qty": 18,
        "last_purchase_price": 100.0,
        "supplier_min_order_value": 3000.0,
        "RECENTLY_RECOMMENDED": False,
    }


def test_html_report_is_offline_and_contains_controls(tmp_path: Path) -> None:
    candidate = sample_candidate()
    summary = {
        "Dostawca Test": {
            "order_value": 1800.0,
            "minimum_order_value": 3000.0,
            "missing_amount": 1200.0,
            "BELOW_MOQ": True,
        }
    }
    analysis = [{
        "sku": "DYW-TEST",
        "adjusted_cartons_qty": 3,
        "adjusted_units_qty": 18,
        "priority": "STANDARD",
        "rationale_short": "Proponuję uzupełnić zamówienie.",
        "rationale_detailed": (
            "Zapas wystarczy na kilka dni, krócej niż trwa dostawa. "
            "Proponuję sprawdzić minimum dostawcy przed decyzją."
        ),
    }]

    path, rows = generate_html_report([candidate], analysis, summary, tmp_path, date(2026, 12, 16))
    content = path.read_text(encoding="utf-8")

    assert path.exists()
    assert "Drukuj / Zapisz jako PDF" in content
    assert "Pobierz zaktualizowany CSV" in content
    assert "Dostawca Test" in content
    assert "Poniżej minimum" in content
    assert "Minimum u dostawcy" in content
    assert "Zapas na dni" in content
    assert "W drodze" in content
    assert "14 dni: 20 | 30 dni: 40 | rok: 400 (brak porównania r/r)" in content
    assert "Proponuję uzupełnić zamówienie." in content
    assert "<summary>Dlaczego?</summary>" in content
    assert "<th>Kategoria</th>" not in content
    assert "RECENTLY_RECOMMENDED" not in content
    assert "details[open] { display: none" in content
    assert "class=\"include-item\"" in content
    assert "class=\"quantity cartons\"" in content
    assert 'id="supplier-filter"' in content
    assert 'id="search-filter"' in content
    assert 'id="only-order"' in content
    assert "czeka na weryfikację w Navireo" in content
    assert "supplierCounts" in content
    assert "Tylko do zamówienia" in content
    assert "window.print()" in content
    assert "http://" not in content
    assert "https://" not in content
    assert len(rows) == 1


def test_suspicious_purchase_price_is_visible_in_row_and_basket_notice(tmp_path: Path) -> None:
    candidate = dict(
        sample_candidate(),
        last_purchase_price=0.01,
        price_suspicious=True,
    )
    path, _ = generate_html_report(
        [candidate], [], {}, tmp_path, date(2026, 12, 16), warehouse="test-store",
    )
    content = path.read_text(encoding="utf-8")
    assert "Podejrzana cena / możliwy gratis" in content
    assert 'data-price-suspicious="1"' in content
    assert "Niepewna cena zakupu / możliwy gratis" in content
    assert 'id="price-warning"' in content


def test_zero_carton_items_are_collapsed_below_supplier_table(tmp_path: Path) -> None:
    candidate = sample_candidate()
    candidate["lead_time_days"] = 10
    candidate["RECENTLY_RECOMMENDED"] = True
    analysis = {
        "sku": "DYW-TEST",
        "adjusted_cartons_qty": 0,
        "adjusted_units_qty": 0,
        "priority": "WSTRZYMAJ_PROMOCJA",
        "rationale_short": "Proponuję wstrzymać zamówienie do wyjaśnienia marży.",
        "rationale_detailed": (
            "Marża spadła i może wskazywać na promocję. "
            "Proponuję wstrzymać zamówienie przed podjęciem decyzji."
        ),
    }

    path, _ = generate_html_report(
        [candidate],
        [analysis],
        {"Dostawca Test": {"minimum_order_value": 3000}},
        tmp_path,
        date(2026, 12, 16),
    )
    content = path.read_text(encoding="utf-8")

    assert '<details class="paused-items">' in content
    assert "Sugerowane do wstrzymania / sprawdzenia (1)" in content
    assert "Sugestia: wstrzymaj zamówienie (promocja)" in content
    assert "Już proponowane" in content
    assert "Sprawdź (&lt;48h)" in content
    assert "Brak pełnych danych o zamówieniach spoza systemu — sprawdź oznaczone pozycje." in content
    assert 'stock-days below-lead' in content


def test_excel_report_has_summary_and_supplier_sheets(tmp_path: Path) -> None:
    candidate = sample_candidate()
    candidate["adjusted_cartons_qty"] = 3
    candidate["adjusted_units_qty"] = 18
    candidate["priority"] = "STANDARD"
    candidate["rationale_short"] = "Proponuję uzupełnić zamówienie."
    candidate["rationale"] = "Starsze pole uzasadnienia."

    summary = {
        "Dostawca Test": {
            "order_value": 1800.0,
            "minimum_order_value": 3000.0,
            "missing_amount": 1200.0,
            "BELOW_MOQ": True,
        }
    }
    path = generate_excel_report([candidate], summary, tmp_path, date(2026, 12, 16))

    workbook = load_workbook(path)
    assert "Zbiorczy" in workbook.sheetnames
    assert "Dostawca Test" in workbook.sheetnames
    assert workbook["Zbiorczy"].max_row >= 2
    assert workbook["Zbiorczy"]["M2"].value == "Proponuję uzupełnić zamówienie."


def test_last_zd_date_is_informational_and_warehouse_is_in_report_name(tmp_path: Path) -> None:
    row = dict(sample_candidate(), navireo=True, unit="szt.",
               zd_qty_90d=9, last_zd_date="2026-12-10",
               estimated_lead_time=True, lead_time_days=7, pack_size=1)
    html_path, rows = generate_html_report(
        [row], [{"sku": row["sku"], "adjusted_cartons_qty": 0, "priority": "WSTRZYMAJ"}],
        {}, tmp_path, date(2026, 12, 16), preview=True, warehouse="store-west",
    )
    html = html_path.read_text(encoding="utf-8")
    assert html_path.name == "zamowienie_store-west_2026-12-16.html"
    assert "Dane dotyczą wyłącznie magazynu: store-west" in html
    assert "Data ostatniego ZD" in html and "2026-12-10" in html
    assert "ERP obejmuje tylko część zamówień" in html
    assert "brak ZD nie oznacza braku zamówienia" in html
    assert "Późniejsze PZ" not in html and "Suma ZD" not in html
    assert 'value="18"' in html
    assert "1 szt./kart." not in html and "Minimum u dostawcy" not in html
    workbook = load_workbook(generate_excel_report(rows, {}, tmp_path, preview=True))
    cells = list(workbook.worksheets[0].values)
    item = dict(zip(cells[0], cells[1]))
    assert item["Ilość do zakupu"] == 18
    assert item["Wartość netto"] == 1800
    assert item["Data ostatniego ZD"] == "2026-12-10"
    assert "Suma ZD (90 dni)" not in item


def test_planning_coverage_and_review_are_visible_even_for_zero_quantities(tmp_path: Path) -> None:
    base = dict(sample_candidate(), navireo=True, unit="szt.", pack_size=1, lead_time_days=7,
                sales_30d=15, sales_365d=730, current_stock=10, margin_365d_pct=None,
                zd_qty_90d=0, last_zd_date="", later_pz_date="")
    records = [
        dict(base, sku="BUY", current_stock=17),
        dict(base, sku="HOLD"),
        dict(base, sku="REVIEW", current_stock=16, zd_qty_90d=100, last_zd_date="2026-12-01"),
    ]
    candidates, summary = evaluate_inventory(records)
    hold = candidates[1]
    assert hold["planning_velocity"] == 2 and hold["stock_cover_days"] == 5
    assert hold["shortage_before_delivery"] == 4
    path, _ = generate_html_report(candidates, [{"sku": "HOLD", "adjusted_cartons_qty": 0}], summary, tmp_path)
    html = path.read_text(encoding="utf-8")
    urgent, regular = html.split('<section id="buy">')
    assert 'Pilne: ryzyko braku (1)' in urgent
    assert 'class="stock-days below-lead">5 dni' in urgent
    assert 'Może zabraknąć: 4 szt.' in urgent
    assert 'data-sku="HOLD"' in urgent and 'data-sku="REVIEW"' in regular
    assert '<details class="group"' not in urgent and html.count('class="item-row"') == 3
    assert 'Marża roczna: brak danych' in html
    assert 'Obecny vs Min–Max D7' in html
    assert 'class="stock-days stock-ok">9 dni' in regular
    assert 'data-sku="BUY"' in regular and 'data-min-max-units="18"' in regular


def test_mock_dry_run_generates_both_files_without_persistent_state(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    assert main(["--mock", "--dry-run"]) == 0

    assert (tmp_path / "output").exists()
    html_files = list((tmp_path / "output").glob("zamowienie_*.html"))
    xlsx_files = list((tmp_path / "output").glob("zamowienie_*.xlsx"))
    assert len(html_files) == 1
    assert len(xlsx_files) == 1
    assert not (tmp_path / "data" / "state.db").exists()


def test_cli_uses_configured_cycle_only_for_the_min_max_basket(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("ORDER_CYCLE_DAYS", "30")
    for mode, expected in (("legacy", 18), ("compare", 18), ("min_max", 66)):
        monkeypatch.setenv("REPLENISHMENT_MODE", mode)
        assert main(["--mock", "--dry-run"]) == 0
        html = next((tmp_path / "output").glob("*.html")).read_text(encoding="utf-8")
        assert ("Obecny vs Min–Max D30" in html) == (mode == "compare")
        workbook = load_workbook(next((tmp_path / "output").glob("*.xlsx")), read_only=True)
        assert next(row[6] for row in workbook.active.values if row[1] == "DYW-001") == expected
        workbook.close()


def test_cli_filters_supplier_and_uses_selected_warehouse_for_both_reports(
    tmp_path: Path, monkeypatch, capsys,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    assert main([
        "--mock", "--dry-run", "--warehouse", "shop-north", "--supplier", "Dywany EuroMax",
    ]) == 0

    html_path = next((tmp_path / "output").glob("*.html"))
    xlsx_path = next((tmp_path / "output").glob("*.xlsx"))
    html = html_path.read_text(encoding="utf-8")
    assert html_path.name.startswith("zamowienie_shop-north_")
    assert xlsx_path.name.startswith("zamowienie_shop-north_")
    assert "Dane dotyczą wyłącznie magazynu: shop-north" in html
    assert "Dywany EuroMax" in html
    assert "Ogród &amp; Taras" not in html
    assert '"supplier_filter": "Dywany EuroMax"' in capsys.readouterr().out
