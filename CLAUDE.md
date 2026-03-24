# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
uv run streamlit run app.py
```

## Architecture

Three-file structure with clear separation of concerns:

- **`tiger_client.py`** — all Tiger Brokers API interaction. Creates `TigerOpenClientConfig` using `props_path` pointing to the repo root (where `tiger_openapi_config.properties` lives). `capture_snapshot()` is the main entry point: it calls `TradeClient` for positions and cash, `QuoteClient.get_financial_exchange_rate()` for the USDSGD rate, converts everything to SGD, and returns a `(snapshot_dict, positions_list)` tuple.

- **`database.py`** — SQLite persistence. `init_db()` creates `portfolio.db` in the repo root and returns a connection. Three tables: `snapshots` (one row per captured day), `positions` (many rows per snapshot, foreign-keyed to `snapshots.id`), and `bank_accounts` (manually maintained, not tied to snapshots). All monetary values stored in native currency with SGD as the display/aggregation currency.

- **`app.py`** — Streamlit UI. The SQLite connection is held in `@st.cache_resource` so it survives reruns. Overview and History tabs are wrapped in `@st.fragment(run_every=30)` for auto-refresh from SQLite every 30 seconds. Holdings tab is manual-only (button-triggered) to avoid hammering the Tiger API.

## Key design decisions

- **One snapshot per day** — enforced in the UI by comparing today's date against `get_latest_snapshot_date()`. No DB-level constraint; the check is in the sidebar button handler.
- **Gold ETFs are equities** — no special categorisation; all non-cash positions go into `equities_sgd`.
- **FX conversion** — `QuoteClient.get_financial_exchange_rate(['USD', 'SGD'], today)` returns a DataFrame where `value` = "units of that currency per 1 USD". USDSGD rate = `sgd_value / usd_value`. The last captured rate (from `get_last_usdsgd_rate()`) is reused for bank account USD→SGD conversion in the Overview, so no live API call is needed there.
- **Bank accounts are current-state only** — `bank_accounts` table is not versioned or snapshotted. `save_bank_accounts()` does a full DELETE + re-insert on every save. The Bank Accounts tab uses `st.data_editor` for inline add/edit/delete.
- **Net Worth = Tiger snapshot total + bank accounts total** — computed live in `overview_tab()` on every fragment refresh. Historical charts show Tiger portfolio only (bank account history is not tracked).
- **Read-only Tiger integration** — no trading operations anywhere. `TradeClient` is used only for `get_positions()` and `get_assets()`.
