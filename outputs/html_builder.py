from __future__ import annotations

import html
import json
import math
import re
from datetime import date
from pathlib import Path
from typing import Any, Iterable


PRIORITY_PRESENTATION = {
    "PILNE": ("Braknie towaru", "urgent"),
    "STANDARD": ("Uzupełnić", "standard"),
    "WSTRZYMAJ_PROMOCJA": ("Sugestia: wstrzymaj zamówienie (promocja)", "promotion"),
    "SPRAWDZ_W_DRODZE": ("Sprawdź, czy nie jedzie", "transit"),
    "WSTRZYMAJ": ("Poczekaj", "promotion"),
}


def priority_label(row: dict[str, Any]) -> str:
    return PRIORITY_PRESENTATION.get(str(row.get("priority")), ("Sprawdź pozycję", "standard"))[0]


def build_report_rows(
    candidates: Iterable[dict[str, Any]],
    analyses: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge deterministic candidates with model suggestions for reporting."""

    analyses_by_sku = {str(item["sku"]): item for item in analyses}
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        row = dict(candidate)
        analysis = analyses_by_sku.get(str(candidate["sku"]), {})
        pack_size = max(1, int(candidate.get("pack_size", 1)))
        live = bool(candidate.get("navireo"))
        cartons = (
            max(0, int(candidate.get("cartons_qty", 0)))
            if live
            else max(0, int(analysis.get("adjusted_cartons_qty", candidate["cartons_qty"])))
        )
        units = (
            max(0, int(candidate.get("total_units_qty", cartons * pack_size)))
            if live
            else cartons * pack_size
        )
        priority = (
            "PILNE"
            if live and candidate.get("shortage_before_delivery", 0) > 0
            else "STANDARD"
            if live
            else analysis.get("priority", "STANDARD")
        )
        rationale_short = str(
            analysis.get(
                "rationale_short",
                analysis.get("rationale", "Pozycja wymaga sprawdzenia przed zamówieniem."),
            )
        )
        row.update(
            {
                "adjusted_cartons_qty": cartons,
                "adjusted_units_qty": units,
                "priority": priority,
                "rationale_short": rationale_short,
                "rationale_detailed": analysis.get(
                    "rationale_detailed",
                    "Sprawdź zapas, termin dostawy i wartość zamówienia u dostawcy. "
                    "Przed decyzją uwzględnij aktualną sprzedaż oraz ryzyko sezonowe.",
                ),
                "rationale": rationale_short,
            }
        )
        rows.append(row)
    return rows


def _sales_summary(row: dict[str, Any]) -> str:
    sales_14d = float(row.get("sales_14d", 0))
    sales_30d = float(row.get("sales_30d", 0))
    sales_year = float(row.get("sales_365d", 0))
    previous_year = float(row.get("sales_yoy_window", 0))
    if row.get("navireo"):
        comparison = ""
    elif previous_year > 0:
        change = (sales_year - previous_year) / previous_year * 100
        comparison = f" ({change:+.0f}% r/r)"
    else:
        comparison = " (brak porównania r/r)"
    return (
        f"14 dni: {sales_14d:g} | 30 dni: {sales_30d:g} | "
        f"rok: {sales_year:g}{comparison}"
    )


def _stock_days(row: dict[str, Any]) -> float | None:
    if "stock_cover_days" in row:
        return row["stock_cover_days"]
    velocity = float(row.get("planning_velocity", float(row.get("sales_30d", 0)) / 30))
    if velocity <= 0:
        return None
    return max(0.0, float(row.get("current_stock", 0))) / velocity


def _render_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<p class="empty-state">Brak propozycji do uzupełnienia.</p>'

    live = bool(rows[0].get("navireo"))
    blocks = [
        '<div class="table-wrap"><table><thead><tr>',
        '<th class="checkbox-col">Uwzględnij</th>',
        "<th>Towar</th><th>Stan</th><th>Sprzedaż</th>",
        ("<th>Zapas na dni</th><th>Data ostatniego ZD</th><th>Ilość do zakupu (szt.)</th>"
         if live else "<th>Marża (14 dni / rok)</th><th>Zapas na dni</th><th>W drodze</th>"
         "<th>Opakowanie</th><th>Kartony</th><th>Sztuki</th>"),
        "<th>Wartość netto</th>",
        "<th>Sugestia</th><th>Uzasadnienie</th>",
        "</tr></thead><tbody>",
    ]

    for row in rows:
        sku = html.escape(str(row["sku"]), quote=True)
        supplier = html.escape(str(row["supplier_name"]), quote=True)
        cartons = int(row["adjusted_cartons_qty"])
        pack_size = max(1, int(row.get("pack_size", 1)))
        stock = float(row.get("current_stock", 0))
        unit = html.escape(str(row.get("unit", "szt.")))
        lead_time = max(0, int(row.get("lead_time_days", 0)))
        stock_days = _stock_days(row)
        stock_text = "Brak danych" if stock_days is None else f"{math.floor(stock_days + 0.5)} dni"
        below_lead = stock_days is not None and stock_days < lead_time
        stock_class = "below-lead" if below_lead else "stock-ok"
        shortage = float(row.get("shortage_before_delivery", 0))
        risk = f"<br><small>Może zabraknąć: {shortage:g} {unit}</small>" if shortage > 0 else ""
        annual_margin = row.get("margin_365d_pct")
        annual_text = "brak danych" if annual_margin is None else f"{float(annual_margin):.1f}%"
        recent = bool(row.get("RECENTLY_RECOMMENDED"))
        transit = (
            '<span class="transit-check">Sprawdź (&lt;48h)</span>'
            if recent
            else "Brak danych"
        )
        if live:
            transit = html.escape(str(row.get("last_zd_date") or "Brak danych"))
        _, priority_class = PRIORITY_PRESENTATION.get(
            str(row.get("priority")),
            ("Sprawdź pozycję", "standard"),
        )
        quantity = int(row["adjusted_units_qty"]) if live else cartons
        checked = "checked" if quantity > 0 else ""
        input_label = "Ilość do zakupu (szt.)" if live else "Liczba kartonów"
        reason_short = html.escape(str(row["rationale_short"]))
        reason_detailed = html.escape(str(row["rationale_detailed"]))
        recent_badge = (
            '<span class="recent-badge">Już proponowane</span>'
            if recent
            else ""
        )

        suspicious_price = bool(row.get("price_suspicious", float(row.get("last_purchase_price", 0)) <= 0.01))
        price_warning = (
            '<br><strong class="suspicious-price">Podejrzana cena / możliwy gratis</strong>'
            if suspicious_price
            else ""
        )
        lead_source = (
            "Założony" if row.get("estimated_lead_time") else "Potwierdzony z ERP"
        ) if live else ("Założenie" if row.get("estimated_lead_time") else "Dostawa")
        blocks.extend(
            (
                f'<tr class="item-row" data-sku="{sku}" data-name="{html.escape(str(row.get("product_name", "")), quote=True)}" '
                f'data-supplier="{supplier}" '
                f'data-pack="{pack_size}" data-price="{float(row.get("last_purchase_price", 0))}" '
                f'data-min-max-units="{int(row.get("min_max_total_units_qty", 0))}" '
                f'data-price-suspicious="{int(suspicious_price)}">',
                f'<td class="checkbox-col"><input class="include-item" type="checkbox" {checked} '
                f'aria-label="Uwzględnij {sku}"></td>',
                f'<td><strong>{sku}</strong><br>{html.escape(str(row.get("product_name", "")))}'
                f'{recent_badge}{price_warning}</td>',
                f"<td>{stock:g} {unit}</td>",
                f"<td>{html.escape(_sales_summary(row))}</td>",
                "" if live else (
                    f'<td>{float(row.get("margin_14d_pct", 0)):.1f}% / '
                    f'{annual_text}</td>'
                ),
                f'<td class="stock-days {stock_class}">{stock_text}<br>'
                f'<small>{lead_source}: {lead_time} dni</small>{risk}</td>',
                f"<td>{transit}</td>",
                "" if live else f"<td>{pack_size} szt./kart.</td>",
                f'<td><input class="quantity{" cartons" if not live else ""}" type="number" min="0" step="1" '
                f'value="{quantity}" aria-label="{input_label} dla {sku}">'
                f'<span class="print-value">{quantity}</span>{" " + unit if live else ""}</td>',
                "" if live else '<td class="units"></td>',
                '<td class="line-value"></td>',
                f'<td><span class="badge suggestion-{priority_class}">'
                f"{html.escape(priority_label(row))}</span></td>",
                f'<td><span class="rationale-short">{reason_short}</span>'
                f'<details class="reason-details"><summary>Dlaczego?</summary>'
                f'<div>{reason_detailed}</div></details></td>',
                "</tr>",
            )
        )

    blocks.append("</tbody></table></div>")
    return "".join(blocks)


def _warehouse_file_token(warehouse: str) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "-", warehouse.strip()).strip(".-_")
    return token[:48] or "warehouse"


def generate_html_report(
    candidates: Iterable[dict[str, Any]],
    analyses: Iterable[dict[str, Any]],
    supplier_summary: dict[str, dict[str, Any]],
    output_dir: str | Path = "output",
    report_date: date | None = None,
    *,
    preview: bool = False,
    warehouse: str = "",
) -> tuple[Path, list[dict[str, Any]]]:
    """Generate a single-file Polish report without external assets."""

    report_date = report_date or date.today()
    rows = build_report_rows(candidates, analyses)
    live = any(row.get("navireo") for row in rows)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    file_token = f"_{_warehouse_file_token(warehouse)}" if warehouse else ""
    file_path = output_path / f"zamowienie{file_token}_{report_date.isoformat()}.html"

    urgent: list[dict[str, Any]] = []
    regular: list[dict[str, Any]] = []
    wait: list[dict[str, Any]] = []
    for row in rows:
        if row.get("shortage_before_delivery", 0) > 0:
            urgent.append(row)
        else:
            regular.append(row)

    groups = [
        ("urgent", "Pilne: ryzyko braku", urgent),
        ("buy", "Pozostałe do zakupu" if urgent else "Do zakupu", regular),
        ("wait", "Propozycja: poczekaj", wait),
    ]
    supplier_blocks: list[str] = []
    for section_id, title, items in groups:
        if not items:
            continue
        heading = f"{title} ({len(items)})"
        if section_id == "wait":
            supplier_blocks.append(f'<details class="group" id="wait"><summary>{heading}</summary>')
        else:
            supplier_blocks.append(f'<section id="{section_id}"><h2>{heading}</h2>')
        for supplier in sorted({str(row["supplier_name"]) for row in items}):
            part = [row for row in items if row["supplier_name"] == supplier]
            part.sort(key=lambda r: r["priority"] != "PILNE")
            supplier_blocks.append(
                f'<section class="supplier" data-supplier="{html.escape(supplier, quote=True)}">'
                f'<h3>{html.escape(supplier)} <span class="subtotal"></span></h3>'
            )
            if not live:
                minimum = supplier_summary.get(supplier, {}).get(
                    "minimum_order_value", part[0].get("supplier_min_order_value", 0)
                )
                supplier_blocks.append(
                    f'<div class="minimum" data-minimum="{float(minimum):.2f}"><div class="minimum-heading">'
                    '<span>Minimum u dostawcy</span><strong class="minimum-status"></strong></div>'
                    '<div class="progress"><div class="progress-bar"></div></div>'
                    '<div class="minimum-values"></div></div>'
                )
            if not live and section_id == "buy":
                paused = [row for row in part if not row["adjusted_cartons_qty"]]
                supplier_blocks.append(_render_table([row for row in part if row["adjusted_cartons_qty"]]))
                if paused:
                    supplier_blocks.append(
                        f'<details class="paused-items"><summary>Sugerowane do wstrzymania / '
                        f"sprawdzenia ({len(paused)})</summary>{_render_table(paused)}</details>"
                    )
            else:
                supplier_blocks.append(_render_table(part))
            supplier_blocks.append("</section>")
        supplier_blocks.append("</details>" if section_id == "wait" else "</section>")

    recently = any(bool(row.get("RECENTLY_RECOMMENDED")) for row in rows)
    warning = (
        "Brak pełnych danych o zamówieniach spoza systemu — sprawdź oznaczone pozycje."
        if recently
        else "Brak oznaczonych pozycji do sprawdzenia."
    )
    if live:
        warning = (
            "ERP obejmuje tylko część zamówień — brak ZD nie oznacza braku zamówienia, "
            "a obecność ZD nie oznacza towaru w drodze. "
            "Opakowania i minima logistyczne pracownik weryfikuje samodzielnie."
        )
        if any(row.get("margin_365d_pct") is None for row in rows):
            warning += " Marża roczna: brak danych; nie wykrywamy promocji."
    comparison = ""
    if rows and rows[0].get("replenishment_mode") == "compare":
        cycle = int(rows[0]["order_cycle_days"])
        comparison = (
            f'<div class="summary-card"><strong>Obecny vs Min–Max D{cycle}</strong> '
            '<span id="basket-comparison"></span> · te same zaznaczone pozycje</div>'
        )
    title = "Propozycje zamówień"
    if preview:
        title = f"{title} — próbka ({len(rows)})"
    report_data = [
        {
            "sku": str(row["sku"]),
            "supplier_name": str(row["supplier_name"]),
            "product_name": str(row.get("product_name", "")),
            "unit": row.get("unit", ""),
        }
        for row in rows
    ]
    rows_json = json.dumps(report_data, ensure_ascii=False).replace("</", "<\\/")
    warehouse_notice = (
        f'<p class="warehouse-notice">Dane dotyczą wyłącznie magazynu: '
        f'{html.escape(warehouse)}</p>'
        if warehouse
        else ""
    )

    css = r"""
* { box-sizing: border-box; }
body { font-family: Arial, sans-serif; margin: 22px; color: #17212b; background: #fff; }
h1 { margin: 0; font-size: 23px; } h2 { margin: 0 0 12px; font-size: 18px; }
.toolbar { display: flex; gap: 8px; position: sticky; top: 0; background: white; padding: 12px 0; z-index: 2; }
.filters { display: flex; flex-wrap: wrap; gap: 12px; align-items: end; padding: 10px; background: #f4f6f8; border: 1px solid #cbd2d9; }
.filters label { display: grid; gap: 4px; font-size: 12px; font-weight: bold; }
.filters input, .filters select { min-height: 34px; padding: 5px; border: 1px solid #8793a0; background: white; color: #17212b; }
.filters .check-filter { display: flex; align-items: center; min-height: 34px; }
.warehouse-notice { font-weight: bold; color: #153852; }
button { border: 1px solid #697586; background: #f5f7fa; border-radius: 4px; padding: 8px 12px; cursor: pointer; color: #17212b; }
.summary { display: grid; grid-template-columns: repeat(3, minmax(150px, 1fr)); gap: 10px; margin: 16px 0; }
.summary-card { border: 1px solid #aeb8c2; padding: 10px; background: #f7f9fb; }
.warning { border-left: 4px solid #9a5b00; background: #fff7e8; padding: 9px 12px; margin: 12px 0; }
.supplier { margin-top: 18px; border: 1px solid #aeb8c2; padding: 12px; break-inside: avoid; }
.table-wrap { overflow-x: auto; } table { width: 100%; min-width: 1160px; border-collapse: collapse; table-layout: fixed; }
th, td { border: 1px solid #d5dbe1; padding: 6px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
th { background: #e9edf2; color: #17212b; font-size: 11px; }
td { font-size: 11px; } tr:nth-child(even) { background: #f8fafb; }
th:nth-child(1), td:nth-child(1) { width: 64px; } th:nth-child(2), td:nth-child(2) { width: 155px; }
th:nth-child(4), td:nth-child(4) { width: 150px; } th:nth-child(13), td:nth-child(13) { width: 220px; }
.cartons, .quantity { width: 70px; padding: 4px; } .progress { height: 9px; background: #e2e6ea; overflow: hidden; }
.suspicious-price, .price-warning { color: #8a3500; background: #fff0dc; font-size: 11px; }
.suspicious-price { display: inline-block; margin-top: 5px; padding: 3px; border: 1px solid #b66a24; }
.price-warning { margin-top: 8px; padding: 8px; border-left: 4px solid #b66a24; }
.progress-bar { height: 100%; width: 0; background: #32704b; }
.minimum { margin: 8px 0 12px; } .minimum-heading { display: flex; justify-content: space-between; margin-bottom: 5px; }
.minimum-values { margin-top: 5px; font-size: 12px; }
.badge, .recent-badge, .transit-check { display: inline-block; border: 1px solid #8995a1; padding: 2px 5px; font-size: 10px; font-weight: bold; }
.suggestion-urgent { background: #fce5e5; border-color: #a33535; }
.suggestion-standard { background: #e7f0e9; border-color: #55765f; }
.suggestion-promotion { background: #fff0d9; border-color: #9a5b00; }
.suggestion-transit, .transit-check, .recent-badge { background: #fff7e8; border-color: #9a5b00; }
.stock-days { font-weight: bold; white-space: nowrap; }
.stock-days small { font-weight: normal; display: inline-block; white-space: normal; }
#urgent > h2 { color: #9e1f1f; }
#urgent .disabled-row { opacity: 1; }
#urgent p { font-size: 13px; }
#basket-comparison { font-variant-numeric: tabular-nums; }
.below-lead { color: #9e1f1f; background: #fff0f0; }
.reason-details { margin-top: 5px; font-size: 10px; } .reason-details summary, .paused-items summary { cursor: pointer; font-weight: bold; }
.reason-details div { padding-top: 4px; } .paused-items { margin-top: 12px; border-top: 1px solid #c4cbd2; padding-top: 8px; }
.empty-state { color: #4b5563; font-size: 12px; } .disabled-row { opacity: .45; } .print-value { display: none; }
.live { max-width: 1580px; margin: 24px auto; padding: 0 16px; line-height: 1.4; }
.live h1 { color: #153852; } .live h2 { margin: 22px 0 0; }
.live h3 { margin: 0 0 10px; font-size: 15px; }
.live .supplier { margin: 12px 0; border-color: #c9d4dc; border-radius: 6px; }
.live .subtotal { float: right; font-variant-numeric: tabular-nums; color: #285649; }
.live .summary-card { border-color: #cad8df; background: #f3f7fa; color: #365268; font-size: 13px; border-radius: 5px; }
.live .summary-card div { font-size: 21px; color: #163750; font-weight: bold; }
.live .warning, .group p { font-size: 13px; }
.live .group { margin: 15px 0; border: 1px solid #b1c2ce; padding: 12px; border-radius: 6px; }
.live .group > summary { cursor: pointer; font-weight: bold; color: #153852; }
.live .disabled-row { opacity: 1; } .live tr.disabled-row td { background: #f6f8fa; }
.live table { min-width: 1100px; } .live td { font-size: 12px; }
.live th:nth-child(2), .live td:nth-child(2) { width: 16%; }
.live th:nth-child(3), .live td:nth-child(3) { width: 7%; }
.live th:nth-child(4), .live td:nth-child(4) { width: 12%; }
.live th:nth-child(6), .live td:nth-child(6) { width: 12%; }
.live th:last-child, .live td:last-child { width: 19%; }
.live .reason-details { font-size: 12px; } .live .reason-details summary { color: #215878; }
.live .quantity { width: 76px; padding: 4px; }
.live .toolbar { flex-wrap: wrap; }
.live .group, #urgent, #buy { scroll-margin-top: 100px; }
@media (max-width: 900px) { body { margin: 10px; } .summary { grid-template-columns: 1fr; } }
@media print {
  @page { size: A4 landscape; margin: 8mm; }
  body { margin: 0; font-size: 8px; } .toolbar, .filters, .checkbox-col { display: none !important; }
  details, details[open] { display: none !important; } tr.disabled-row { display: none !important; }
  .live #wait[open] { display: block !important; }
  .live #wait > summary, .live .supplier:not(:has(tr.item-row:not(.disabled-row))) { display: none; }
  #urgent .supplier { display: block; }
  #urgent tr[data-review="1"] { display: table-row !important; }
  input.quantity { display: none; } .print-value { display: inline; }
  .supplier { break-inside: avoid; margin-top: 8px; padding: 7px; }
  table, .live table { min-width: 0; } th, td, .live td { padding: 3px; font-size: 7px; }
  .live { padding: 0; margin: 0; }
}
"""

    js = r"""
const reportRows = JSON.parse(document.getElementById('report-rows').textContent);
const live = document.body.classList.contains('live');
function money(value) { return (value || 0).toLocaleString('pl-PL', { style: 'currency', currency: 'PLN' }); }
const supplierSelect = document.getElementById('supplier-filter');
const supplierCounts = new Map();
document.querySelectorAll('.item-row').forEach(row => {
  supplierCounts.set(row.dataset.supplier, (supplierCounts.get(row.dataset.supplier) || 0) + 1);
});
for (const [supplier, count] of [...supplierCounts].sort(([a], [b]) => a.localeCompare(b, 'pl'))) {
  const option = document.createElement('option');
  option.value = supplier;
  option.textContent = `${supplier} (${count})`;
  supplierSelect.append(option);
}
function quantityUnits(row) {
  const quantity = Math.max(0, Number(row.querySelector('.quantity').value || 0));
  return live ? quantity : quantity * Number(row.dataset.pack);
}
function applyFilters() {
  const supplier = supplierSelect.value;
  const search = document.getElementById('search-filter').value.trim().toLocaleLowerCase('pl-PL');
  const onlyOrder = document.getElementById('only-order').checked;
  document.querySelectorAll('.item-row').forEach(row => {
    const matchesSupplier = !supplier || row.dataset.supplier === supplier;
    const matchesText = !search || (row.dataset.sku + ' ' + row.dataset.name)
      .toLocaleLowerCase('pl-PL').includes(search);
    const matchesQuantity = !onlyOrder || quantityUnits(row) > 0;
    row.hidden = !(matchesSupplier && matchesText && matchesQuantity);
  });
  document.querySelectorAll('.supplier').forEach(section => {
    section.hidden = !section.querySelector('.item-row:not([hidden])');
  });
  document.querySelectorAll('#urgent, #buy, #wait').forEach(section => {
    section.hidden = !section.querySelector('.item-row:not([hidden])');
  });
  recalculate();
}
function recalculate() {
  let grandTotal = 0;
  let d7Total = 0;
  let orderUnits = 0;
  let d7Units = 0;
  let selected = 0;
  let uncertainPrices = 0;
  const supplierTotals = new Map();
  document.querySelectorAll('.supplier').forEach(section => {
    const supplier = section.dataset.supplier;
    let supplierTotal = 0;
    section.querySelectorAll('.item-row').forEach(row => {
      const checkbox = row.querySelector('.include-item');
      const input = row.querySelector('.quantity');
      const quantity = Math.max(0, Math.floor(Number(input.value || 0)));
      input.value = quantity;
      const pack = Number(row.dataset.pack);
      const units = live ? quantity : quantity * pack;
      const price = Number(row.dataset.price);
      const value = units * price;
      const alternativeUnits = Number(row.dataset.minMaxUnits);
      if (!live) row.querySelector('.units').textContent = units;
      row.querySelector('.line-value').textContent = money(value);
      row.querySelector('.print-value').textContent = quantity;
      row.classList.toggle('disabled-row', !checkbox.checked || units <= 0);
      if (!row.hidden && checkbox.checked && units > 0) {
        supplierTotal += value;
        grandTotal += value;
        orderUnits += units;
        d7Total += alternativeUnits * price;
        d7Units += alternativeUnits;
        supplierTotals.set(supplier, (supplierTotals.get(supplier) || 0) + value);
        selected++;
        if (row.dataset.priceSuspicious === '1') uncertainPrices++;
      }
    });
    if (live) section.querySelector('.subtotal').textContent = supplierTotal ? money(supplierTotal) : '';
  });
  document.querySelectorAll('.mock .supplier').forEach(section => {
    const supplierTotal = supplierTotals.get(section.dataset.supplier) || 0;
    const minimum = Number(section.querySelector('.minimum').dataset.minimum);
    const percent = minimum > 0 ? Math.min(100, supplierTotal / minimum * 100) : 100;
    section.querySelector('.progress-bar').style.width = percent + '%';
    const below = supplierTotal < minimum;
    section.querySelector('.minimum-status').textContent = below ? 'Poniżej minimum' : 'Minimum spełnione';
    section.querySelector('.minimum-values').textContent =
      'Wartość: ' + money(supplierTotal) + ' / Minimum: ' + money(minimum) +
      (below ? ' (brakuje ' + money(minimum - supplierTotal) + ')' : '');
  });
  const comparison = document.getElementById('basket-comparison');
  if (comparison) {
    comparison.textContent = `Obecny: ${orderUnits} szt. / ${money(grandTotal)} · D7: ${d7Units} szt. / ${money(d7Total)} · różnica: ${d7Units - orderUnits} szt. / ${money(d7Total - grandTotal)}`;
  }
  document.getElementById('global-total').textContent = money(grandTotal);
  document.getElementById('supplier-count').textContent = supplierTotals.size;
  document.getElementById('selected-count').textContent = selected;
  const priceWarning = document.getElementById('price-warning');
  priceWarning.hidden = uncertainPrices === 0;
  const priceItemWord = uncertainPrices === 1 ? 'pozycja'
    : uncertainPrices % 10 >= 2 && uncertainPrices % 10 <= 4
      && (uncertainPrices % 100 < 12 || uncertainPrices % 100 > 14) ? 'pozycje' : 'pozycji';
  priceWarning.textContent = uncertainPrices
    ? `Niepewna cena zakupu / możliwy gratis: ${uncertainPrices} ${priceItemWord} w koszyku.`
    : '';
}
supplierSelect.addEventListener('change', applyFilters);
document.getElementById('search-filter').addEventListener('input', applyFilters);
document.getElementById('only-order').addEventListener('change', applyFilters);
document.querySelectorAll('.include-item, .quantity').forEach(control => control.addEventListener('input', applyFilters));
document.querySelectorAll('.include-item').forEach(control => control.addEventListener('change', applyFilters));
function downloadCsv() {
  const header = ['Dostawca','Kod towaru','Nazwa','Ilość','Jednostka','Cena zakupu','Wartość netto'];
  const lines = [header];
  document.querySelectorAll('.item-row').forEach(row => {
    if (row.hidden || !row.querySelector('.include-item').checked) return;
    const source = reportRows.find(item => item.sku === row.dataset.sku);
    if (!source) return;
    const quantity = Math.max(0, Math.floor(Number(row.querySelector('.quantity').value || 0)));
    const units = live ? quantity : quantity * Number(row.dataset.pack);
    if (units <= 0) return;
    const price = Number(row.dataset.price);
    lines.push([source.supplier_name, source.sku, source.product_name, units, source.unit, price, units * price]
      .map(value => '"' + String(value).replaceAll('"','""') + '"'));
  });
  const blob = new Blob(['\ufeff' + lines.map(line => Array.isArray(line) ? line.join(',') : line).join('\n')], {type: 'text/csv;charset=utf-8'});
  const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'zamowienie_zaktualizowane.csv'; link.click(); URL.revokeObjectURL(link.href);
}
document.getElementById('print-report').addEventListener('click', () => window.print());
window.addEventListener('beforeprint', () => {
  const wait = document.getElementById('wait');
  if (wait && !wait.open && wait.querySelector('.item-row:not(.disabled-row)')) {
    wait.open = true;
    wait.dataset.printOpen = '1';
  }
});
window.addEventListener('afterprint', () => {
  const wait = document.querySelector('#wait[data-print-open]');
  if (wait) { wait.open = false; delete wait.dataset.printOpen; }
});
document.getElementById('download-csv').addEventListener('click', downloadCsv);
document.querySelectorAll('[data-group]').forEach(button => button.addEventListener('click', () => {
  const group = document.getElementById(button.dataset.group);
  if (group.tagName === 'DETAILS') group.open = true;
  group.scrollIntoView({block: 'start'});
}));
applyFilters();
"""

    shortcuts = ""
    if live:
        shortcuts = "".join(
            f'<button type="button" data-group="{key}">{name} ({len(items)})</button>'
            for key, name, items in groups if items
        )
    document = f"""<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} {report_date.isoformat()}</title><style>{css}</style></head>
<body class="{'live' if live else 'mock'}"><header><h1>{title} — {report_date.isoformat()}</h1>{warehouse_notice}</header>
<div class="filters" aria-label="Filtry raportu">
<label>Dostawca <select id="supplier-filter"><option value="">Wszyscy</option></select></label>
<label>Szukaj (nazwa / kod) <input id="search-filter" type="search" autocomplete="off"></label>
<label class="check-filter"><input id="only-order" type="checkbox"> Tylko do zamówienia (ilość &gt; 0)</label>
<label>Grupa / cecha <select disabled title="Czeka na weryfikację w Navireo"><option>czeka na weryfikację w Navireo</option></select></label>
</div>
<div class="toolbar">{shortcuts}<button id="print-report" type="button">Drukuj / Zapisz jako PDF</button><button id="download-csv" type="button">Pobierz zaktualizowany CSV</button></div>
<section class="summary"><div class="summary-card"><strong>Wartość netto koszyka (widoczny widok)</strong><div id="global-total">0 zł</div><div id="price-warning" class="price-warning" hidden></div></div><div class="summary-card"><strong>Liczba dostawców</strong><div id="supplier-count">0</div></div><div class="summary-card"><strong>Pozycje w koszyku</strong><div id="selected-count">0</div></div></section>
{comparison}
<div class="warning">{html.escape(warning)}</div>
<script type="application/json" id="report-rows">{rows_json}</script>
{''.join(supplier_blocks)}
<script>{js}</script></body></html>"""

    file_path.write_text(document, encoding="utf-8")
    return file_path, rows
