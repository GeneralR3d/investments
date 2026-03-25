# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
make        # or: uv run streamlit run app.py
make clean  # remove __pycache__ / .pytest_cache
```

Futu OpenD must be running locally (`127.0.0.1:11111`) before MooMoo snapshot capture or Holdings refresh will work.

## Architecture

Five source files with clear separation of concerns:

- **`tiger_client.py`** — Tiger Brokers API. Creates `TigerOpenClientConfig` using `props_path` pointing to the repo root (where `tiger_openapi_config.properties` lives). `capture_snapshot()` calls `TradeClient` for positions and cash, `QuoteClient.get_financial_exchange_rate()` for the USDSGD rate, converts everything to SGD, and returns a `(snapshot_dict, positions_list)` tuple. `get_positions()` is used for live Holdings refresh.

- **`moomoo_client.py`** — MooMoo (Futu) API. `_open_ctx(market=TrdMarket.NONE, security_firm=SECURITY_FIRM)` is the single context factory — default args allow both no-arg calls (account list, cash queries) and per-market calls. `_get_real_acc_ids()` discovers real NORMAL accounts. `capture_snapshot()` iterates accounts, collects positions via `_get_positions()` (which opens per-market contexts from `_MARKETS`), fetches cash + MMF (`fund_assets`) via `accinfo_query`, converts to SGD with `_to_sgd()`, and returns `(snapshot_dict, positions_list)`. `get_positions_live()` follows the same pattern. FX rates come from `open.er-api.com/v6/latest/USD` with a hardcoded fallback. SGX prices come from `get_sgx_prices()` via yfinance (`.SI` suffix appended automatically).

- **`database.py`** — SQLite persistence (`portfolio.db` in repo root). Five tables:
  - `snapshots` — one row per capture per broker (`tiger`, `moomoo`, `cdp`). No uniqueness constraint; multiple captures per day are allowed.
  - `positions` — many rows per snapshot, foreign-keyed to `snapshots.id`.
  - `bank_accounts` — current state only; full DELETE + re-insert on every save.
  - `bank_account_snapshots` — UNIQUE on `date`; upserted on each capture. Stores cash/FD/loan/total in SGD.
  - `cdp_holdings` — current CDP (SGX) stock quantities; full DELETE + re-insert on save.
  - A migration in `init_db()` adds the `broker` column to existing DBs via `ALTER TABLE`.
  - `get_combined_daily_totals()` uses a CTE to select only the **latest** snapshot per broker per date (avoiding double-counting on multi-capture days), then SUMs across brokers and LEFT JOINs with `bank_account_snapshots`. Returns: `net_worth_sgd`, `broker_total_sgd`, `bank_total_sgd`, `cash_sgd`, `equities_sgd`, `usdsgd_rate`.

- **`app.py`** — Streamlit UI. Google OAuth auth guard (`st.user`); allowed email from `.streamlit/secrets.toml` under `[auth]`. DB connection in `@st.cache_resource`. Layout:
  - **Sidebar**: Log out, hide/show amounts toggle (`st.session_state["hide_amounts"]`), Capture Snapshot button.
  - **`fetch_live_data()`** fragment (`run_every=30`): fetches Tiger + MooMoo positions and CDP prices, populates session_state (`tiger_holdings`, `tiger_equities_sgd`, `moomoo_holdings`, `moomoo_equities_sgd`, `cdp_equities_sgd`, `cdp_prices`, `live_data_updated_at`).
  - **Overview tab** (`run_every=30`): reads session_state for live equities + DB for bank accounts → computes net worth. Shows two Plotly charts from `get_combined_daily_totals()`: "Net Worth Over Time" (line) and "Breakdown Over Time" (stacked bar: Equities + Cash + Banks). Charts hidden when `hide_amounts` is True.
  - **Holdings tab**: `broker_holdings_fragment()` (live, `run_every=30`) for Tiger/MooMoo; CDP section uses `st.data_editor` with live prices from session_state.
  - **History tab** (`run_every=30`): raw snapshot table from DB.
  - **Bank Accounts tab**: `st.data_editor` for inline add/edit/delete; "Save Changes" does full DELETE + re-insert.
  - **`_compute_bank_totals_sgd(conn)`**: helper that converts current `bank_accounts` to `(cash_sgd, fd_sgd, loan_sgd, total_sgd)` using the last captured USDSGD rate. Called during Capture Snapshot.

## Key design decisions

- **Capture Snapshot captures all four sources every time** — Tiger, MooMoo, CDP (via yfinance SGX prices × quantities), and bank accounts. No per-day deduplication; pressing the button always creates new broker snapshot rows and upserts the bank account snapshot. `get_combined_daily_totals()` handles multiple captures on the same day by selecting only the latest per broker per date.
- **CDP stored as `broker='cdp'` in `snapshots`** — no separate table; automatically included in `get_combined_daily_totals()` sums.
- **Net Worth (live)** = Tiger equities + MooMoo equities + CDP equities (all from session_state) + bank accounts total (from DB). Historical net worth uses `get_combined_daily_totals()`.
- **Tiger FX conversion** — `QuoteClient.get_financial_exchange_rate(['USD', 'SGD'], today)` returns a DataFrame where `value` = "units of that currency per 1 USD". USDSGD rate = `sgd_value / usd_value`.
- **MooMoo MMF (money market fund)** — `fund_assets` from `accinfo_query` is in HKD; back-converted to USD as a synthetic `MMF` position.
- **Last captured USDSGD rate** — `get_last_usdsgd_rate()` reused for bank account USD→SGD conversion; no live FX call needed in the UI.
- **All monetary values** stored in native currency; SGD is the display/aggregation currency throughout.

## Auth / secrets

`.streamlit/secrets.toml` must contain:
```toml
[auth]
allowed_email = "you@example.com"
# Streamlit OAuth fields: redirect_uri, client_id, client_secret, etc.
```

## Updates

Always update this file when making changes to the app architecture, data flow, or design decisions.
