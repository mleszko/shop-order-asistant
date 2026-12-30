from __future__ import annotations

import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from outputs.html_builder import _warehouse_file_token, priority_label


def generate_excel_report(
    rows: Iterable[dict[str, Any]],
    supplier_summary: dict[str, dict[str, Any]],
    output_dir: str | Path = "output",
    report_date: date | None = None,
    *,
    preview: bool = False,
    warehouse: str = "",
) -> Path:
    """Generate a Polish workbook with overall and per-supplier sheets."""

    report_date = report_date or date.today()
    rows = list(rows)
    live = any(row.get("navireo") for row in rows)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    file_token = f"_{_warehouse_file_token(warehouse)}" if warehouse else ""
    file_path = output_path / f"zamowienie{file_token}_{report_date.isoformat()}.xlsx"

    workbook = Workbook()
    overall = workbook.active
    overall.title = "Zbiorczy"
    if preview:
        overall.title = f"Próbka - {len(rows)} pozycji"

    headers = [
        "Dostawca", "SKU", "Nazwa", "Kategoria", "Kartony", "Szt. w kartonie",
        "Suma sztuk", "Cena zakupu", "Wartość netto", "Marża 14d %",
        "Marża 365d %", "Priorytet AI", "Uzasadnienie", "Status MOQ",
    ]
    if live:
        headers = [
            "Dostawca", "Kod towaru", "Nazwa", "Sugestia", "Ilość do zakupu", "Jednostka",
            "Cena zakupu", "Wartość netto", "Stan", "Sprzedaż 14 dni", "Sprzedaż 30 dni",
            "Sprzedaż 365 dni", "Czas dostawy (dni)", "Źródło terminu", "Data ostatniego ZD",
            "Uzasadnienie", "Dlaczego?",
        ]
    overall.append(headers)

    suppliers = sorted({str(row["supplier_name"]) for row in rows})
    for supplier in suppliers:
        sheet_name = supplier[:31].replace("*", " ").replace("?", " ").replace("/", " ").replace("\\", " ").replace("[", " ").replace("]", " ").replace(":", " ")
        if sheet_name in workbook.sheetnames:
            sheet_name = f"{sheet_name[:27]}-{len(workbook.sheetnames)}"
        sheet = workbook.create_sheet(sheet_name)
        sheet.append(headers)

        supplier_rows = [row for row in rows if str(row["supplier_name"]) == supplier]
        summary = supplier_summary.get(supplier, {})
        status = "Poniżej minimum logistycznego (brakuje " + f"{float(summary.get('missing_amount', 0)):,.2f}".replace(",", " ").replace(".", ",") + " zł)" if summary.get("BELOW_MOQ") else "Minimum logistyczne osiągnięte"

        for row in supplier_rows:
            data = _navireo_row(row) if live else _excel_row(row, status)
            overall.append(data)
            sheet.append(data)

        if not live:
            sheet.append([])
            sheet.append(["Podsumowanie MOQ", status, "Wartość zamówienia", summary.get("order_value", 0), "Minimum", summary.get("minimum_order_value", 0)])

    for sheet in workbook.worksheets:
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
            cell.alignment = Alignment(horizontal="center")
        sheet.freeze_panes = "A2"
        if live:
            sheet.auto_filter.ref = sheet.dimensions
            for cells in sheet.iter_rows(min_row=2):
                for cell in cells[6:8]:
                    cell.number_format = '#,##0.00 "zł"'
                for cell in cells[17:]:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
                sheet.row_dimensions[cells[0].row].height = 75
        for column in sheet.columns:
            max_length = max(len(str(cell.value or "")) for cell in column)
            column_letter = column[0].column_letter
            sheet.column_dimensions[column_letter].width = min(max(max_length + 2, 12), 45)

    workbook.save(file_path)
    return file_path


def _navireo_row(row: dict[str, Any]) -> list[Any]:
    units = row["adjusted_units_qty"]
    return [
        row["supplier_name"], row["sku"], row["product_name"], priority_label(row),
        units, row["unit"], row["last_purchase_price"], round(units * row["last_purchase_price"], 2),
        row["current_stock"], row["sales_14d"], row["sales_30d"], row["sales_365d"],
        row["lead_time_days"], "Założony" if row["estimated_lead_time"] else "Potwierdzony z ERP",
        row.get("last_zd_date") or "Brak danych",
        row["rationale_short"], row["rationale_detailed"],
    ]


def _excel_row(row: dict[str, Any], status: str) -> list[Any]:
    cartons = int(row["adjusted_cartons_qty"])
    pack = int(row["pack_size"])
    units = cartons * pack
    price = float(row["last_purchase_price"])
    return [
        str(row["supplier_name"]), str(row["sku"]), str(row["product_name"]),
        str(row["category"]), cartons, pack, units, price, units * price,
        float(row["margin_14d_pct"]), row.get("margin_365d_pct"),
        str(row["priority"]),
        str(row.get("rationale_short", row.get("rationale", ""))),
        status,
    ]


def send_smtp_summary(
    settings: Any,
    html_path: Path,
    xlsx_path: Path,
    report_date: date | None = None,
) -> None:
    """Send a Polish HTML summary with the HTML link and XLSX attachment."""

    report_date = report_date or date.today()
    if not settings.smtp_host:
        raise RuntimeError("SMTP_HOST nie jest skonfigurowane")

    if not settings.smtp_to:
        raise RuntimeError("SMTP_TO nie jest skonfigurowane")

    message = EmailMessage()
    message["Subject"] = f"Zamówienie zakupowe — {report_date.isoformat()}"
    message["To"] = settings.smtp_to
    if settings.smtp_from:
        message["From"] = settings.smtp_from
    message.set_content(
        f"Wygenerowano raport zamówienia: {html_path}\n"
        "W załączeniu znajduje się skoroszyt XLSX."
    )
    message.add_alternative(
        f"<html><body><p>Wygenerowano raport zamówienia.</p><p><a href=\"{html_path.as_uri()}\">Otwórz raport HTML</a></p><p>Załącznik: {xlsx_path.name}</p></body></html>",
        subtype="html",
    )
    message.add_attachment(
        xlsx_path.read_bytes(),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=xlsx_path.name,
    )

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        if settings.smtp_user:
            smtp.starttls()
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(message)
