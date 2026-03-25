# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
make              # uv run streamlit run app.py
make clean        # remove __pycache__ / .pytest_cache
```

Futu OpenD must be running locally (`127.0.0.1:11111`) before MooMoo snapshot capture or live Holdings refresh will work.

## Architecture

**Data flow:** broker clients → `database.py` (SQLite) → `app.py` (Streamlit UI). `analytics.py` is pure math with no I/O.

- **`tiger_client.py`** — Tiger Brokers API. `capture_snapshot()` → `(snapshot_dict, positions_list)`. FX: `QuoteClient.get_financial_exchange_rate(['USD', 'SGD'], today)` returns a DataFrame where USDSGD = `sgd_value / usd_value`.

- **`moomoo_client.py`** — MooMoo (Futu) API. `_open_ctx()` is the single context factory (default args work for both account-level and per-market calls). FX from `open.er-api.com/v6/latest/USD` with hardcoded fallback. SGX prices via yfinance — `.SI` suffix appended automatically by `get_sgx_prices()`.

- **`database.py`** — SQLite at `portfolio.db`. Key tables: `snapshots` (one row per capture per broker, no uniqueness constraint), `positions` (FK to snapshots), `bank_accounts` (current state, DELETE+re-insert on save), `bank_account_snapshots` (UNIQUE on date, upserted), `cdp_holdings`, `crypto_holdings`. `get_combined_daily_totals()` uses a CTE to pick the latest snapshot per broker per date before summing — this prevents double-counting when the button is pressed multiple times in a day.

- **`analytics.py`** — CAGR, projections, contribution math. `compute_cagr()` returns None if history is <30 days. `project_growth_range()` returns base/optimistic/pessimistic columns (±3pp spread). `required_monthly_contribution()` uses the future-value-of-annuity formula.

- **`app.py`** — Streamlit UI with Google OAuth guard. Tabs: **Overview · Equities · Cash · Crypto · History**. `fetch_live_data()` is a `@st.fragment(run_every=30)` that populates session_state keys used by the Overview and Equities tabs. The Capture Snapshot sidebar button captures all five sources (Tiger, MooMoo, CDP, banks, crypto) every time.

## Key design decisions

- **Net worth = Cash + Equities + Crypto.** Cash = bank accounts + MooMoo MMF. MooMoo MMF is explicitly classified as cash (not equities) in both snapshot capture and live display.
- **CDP and Crypto are stored as broker rows** (`broker='cdp'`, `broker='crypto'`) in the `snapshots` table — no separate snapshot tables. The SQL query separates crypto via `CASE WHEN broker = 'crypto'`.
- **USDSGD rate is not fetched live in the UI** — `get_last_usdsgd_rate()` reuses the rate from the most recent Tiger snapshot for all USD→SGD conversions (bank accounts, display).
- **All amounts stored in native currency; SGD is the aggregation/display currency.**

## Auth / secrets

`.streamlit/secrets.toml` must contain:
```toml
[auth]
allowed_email = "you@example.com"
# Streamlit OAuth fields: redirect_uri, client_id, client_secret, etc.
```

## Updates

Always update this file when making changes to architecture, data flow, or design decisions.
