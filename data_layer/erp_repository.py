from __future__ import annotations

import logging
import os
import re
import tempfile
from contextlib import contextmanager, nullcontext
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator

import pandas as pd

from storage.order_history import OrderLine

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _read_select(path: Path) -> str:
    query = path.read_text(encoding="utf-8").strip().removesuffix(";")
    if not re.match(r"SELECT\b", query, re.I) or re.search(
        r";|--|/\*|\b(?:INTO|INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|EXEC(?:UTE)?|"
        r"USE|GRANT|REVOKE|DENY|OPENROWSET|OPENQUERY|OPENDATASOURCE|NEXT\s+VALUE)\b",
        query, re.I,
    ):
        raise ValueError("ERP: wymagany pojedynczy SELECT bez zapisu")
    return query


def order_evidence(lines: Iterable[OrderLine]) -> dict[int, dict[str, Any]]:
    """A later receipt is not proof that it settles an order."""
    latest_receipts: dict[tuple[int, int, int], date] = {}
    orders: dict[int, list[OrderLine]] = {}
    for line in lines:
        if line.kind == "ZD":
            orders.setdefault(line.product_id, []).append(line)
        elif line.kind == "PZ" and line.supplier_id:
            key = (line.warehouse_id, line.product_id, line.supplier_id)
            latest_receipts[key] = max(latest_receipts.get(key, date.min), line.issued_on)

    result: dict[int, dict[str, Any]] = {}
    for product_id, purchases in orders.items():
        latest = max(line.issued_on for line in purchases)
        receipt = max((
            latest_receipts.get((line.warehouse_id, product_id, line.supplier_id), date.min)
            for line in purchases if line.issued_on == latest and line.supplier_id
        ), default=date.min)
        result[product_id] = {
            "zd_qty_90d": float(sum(line.qty for line in purchases)),
            "last_zd_date": latest.isoformat(),
            "later_pz_date": receipt.isoformat() if receipt > latest else "",
        }
    return result


@contextmanager
def _freetds_timeout_config(connection_timeout: int, query_timeout: int) -> Iterator[None]:
    previous_config = os.environ.get("FREETDSCONF")
    with tempfile.TemporaryDirectory(prefix="po-freetds-") as temp_directory:
        config_path = Path(temp_directory) / "freetds.conf"
        config_path.write_text(
            "[global]\n"
            f"\tconnect timeout = {connection_timeout}\n"
            f"\ttimeout = {query_timeout}\n",
            encoding="ascii",
        )
        os.environ["FREETDSCONF"] = str(config_path)
        try:
            yield
        finally:
            if previous_config is None:
                os.environ.pop("FREETDSCONF", None)
            else:
                os.environ["FREETDSCONF"] = previous_config


EXPECTED_COLUMNS: tuple[str, ...] = (
    "sku",
    "product_name",
    "category",
    "supplier_name",
    "current_stock",
    "sales_14d",
    "sales_30d",
    "sales_365d",
    "sales_yoy_window",
    "last_purchase_price",
    "regular_sale_price",
    "avg_sale_price_14d",
    "margin_14d_pct",
    "margin_365d_pct",
    "pack_size",
    "lead_time_days",
    "supplier_min_order_value",
)


def generate_mock_data() -> list[dict[str, Any]]:
    """Generate 25 realistic records for rugs and seasonal goods."""

    records: list[dict[str, Any]] = []

    rugs = [
        ("DYW-001", "Dywan Shaggy szary 160x230", "caloroczny", "Dywany EuroMax", 18, 22, 48, 560, 540, 89.90, 129.90, 119.90, 28.0, 34.0, 6, 14, 1200.0),
        ("DYW-002", "Dywan nowoczesny beż 200x290", "caloroczny", "Dywany EuroMax", 12, 16, 35, 430, 410, 149.00, 199.00, 189.00, 25.0, 31.0, 6, 21, 1800.0),
        ("DYW-003", "Dywan outdoor zielony 120x170", "wiosna_ogrod", "TexHome Import", 8, 19, 41, 390, 360, 69.00, 99.00, 89.90, 22.0, 30.0, 6, 10, 1000.0),
        ("DYW-004", "Dywan dziecięcy mapa świata", "caloroczny", "Mata & Co", 6, 14, 27, 310, 330, 79.90, 119.90, 109.90, 20.0, 29.0, 6, 14, 900.0),
        ("DYW-005", "Dywan boho kremowy 160x230", "caloroczny", "Dywany EuroMax", 24, 10, 24, 280, 275, 119.00, 169.00, 159.00, 32.0, 33.0, 6, 21, 1800.0),
        ("DYW-006", "Dywan jasny geometryczny 80x150", "caloroczny", "TexHome Import", 30, 13, 31, 370, 350, 45.00, 69.90, 64.90, 27.0, 32.0, 6, 10, 1000.0),
        ("DYW-007", "Dywan letni imitacja sizalu", "lato_upaly", "Mata & Co", 5, 21, 38, 520, 480, 58.00, 89.90, 79.90, 18.0, 30.0, 6, 14, 900.0),
        ("DYW-008", "Dywan wełniany czerwony 200x300", "caloroczny", "Premium Rugs", 4, 8, 20, 240, 250, 240.00, 349.00, 339.00, 35.0, 36.0, 2, 28, 2500.0),
        ("DYW-009", "Dywan zewnętrzny szary 150x220", "wiosna_ogrod", "TexHome Import", 11, 17, 36, 410, 390, 75.00, 109.90, 99.90, 21.0, 29.0, 6, 10, 1000.0),
        ("DYW-010", "Dywan rabbit antracyt 120x170", "zima", "Dywany EuroMax", 9, 12, 29, 340, 325, 99.00, 149.90, 139.90, 26.0, 32.0, 6, 21, 1200.0),
    ]

    seasonal = [
        ("SEA-001", "Mata ogrodowa balkonowa 50x80", "wiosna_ogrod", "Ogród & Taras", 14, 20, 44, 480, 460, 18.00, 29.90, 27.90, 24.0, 31.0, 12, 7, 800.0),
        ("SEA-002", "Dywanik lato palmy 60x100", "lato_upaly", "Mata & Co", 7, 18, 35, 380, 400, 22.00, 39.90, 34.90, 17.0, 29.0, 6, 14, 900.0),
        ("SEA-003", "Narzuta pikowana wielkanocny wzór", "wielkanoc", "Dom sezonowy", 3, 25, 42, 210, 190, 35.00, 59.90, 49.90, 16.0, 28.0, 6, 12, 750.0),
        ("SEA-004", "Podkładka stołowa wielkanoc 4szt", "wielkanoc", "Dom sezonowy", 18, 26, 51, 240, 225, 14.00, 24.90, 21.90, 19.0, 27.0, 12, 12, 750.0),
        ("SEA-005", "Ozdoba ogrodowa mata brzoza", "wiosna_ogrod", "Ogród & Taras", 2, 15, 33, 360, 340, 28.00, 49.90, 44.90, 20.0, 30.0, 6, 7, 800.0),
        ("SEA-006", "Koc piknikowy zimowy 150x200", "zima", "Dom sezonowy", 16, 11, 25, 300, 310, 42.00, 69.90, 67.90, 33.0, 34.0, 6, 12, 750.0),
        ("SEA-007", "Dywanik łazienkowy tropikalny", "lato_upaly", "Mata & Co", 20, 9, 22, 260, 270, 24.00, 44.90, 42.90, 31.0, 32.0, 6, 14, 900.0),
        ("SEA-008", "Mata pod donicę dekoracyjna", "wiosna_ogrod", "Ogród & Taras", 32, 7, 18, 220, 215, 12.00, 19.90, 18.90, 29.0, 30.0, 12, 7, 800.0),
        ("SEA-009", "Bieżnik wielkanocny haftowany", "wielkanoc", "Dom sezonowy", 1, 23, 39, 205, 180, 19.00, 34.90, 29.90, 15.0, 27.0, 6, 12, 750.0),
        ("SEA-010", "Mata chłodząca pod wannę", "lato_upaly", "Dom sezonowy", 10, 13, 28, 290, 300, 31.00, 49.90, 47.90, 23.0, 29.0, 6, 12, 750.0),
        ("SEA-011", "Dywanik wejściowy śnieżynki", "zima", "Ogród & Taras", 13, 16, 32, 350, 360, 26.00, 44.90, 39.90, 18.0, 31.0, 6, 7, 800.0),
        ("SEA-012", "Poduszka ogrodowa ocynkowana", "wiosna_ogrod", "Ogród & Taras", 22, 12, 27, 330, 320, 38.00, 59.90, 56.90, 27.0, 30.0, 12, 7, 800.0),
        ("SEA-013", "Mata kamienna chłodząca", "lato_upaly", "Mata & Co", 6, 17, 31, 370, 350, 27.00, 49.90, 44.90, 16.0, 28.0, 6, 14, 900.0),
        ("SEA-014", "Dywanik zajączki wielkanocny", "wielkanoc", "Dom sezonowy", 4, 28, 46, 225, 210, 16.00, 29.90, 24.90, 14.0, 26.0, 12, 12, 750.0),
        ("SEA-015", "Naroznik dywanik zimowy 80x150", "zima", "Premium Rugs", 8, 14, 30, 320, 315, 52.00, 79.90, 74.90, 24.0, 33.0, 6, 28, 2500.0),
    ]

    for row in rugs + seasonal:
        (
            sku,
            product_name,
            category,
            supplier_name,
            current_stock,
            sales_14d,
            sales_30d,
            sales_365d,
            sales_yoy_window,
            last_purchase_price,
            regular_sale_price,
            avg_sale_price_14d,
            margin_14d_pct,
            margin_365d_pct,
            pack_size,
            lead_time_days,
            supplier_min_order_value,
        ) = row
        records.append(
            {
                "sku": sku,
                "product_name": product_name,
                "category": category,
                "supplier_name": supplier_name,
                "current_stock": current_stock,
                "sales_14d": sales_14d,
                "sales_30d": sales_30d,
                "sales_365d": sales_365d,
                "sales_yoy_window": sales_yoy_window,
                "last_purchase_price": last_purchase_price,
                "regular_sale_price": regular_sale_price,
                "avg_sale_price_14d": avg_sale_price_14d,
                "margin_14d_pct": margin_14d_pct,
                "margin_365d_pct": margin_365d_pct,
                "pack_size": pack_size,
                "lead_time_days": lead_time_days,
                "supplier_min_order_value": supplier_min_order_value,
            }
        )

    return records


class ERPRepository:
    """Read-only repository for aggregated ERP inventory metrics.

    This repository exposes query-safe methods suitable for later registration
    as Text-to-SQL agent tools. It never sends PII or executes ERP mutations.
    """

    @classmethod
    def schema_metadata(cls) -> dict[str, dict[str, str]]:
        """Return descriptions for inventory columns used by agents and tools."""

        descriptions = {
            "sku": "Unikalny kod towaru",
            "product_name": "Nazwa towaru bez danych osobowych",
            "category": "caloroczny lub kategoria sezonowa",
            "supplier_name": "Nazwisko dostawcy/identyfikator dostawcy",
            "current_stock": "Bieżący stan magazynowy",
            "sales_14d": "Sprzedaż z ostatnich 14 dni",
            "sales_30d": "Sprzedaż z ostatnich 30 dni",
            "sales_365d": "Sprzedaż z ostatnich 365 dni",
            "sales_yoy_window": "Sprzedaż w analogicznym oknie YoY",
            "last_purchase_price": "Cena ostatniego zakupu netto",
            "regular_sale_price": "Regularna cena sprzedaży",
            "avg_sale_price_14d": "Średnia cena sprzedaży 14 dni",
            "margin_14d_pct": "Marża procentowa 14 dni",
            "margin_365d_pct": "Historyczna marża roczna",
            "pack_size": "Liczba sztuk w kartonie",
            "lead_time_days": "Czas dostawy w dniach",
            "supplier_min_order_value": "Minimalna wartość zamówienia dostawcy",
        }
        return {column: {"description": descriptions[column], "type": "float|int|string"} for column in EXPECTED_COLUMNS}

    @staticmethod
    def map_navireo_rows(
        rows: Iterable[dict[str, Any]] | pd.DataFrame, lines: Iterable[OrderLine] = (),
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Map Navireo inventory and the current warehouse order history.

        Missing operational fields receive documented defaults: pack_size=1,
        supplier_min_order_value=0, lead_time_days=7, and no artificial margin data.
        """

        frame = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(list(rows))
        evidence = order_evidence(lines)
        defaulted_fields: list[str] = []

        def value(row: pd.Series, column: str, default: Any = 0) -> Any:
            if column not in frame.columns:
                return default
            raw = row[column]
            return default if pd.isna(raw) else raw

        records: list[dict[str, Any]] = []
        for _, row in frame.iterrows():
            order = evidence.get(int(value(row, "TowarId")), {})
            lead_days = int(value(row, "Czas dostawy"))
            purchase_price = float(value(row, "Ostatnia cena zakupu netto", 0.0))
            avg_sale_price_14d = float(value(row, "Średnia cena sprzedaży netto 14 dni", purchase_price))
            margin_14d = ((avg_sale_price_14d - purchase_price) / avg_sale_price_14d * 100.0) if avg_sale_price_14d else 0.0

            record = {
                "navireo": True,
                "unit": str(value(row, "Jednostka", "j.m.")),
                "zd_qty_90d": float(order.get("zd_qty_90d", value(row, "Ilość zamówiona (ZD)"))),
                "last_zd_date": order.get("last_zd_date", ""),
                "later_pz_date": order.get("later_pz_date", ""),
                "sku": str(value(row, "SKU", "")),
                "product_name": str(value(row, "Nazwa", "")),
                "category": "caloroczny",
                "supplier_name": str(value(row, "Dostawca", "Nieznany dostawca") or "Nieznany dostawca"),
                "current_stock": float(value(row, "Stan obecny", 0.0)),
                "sales_14d": float(value(row, "Sprzedaż 14 dni", 0.0)),
                "sales_30d": float(value(row, "Sprzedaż 30 dni", 0.0)),
                "sales_365d": float(value(row, "Sprzedaż 365 dni", 0.0)),
                "sales_yoy_window": float(value(row, "Sprzedaż 365 dni", 0.0)),
                "last_purchase_price": purchase_price,
                "regular_sale_price": avg_sale_price_14d,
                "avg_sale_price_14d": avg_sale_price_14d,
                "margin_14d_pct": round(margin_14d, 4),
                "margin_365d_pct": None,
                "pack_size": 1,
                "lead_time_days": lead_days if lead_days > 0 else 7,
                "estimated_lead_time": lead_days <= 0,
                "supplier_min_order_value": 0.0,
            }
            records.append(record)

        defaulted_fields = [
            "category=caloroczny",
            "sales_yoy_window=sales_365d",
            "regular_sale_price=avg_sale_price_14d",
            "margin_14d_pct=derived_from_purchase_and_14d_sale",
            "margin_365d_pct=unavailable",
            "pack_size=1",
            "lead_time_days=7",
            "supplier_min_order_value=0.0",
        ]
        logger.info("Navireo mapping applied defaults: %s", ", ".join(defaulted_fields))
        return records, defaulted_fields

    def __init__(self, mock: bool = False, query_path: str | Path = PROJECT_ROOT / "query.sql", connection_timeout: int = 60, query_timeout: int = 60, connection_string: str = "", allowed_database: str = "", warehouse: str = "") -> None:
        self.mock = mock
        self.query_path = Path(query_path)
        self.connection_timeout = connection_timeout
        self.query_timeout = query_timeout
        self.connection_string = connection_string
        self.allowed_database = allowed_database
        self.warehouse = warehouse
        self.order_lines: list[OrderLine] = []

    def fetch_inventory(self) -> list[dict[str, Any]]:
        """Fetch aggregated read-only inventory rows; mock mode uses synthetic ERP data."""

        if self.mock:
            return generate_mock_data()

        query = _read_select(self.query_path)
        orders_query = _read_select(PROJECT_ROOT / "orders.sql")

        if not getattr(self, "connection_string", ""):
            raise RuntimeError("ERP_CONNECTION_STRING nie jest skonfigurowane")
        if not self.allowed_database or not self.warehouse:
            raise ValueError("Skonfiguruj ERP_ALLOWED_DATABASE i ERP_WAREHOUSE przed odczytem ERP")
        targets = re.findall(r"(?:^|;)\s*DATABASE\s*=\s*([^;]+)", self.connection_string, re.I)
        if len(targets) != 1 or targets[0].strip() not in (self.allowed_database, "{" + self.allowed_database + "}"):
            raise ValueError("DB_NAME nie odpowiada ERP_ALLOWED_DATABASE; nie połączono z ERP")
        if query.count("?") != 3 or orders_query.count("?") != 2:
            raise ValueError("Zapytania ERP muszą zawierać parametry magazynu")

        try:
            import pyodbc
        except ImportError as exc:
            raise RuntimeError("pyodbc is required for Navireo/MS SQL integration") from exc

        is_freetds = "DRIVER={FREETDS}" in self.connection_string.upper()
        timeout_context = (
            _freetds_timeout_config(self.connection_timeout, self.query_timeout)
            if is_freetds
            else nullcontext()
        )
        with timeout_context:
            connection = pyodbc.connect(
                self.connection_string, timeout=self.connection_timeout, readonly=True, autocommit=True,
            )
            cursor = connection.cursor()
            if hasattr(cursor, "timeout"):
                cursor.timeout = self.query_timeout
            elif not is_freetds:
                logger.warning("ODBC driver does not expose a per-query timeout")
            try:
                if cursor.execute("SELECT DB_NAME()").fetchval() != self.allowed_database:
                    raise ValueError("Nieoczekiwana baza ERP, przerwano odczyt")
                cursor.execute(query, self.warehouse, self.warehouse, self.warehouse)
                columns = [column[0] for column in cursor.description]
                rows = cursor.fetchall()
                frame = pd.DataFrame.from_records(rows, columns=columns)
                if frame["TowarId"].isna().any() or frame["SKU"].duplicated().any():
                    raise ValueError("Nie można jednoznacznie przypisać zamówień do towarów")
                cursor.execute(orders_query, self.warehouse, self.warehouse)
                self.order_lines = [
                    OrderLine(*row[:6], date.fromisoformat(str(row[6])), Decimal(row[7]))
                    for row in cursor
                ]
                records, defaulted_fields = self.map_navireo_rows(frame, self.order_lines)
                logger.info("Fetched %d Navireo rows; query timeout=%ds", len(records), self.query_timeout)
                if defaulted_fields:
                    logger.info("Defaulted Navireo fields: %s", ", ".join(defaulted_fields))
                return records
            finally:
                cursor.close()
                connection.close()

    def get_inventory(self) -> list[dict[str, Any]]:
        """Tool-friendly alias returning only aggregated SKU metrics without PII."""

        return self.fetch_inventory()


def load_mock_data() -> list[dict[str, Any]]:
    return generate_mock_data()


def get_erp_repository(mock: bool = False, connection_string: str = "", connection_timeout: int = 60, query_timeout: int = 60, allowed_database: str = "", warehouse: str = "") -> ERPRepository:
    return ERPRepository(
        mock=mock,
        connection_string=connection_string,
        connection_timeout=connection_timeout,
        query_timeout=query_timeout,
        allowed_database=allowed_database,
        warehouse=warehouse,
    )
