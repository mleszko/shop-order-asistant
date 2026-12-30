from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None


if load_dotenv is not None:
    load_dotenv()


ReplenishmentMode = Literal["legacy", "compare", "min_max"]


class Settings(BaseModel):
    """Application configuration loaded from environment variables."""

    erp_connection_string: str = Field(default="")
    erp_allowed_database: str = Field(default="")
    erp_warehouse: str = Field(default="")
    smtp_host: str = Field(default="")
    smtp_port: int = Field(default=25, ge=1, le=65535)
    smtp_user: str = Field(default="")
    smtp_password: str = Field(default="")
    smtp_from: str = Field(default="")
    smtp_to: str = Field(default="")
    sql_connection_timeout: int = Field(default=60, ge=1)
    sql_query_timeout: int = Field(default=60, ge=1)
    max_llm_candidates: int = Field(default=100, ge=1)
    safety_multiplier: float = Field(default=1.5, gt=0, allow_inf_nan=False)
    order_cycle_days: int = Field(default=14, ge=0)
    order_grace_days: int = Field(default=7, ge=0)
    replenishment_mode: ReplenishmentMode = "compare"
    sql_encrypt: bool = True
    sql_trust_server_certificate: bool = False
    llm_api_key: str = ""
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "anthropic/claude-sonnet-5.6"
    llm_reasoning_effort: Literal["none", "low", "medium", "high"] = "low"
    llm_fallback_input_usd_per_million: float = Field(default=0.10, ge=0)
    llm_fallback_output_usd_per_million: float = Field(default=0.50, ge=0)
    llm_sonnet_input_usd_per_million: float = Field(default=2.00, ge=0)
    llm_sonnet_output_usd_per_million: float = Field(default=10.00, ge=0)


def _odbc_value(value: str) -> str:
    """Brace-quote an ODBC value, escaping closing braces as required by ODBC."""

    return "{" + value.replace("}", "}}") + "}"


def _sql_connection_string() -> str:
    sql_password = os.getenv("SQL_PASS", "")
    server = os.getenv("DB_SERVER", "")
    database = os.getenv("DB_NAME", "")

    if sql_password and server and database:
        port = os.getenv("DB_PORT", "1433")
        driver = os.getenv("SQL_DRIVER") or os.getenv("DB_DRIVER", "ODBC Driver 18 for SQL Server")
        # Do not fall back to DB_USER: older local configs may contain an admin login.
        user = os.getenv("SQL_USER", "")
        if not user:
            raise ValueError("SQL_USER must be configured")
        encrypt = os.getenv("SQL_ENCRYPT", "yes").strip().lower()
        trust_certificate = os.getenv("SQL_TRUST_SERVER_CERTIFICATE", "no").strip().lower()
        if encrypt not in {"yes", "no"} or trust_certificate not in {"yes", "no"}:
            raise ValueError("SQL_ENCRYPT and SQL_TRUST_SERVER_CERTIFICATE must be yes or no")

        parts = [
            f"DRIVER={_odbc_value(driver)}",
            f"SERVER={_odbc_value(f'{server},{port}')}",
            f"DATABASE={_odbc_value(database)}",
            f"UID={_odbc_value(user)}",
            f"PWD={_odbc_value(sql_password)}",
        ]
        if driver.casefold() == "freetds":
            parts.extend(
                (
                    f"TDS_Version={os.getenv('SQL_TDS_VERSION', '7.4')}",
                    f"Encryption={'request' if encrypt == 'yes' else 'off'}",
                )
            )
        else:
            parts.extend((f"Encrypt={encrypt}", f"TrustServerCertificate={trust_certificate}"))
        return ";".join(parts)

    return os.getenv("ERP_CONNECTION_STRING") or os.getenv("SQL_CONNECTION_STRING") or ""


def load_settings() -> Settings:
    """Load configuration without executing any ERP operation."""

    replenishment_mode = os.getenv("REPLENISHMENT_MODE", "compare").strip().lower()
    if replenishment_mode not in {"legacy", "compare", "min_max"}:
        raise ValueError("REPLENISHMENT_MODE must be legacy, compare, or min_max")
    reasoning_effort = os.getenv("LLM_REASONING_EFFORT", "low").strip().lower()
    if reasoning_effort not in {"none", "low", "medium", "high"}:
        raise ValueError("LLM_REASONING_EFFORT must be none, low, medium, or high")
    openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "")
    openai_fallback = os.getenv("OPENAI_API_KEY", "")
    if not openrouter_api_key and openai_fallback.startswith("sk-or-v1-"):
        openrouter_api_key = openai_fallback

    return Settings(
        erp_connection_string=(
            _sql_connection_string()
        ),
        erp_allowed_database=os.getenv("ERP_ALLOWED_DATABASE", "").strip(),
        erp_warehouse=os.getenv("ERP_WAREHOUSE", "").strip(),
        smtp_host=os.getenv("SMTP_HOST", ""),
        smtp_port=int(os.getenv("SMTP_PORT", "25")),
        smtp_user=os.getenv("SMTP_USER", ""),
        smtp_password=os.getenv("SMTP_PASSWORD", ""),
        smtp_from=os.getenv("SMTP_FROM", ""),
        smtp_to=os.getenv("SMTP_TO", ""),
        sql_connection_timeout=int(os.getenv("SQL_CONNECTION_TIMEOUT", "60")),
        sql_query_timeout=int(os.getenv("SQL_QUERY_TIMEOUT", "60")),
        max_llm_candidates=int(os.getenv("MAX_LLM_CANDIDATES", "100")),
        safety_multiplier=float(os.getenv("SAFETY_MULTIPLIER", "1.5")),
        order_cycle_days=int(os.getenv("ORDER_CYCLE_DAYS", "14")),
        order_grace_days=int(os.getenv("ORDER_GRACE_DAYS", "7")),
        replenishment_mode=replenishment_mode,
        sql_encrypt=os.getenv("SQL_ENCRYPT", "yes").strip().lower() == "yes",
        sql_trust_server_certificate=os.getenv("SQL_TRUST_SERVER_CERTIFICATE", "no").strip().lower() == "yes",
        llm_api_key=openrouter_api_key,
        llm_base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        llm_model=os.getenv("LLM_MODEL", "anthropic/claude-sonnet-5.6"),
        llm_reasoning_effort=reasoning_effort,
        llm_fallback_input_usd_per_million=float(os.getenv("LLM_FALLBACK_INPUT_USD_PER_MILLION", "0.10")),
        llm_fallback_output_usd_per_million=float(os.getenv("LLM_FALLBACK_OUTPUT_USD_PER_MILLION", "0.50")),
        llm_sonnet_input_usd_per_million=float(os.getenv("LLM_SONNET_INPUT_USD_PER_MILLION", "2.00")),
        llm_sonnet_output_usd_per_million=float(os.getenv("LLM_SONNET_OUTPUT_USD_PER_MILLION", "10.00")),
    )
