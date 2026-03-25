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

- **`database.py`** — SQLite persistence. `init_db()` creates `portfolio.db` in the repo root and returns a connection. Four tables: `snapshots` (one row per broker per captured day, with a `broker` column defaulting to `'tiger'`), `positions` (many rows per snapshot, foreign-keyed to `snapshots.id`), `bank_accounts` (manually maintained, not tied to snapshots), and `bank_account_snapshots` (one row per date with UNIQUE constraint on `date`, upserted on each snapshot capture). A migration in `init_db()` adds the `broker` column to existing DBs via `ALTER TABLE`. All monetary values stored in native currency with SGD as the display/aggregation currency. `save_bank_account_snapshot()` upserts cash/FD/loan/total in SGD for a date. `get_combined_daily_totals()` LEFT JOINs broker snapshots with bank_account_snapshots and returns `net_worth_sgd` (brokers + banks), `broker_total_sgd`, `bank_total_sgd`, `cash_sgd`, `equities_sgd`, `usdsgd_rate`.

- **`app.py`** — Streamlit UI. Protected by a Google OAuth auth guard (`st.user`); allowed email is read from `.streamlit/secrets.toml` under `[auth]`. The SQLite connection is held in `@st.cache_resource` so it survives reruns. A top-level `fetch_live_data()` fragment (`@st.fragment(run_every=30)`) runs before the tabs on every page load and every 30s; it fetches Tiger positions, MooMoo positions, and CDP prices, stores them in `st.session_state` (`tiger_holdings`, `tiger_equities_sgd`, `moomoo_holdings`, `moomoo_equities_sgd`, `cdp_equities_sgd`, `cdp_prices`, `live_data_updated_at`). Overview tab reads from session_state to show live Tiger Equities, MooMoo Equities, CDP Equities, Bank Accounts, and Net Worth — all in SGD. Holdings tab (`broker_holdings_fragment`) also reads from session_state and displays position tables with a `Value (SGD)` column. History tab is `@st.fragment(run_every=30)` reading from SQLite. CDP (SGX) section in Holdings shows cached prices from session_state. Sidebar has a hide/show amounts toggle (`👁 Hide amounts` / `👁 Show amounts`) stored in `st.session_state["hide_amounts"]`; when active, all monetary metrics on the Overview show `****` and charts are hidden.

## Key design decisions

- **One snapshot per source per day** — enforced in the UI by comparing today's date against `get_latest_snapshot_date(conn, broker=...)`. No DB-level constraint; the check is in the sidebar button handler. "Capture Snapshot" captures all four sources: Tiger, MooMoo, CDP (SGX via live prices), and bank accounts. CDP is stored as `broker='cdp'` in the `snapshots` table so `get_combined_daily_totals()` includes it automatically.
- **Gold ETFs are equities** — no special categorisation; all non-cash positions go into `equities_sgd`.
- **Tiger FX conversion** — `QuoteClient.get_financial_exchange_rate(['USD', 'SGD'], today)` returns a DataFrame where `value` = "units of that currency per 1 USD". USDSGD rate = `sgd_value / usd_value`.
- **MooMoo FX conversion** — uses `open.er-api.com/v6/latest/USD` public API; falls back to a hardcoded constant if unreachable.
- **Bank accounts: current state + history** — `bank_accounts` table holds current state only (full DELETE + re-insert on save). `bank_account_snapshots` table holds historical snapshots upserted during each "Capture Snapshot" action (one row per date). `_compute_bank_totals_sgd()` in `app.py` computes the SGD breakdown from current `bank_accounts` for snapshotting.
- **Net Worth = live equities (Tiger + MooMoo + CDP) + bank accounts total** — computed live in `overview_tab()` from session_state values. Historical charts use `get_combined_daily_totals()` which LEFT JOINs broker snapshots with `bank_account_snapshots` to give true net worth history including banks. Overview shows "Net Worth Over Time" and "Breakdown Over Time" (Equities + Cash + Banks stacked bar).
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