# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
uv run streamlit run app.py
```

## Architecture

Four-file structure with clear separation of concerns:

- **`tiger_client.py`** — all Tiger Brokers API interaction. Creates `TigerOpenClientConfig` using `props_path` pointing to the repo root (where `tiger_openapi_config.properties` lives). `capture_snapshot()` is the main entry point: it calls `TradeClient` for positions and cash, `QuoteClient.get_financial_exchange_rate()` for the USDSGD rate, converts everything to SGD, and returns a `(snapshot_dict, positions_list)` tuple. `get_positions()` is used for live Holdings refresh.

- **`moomoo_client.py`** — all MooMoo (Futu) API interaction. Connects to Futu OpenD running locally at `127.0.0.1:11111`. `capture_snapshot()` queries SG-market positions and account info via `OpenSecTradeContext`, fetches USDSGD from the open.er-api.com public FX API (with a hardcoded fallback), and returns a `(snapshot_dict, positions_list)` tuple. `get_positions_live()` is used for live Holdings refresh.

- **`database.py`** — SQLite persistence. `init_db()` creates `portfolio.db` in the repo root and returns a connection. Three tables: `snapshots` (one row per broker per captured day, with a `broker` column defaulting to `'tiger'`), `positions` (many rows per snapshot, foreign-keyed to `snapshots.id`), and `bank_accounts` (manually maintained, not tied to snapshots). A migration in `init_db()` adds the `broker` column to existing DBs via `ALTER TABLE`. All monetary values stored in native currency with SGD as the display/aggregation currency. `get_combined_daily_totals()` sums both brokers together per date.

- **`app.py`** — Streamlit UI. Protected by a Google OAuth auth guard (`st.user`); allowed email is read from `.streamlit/secrets.toml` under `[auth]`. The SQLite connection is held in `@st.cache_resource` so it survives reruns. Overview and History tabs are wrapped in `@st.fragment(run_every=30)` for auto-refresh from SQLite every 30 seconds. Holdings tab has a `broker_holdings_fragment()` with `@st.fragment(run_every=30)` that auto-fetches Tiger and MooMoo positions on startup and every 30 seconds. CDP (SGX) section in Holdings is outside the fragment (manual only). Sidebar has a hide/show amounts toggle (`👁 Hide amounts` / `👁 Show amounts`) stored in `st.session_state["hide_amounts"]`; when active, all monetary metrics on the Overview show `****` and charts are hidden.

## Key design decisions

- **One snapshot per broker per day** — enforced in the UI by comparing today's date against `get_latest_snapshot_date(conn, broker=...)`. No DB-level constraint; the check is in the sidebar button handler.
- **Gold ETFs are equities** — no special categorisation; all non-cash positions go into `equities_sgd`.
- **Tiger FX conversion** — `QuoteClient.get_financial_exchange_rate(['USD', 'SGD'], today)` returns a DataFrame where `value` = "units of that currency per 1 USD". USDSGD rate = `sgd_value / usd_value`.
- **MooMoo FX conversion** — uses `open.er-api.com/v6/latest/USD` public API; falls back to a hardcoded constant if unreachable.
- **Bank accounts are current-state only** — `bank_accounts` table is not versioned or snapshotted. `save_bank_accounts()` does a full DELETE + re-insert on every save. The Bank Accounts tab uses `st.data_editor` for inline add/edit/delete.
- **Net Worth = combined broker snapshot total + bank accounts total** — computed live in `overview_tab()`. Historical charts use `get_combined_daily_totals()` which sums Tiger + MooMoo per date. Bank account history is not tracked.
- **Read-only broker integration** — no trading operations anywhere. Both clients use only read/query APIs.
- **Last captured USDSGD rate** — `get_last_usdsgd_rate()` returns the most recent rate across all brokers; reused for bank account USD→SGD conversion in the Overview so no live API call is needed there.

## Auth / secrets

`.streamlit/secrets.toml` must contain:
```toml
[auth]
allowed_email = "you@example.com"
# Streamlit OAuth fields (redirect_uri, client_id, client_secret, etc.)
```

Futu OpenD must be running locally before MooMoo snapshot capture or Holdings refresh will work.

## Testing
Always try running `make` to spin up the app for testing. Always test the app. 

## Updates
Always update the `CLAUDE.md` file when there are changes to the app to keep the AI updated on the latest changes. 