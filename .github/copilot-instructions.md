# Project Rules & Coding Standards

## Stack & Environment
- Python 3.11+, strict type hints (`typing`), `pydantic` v2 for config & structured outputs.
- Orchestration: `langgraph` (`StateGraph`).
- Data & Exports: `pandas`, `openpyxl`, `sqlalchemy` + `pyodbc` (MS SQL Server), `sqlite3` (local state/anti-spam).
- Testing: `pytest` (mandatory unit tests for deterministic math, pack rounding, MOQ, and anti-spam logic).
- Target runtime: Offline/intranet Windows Server via Windows Task Scheduler. Zero cloud dependencies except LLM API (OpenAI/Anthropic).

## Critical Constraints
1. **ERP is always read-only:** use only `SELECT` in the explicitly approved source database. NEVER change data, schema, permissions or configuration, run procedures or create temporary tables in ERP, even during diagnostics. Persist application state only in local SQLite. Deployment requires a dedicated, verified SELECT-only account, never an administrator.
2. **Zero PII:** Never send ERP identifiers, documents, supplier/customer details, raw names, prices or sales figures to external LLM APIs. Use anonymous qualitative cases and merge the results locally.
3. **File Locking & Idempotency:** Use a local lockfile + SQLite state DB (`data/state.db`) so concurrent runs cannot race or send duplicate notifications for the same day.
4. **Workflow:** Before modifying files across multiple modules, output a brief step-by-step plan first. Keep functions small, pure, and testable.