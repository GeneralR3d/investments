from datetime import date, datetime

import pandas as pd
import plotly.express as px
import streamlit as st

from database import (
    get_combined_daily_totals,
    get_bank_accounts,
    get_cdp_holdings,
    get_last_usdsgd_rate,
    get_latest_snapshot_date,
    get_snapshots,
    init_db,
    save_bank_accounts,
    save_cdp_holdings,
    save_snapshot,
)
from moomoo_client import capture_snapshot as moomoo_capture_snapshot
from moomoo_client import get_positions_live as moomoo_get_positions_live
from tiger_client import ACCOUNT as TIGER_ACCOUNT
from tiger_client import capture_snapshot as tiger_capture_snapshot
from tiger_client import get_client_config, get_positions
from moomoo_client import get_sgx_prices
from tigeropen.trade.trade_client import TradeClient

BANKS = ["DBS", "OCBC", "UOB", "Wells Fargo", "Bank of America", "SingLife", "Trust Bank", "MariBank"]

st.set_page_config(page_title="Investment Portfolio", layout="wide")

# ---------------------------------------------------------------------------
# Auth guard
# ---------------------------------------------------------------------------
if not st.user.is_logged_in:
    st.title("Investment Portfolio")
    st.info("Please log in to continue.")
    if st.button("Log in with Google", type="primary"):
        st.login()
    st.stop()

_allowed_email = st.secrets["auth"].get("allowed_email", "")
if _allowed_email and st.user.email != _allowed_email:
    st.error("Access denied.")
    st.stop()

# ---------------------------------------------------------------------------
# DB connection (cached across reruns)
# ---------------------------------------------------------------------------
@st.cache_resource
def get_db():
    return init_db()


conn = get_db()

# ---------------------------------------------------------------------------
# Sidebar — snapshot capture (both brokers together)
# ---------------------------------------------------------------------------
st.sidebar.title("Portfolio Tracker")
st.sidebar.caption(f"Account: `{TIGER_ACCOUNT}`")
st.sidebar.divider()

if st.sidebar.button("Log out", width='stretch'):
    st.logout()

st.sidebar.divider()

_hidden = st.session_state.get("hide_amounts", False)
if st.sidebar.button("👁 Show amounts" if _hidden else "👁 Hide amounts", width='stretch'):
    st.session_state["hide_amounts"] = not _hidden
    st.rerun()

st.sidebar.divider()

if st.sidebar.button("Capture Snapshot", type="primary", width='stretch'):
    today = date.today().isoformat()
    tiger_done = get_latest_snapshot_date(conn, broker="tiger") == today
    moomoo_done = get_latest_snapshot_date(conn, broker="moomoo") == today

    if tiger_done and moomoo_done:
        st.sidebar.warning("Already captured both brokers today.")
    else:
        with st.sidebar.status("Fetching snapshots...", expanded=True) as status:
            errors = []

            try:
                if not tiger_done:
                    status.write("Fetching Tiger Brokers...")
                    snapshot, positions = tiger_capture_snapshot(TIGER_ACCOUNT)
                    save_snapshot(conn, snapshot, positions, broker="tiger")
                    status.write(f"Tiger: SGD {snapshot['total_sgd']:,.2f}")
            except Exception as exc:
                errors.append(f"Tiger: {exc}")

            try:
                if not moomoo_done:
                    status.write("Fetching MooMoo...")
                    snapshot, positions = moomoo_capture_snapshot()
                    save_snapshot(conn, snapshot, positions, broker="moomoo")
                    status.write(f"MooMoo: SGD {snapshot['total_sgd']:,.2f}")
            except Exception as exc:
                errors.append(f"MooMoo: {exc}")

            if errors:
                status.update(label="Completed with errors: " + "; ".join(errors), state="error")
            else:
                status.update(label="Saved successfully", state="complete")
            st.rerun()

# ---------------------------------------------------------------------------
# Main tabs
# ---------------------------------------------------------------------------
st.title("Investment Portfolio")
tab_overview, tab_holdings, tab_history, tab_banks = st.tabs(["Overview", "Holdings", "History", "Bank Accounts"])


# --- Overview ---------------------------------------------------------------
@st.fragment(run_every=30)
def overview_tab():
    df = get_combined_daily_totals(conn)

    if df.empty:
        st.info("No snapshots yet. Click **Capture Snapshot** in the sidebar to get started.")
        return

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else None
    hidden = st.session_state.get("hide_amounts", False)

    def mask(val):
        return "****" if hidden else val

    def delta(col):
        if hidden or prev is None:
            return None
        return f"{latest[col] - prev[col]:+,.0f}"

    # Bank accounts total in SGD
    ba_df = get_bank_accounts(conn)
    usdsgd = get_last_usdsgd_rate(conn) or 1.0
    if ba_df.empty:
        bank_total_sgd = 0.0
    else:
        ba_df = ba_df.copy()
        ba_df["cash"] = ba_df["cash"].fillna(0)
        ba_df["fixed_deposits"] = ba_df["fixed_deposits"].fillna(0)
        ba_df["outstanding_loans"] = ba_df["outstanding_loans"].fillna(0)
        ba_df["subtotal"] = ba_df["cash"] + ba_df["fixed_deposits"] - ba_df["outstanding_loans"]
        ba_df["subtotal_sgd"] = ba_df.apply(
            lambda r: r["subtotal"] * usdsgd if r["currency"] == "USD" else r["subtotal"], axis=1
        )
        bank_total_sgd = ba_df["subtotal_sgd"].sum()

    net_worth = latest["total_sgd"] + bank_total_sgd

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Net Worth (SGD)", mask(f"${net_worth:,.0f}"))
    col2.metric("Tiger Portfolio", mask(f"${latest['total_sgd']:,.0f}"), delta("total_sgd"))
    col3.metric("Cash (Tiger)", mask(f"${latest['cash_sgd']:,.0f}"), delta("cash_sgd"))
    col4.metric("Equities (Tiger)", mask(f"${latest['equities_sgd']:,.0f}"), delta("equities_sgd"))
    col5.metric("Bank Accounts", mask(f"${bank_total_sgd:,.0f}"))
    st.caption("Combined across Tiger Brokers and MooMoo")

    if hidden:
        st.info("Charts hidden. Click **Show amounts** in the sidebar to reveal.")
        return

    st.subheader("Total Portfolio Value Over Time")
    fig_line = px.line(
        df,
        x="date",
        y="total_sgd",
        markers=True,
        labels={"date": "Date", "total_sgd": "Value (SGD)"},
    )
    fig_line.update_layout(showlegend=False, hovermode="x unified")
    st.plotly_chart(fig_line, width='stretch')

    st.subheader("Cash vs Equities")
    fig_bar = px.bar(
        df,
        x="date",
        y=["cash_sgd", "equities_sgd"],
        barmode="stack",
        labels={"date": "Date", "value": "Value (SGD)", "variable": ""},
        color_discrete_map={"cash_sgd": "#4CAF50", "equities_sgd": "#2196F3"},
    )
    fig_bar.for_each_trace(
        lambda t: t.update(
            name={"cash_sgd": "Cash", "equities_sgd": "Equities"}.get(t.name, t.name)
        )
    )
    fig_bar.update_layout(hovermode="x unified")
    st.plotly_chart(fig_bar, width='stretch')


with tab_overview:
    overview_tab()


# --- Holdings (live) --------------------------------------------------------
@st.fragment(run_every=30)
def broker_holdings_fragment():
    col_tiger, col_moomoo = st.columns(2)

    with col_tiger:
        st.markdown("**Tiger Brokers**")
        with st.spinner("Fetching Tiger positions..."):
            try:
                config = get_client_config()
                trade_client = TradeClient(config)
                st.session_state["tiger_holdings"] = get_positions(trade_client, TIGER_ACCOUNT)
                st.session_state["tiger_holdings_error"] = None
            except Exception as exc:
                st.session_state["tiger_holdings"] = None
                st.session_state["tiger_holdings_error"] = str(exc)

        if st.session_state.get("tiger_holdings_error"):
            st.error(f"Could not fetch holdings: {st.session_state['tiger_holdings_error']}")
        elif st.session_state.get("tiger_holdings") is not None:
            positions = st.session_state["tiger_holdings"]
            if positions:
                pos_df = pd.DataFrame(positions)[
                    ["symbol", "quantity", "avg_cost", "market_price", "market_value", "currency"]
                ]
                pos_df.columns = ["Symbol", "Qty", "Avg Cost", "Market Price", "Market Value", "Currency"]
                st.dataframe(pos_df, width='stretch', hide_index=True)
            else:
                st.info("No open positions found.")

    with col_moomoo:
        st.markdown("**MooMoo (Futu)**")
        with st.spinner("Fetching MooMoo positions..."):
            try:
                st.session_state["moomoo_holdings"] = moomoo_get_positions_live()
                st.session_state["moomoo_holdings_error"] = None
            except Exception as exc:
                st.session_state["moomoo_holdings"] = None
                st.session_state["moomoo_holdings_error"] = str(exc)

        if st.session_state.get("moomoo_holdings_error"):
            st.error(f"Could not fetch holdings: {st.session_state['moomoo_holdings_error']}")
        elif st.session_state.get("moomoo_holdings") is not None:
            positions = st.session_state["moomoo_holdings"]
            if positions:
                pos_df = pd.DataFrame(positions)[
                    ["symbol", "quantity", "avg_cost", "market_price", "market_value", "currency"]
                ]
                pos_df.columns = ["Symbol", "Qty", "Avg Cost", "Market Price", "Market Value", "Currency"]
                st.dataframe(pos_df, width='stretch', hide_index=True)
            else:
                st.info("No open positions found.")

    st.caption(f"Auto-refreshes every 30s · Last updated: {datetime.now().strftime('%H:%M:%S')}")


with tab_holdings:
    st.subheader("Current Holdings")
    broker_holdings_fragment()

    st.divider()
    st.markdown("**CDP (SGX)**")

    cdp_df = get_cdp_holdings(conn)

    edited_cdp = st.data_editor(
        cdp_df,
        column_config={
            "symbol": st.column_config.TextColumn("Symbol (SGX)", required=True, width="small"),
            "quantity": st.column_config.NumberColumn("Quantity", min_value=0, step=1, format="%d", width="small"),
        },
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        key="cdp_editor",
    )

    if st.button("Save CDP Holdings", type="primary"):
        save_cdp_holdings(conn, edited_cdp)
        st.success("Saved.")
        st.rerun()

    if not cdp_df.empty:
        symbols = cdp_df["symbol"].str.upper().tolist()
        with st.spinner("Fetching SGX prices from Tiger..."):
            try:
                prices = get_sgx_prices(symbols)
                rows = []
                total_cdp_sgd = 0.0
                for _, row in cdp_df.iterrows():
                    sym = str(row["symbol"]).upper()
                    qty = float(row["quantity"] or 0)
                    price = prices.get(sym, 0.0)
                    value = qty * price
                    total_cdp_sgd += value
                    rows.append({
                        "Symbol": sym,
                        "Quantity": int(qty),
                        "Price (SGD)": price,
                        "Value (SGD)": value,
                    })
                val_df = pd.DataFrame(rows)
                st.dataframe(
                    val_df,
                    column_config={
                        "Price (SGD)": st.column_config.NumberColumn("Price (SGD)", format="%.4f"),
                        "Value (SGD)": st.column_config.NumberColumn("Value (SGD)", format="%.2f"),
                    },
                    width="stretch",
                    hide_index=True,
                )
                st.metric("CDP Total (SGD)", f"${total_cdp_sgd:,.2f}")
            except Exception as exc:
                st.error(f"Could not fetch SGX prices: {exc}")


# --- History ----------------------------------------------------------------
@st.fragment(run_every=30)
def history_tab():
    st.subheader("Snapshot History")
    df = get_snapshots(conn)

    if df.empty:
        st.info("No snapshots yet.")
        return

    display = df[["broker", "date", "total_sgd", "cash_sgd", "equities_sgd", "usdsgd_rate", "captured_at"]].copy()
    display.columns = ["Broker", "Date", "Total (SGD)", "Cash (SGD)", "Equities (SGD)", "USD/SGD Rate", "Captured At"]
    for col in ["Total (SGD)", "Cash (SGD)", "Equities (SGD)"]:
        display[col] = display[col].apply(lambda x: f"${x:,.2f}")
    display["USD/SGD Rate"] = display["USD/SGD Rate"].apply(lambda x: f"{x:.4f}")
    st.dataframe(display.iloc[::-1], width='stretch', hide_index=True)


with tab_history:
    history_tab()


# --- Bank Accounts ----------------------------------------------------------
with tab_banks:
    st.subheader("Bank Accounts")

    ba_df = get_bank_accounts(conn)

    edited_ba = st.data_editor(
        ba_df,
        column_config={
            "bank_name": st.column_config.SelectboxColumn(
                "Bank", options=BANKS, required=True, width="medium"
            ),
            "account_name": st.column_config.TextColumn(
                "Account Name", required=True, width="medium"
            ),
            "cash": st.column_config.NumberColumn(
                "Cash", min_value=0, format="%.2f", width="small"
            ),
            "fixed_deposits": st.column_config.NumberColumn(
                "Fixed Deposits", min_value=0, format="%.2f", width="small"
            ),
            "outstanding_loans": st.column_config.NumberColumn(
                "Outstanding Loans", min_value=0, format="%.2f", width="small"
            ),
            "currency": st.column_config.SelectboxColumn(
                "Currency", options=["SGD", "USD"], width="small"
            ),
        },
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
    )

    # Per-account and grand totals
    if not edited_ba.empty:
        edited_ba = edited_ba.copy()
        for col in ["cash", "fixed_deposits", "outstanding_loans"]:
            edited_ba[col] = edited_ba[col].fillna(0).astype(float)
        edited_ba["Total"] = edited_ba["cash"] + edited_ba["fixed_deposits"] - edited_ba["outstanding_loans"]

        usdsgd = get_last_usdsgd_rate(conn)
        has_usd = (edited_ba.get("currency") == "USD").any()

        total_sgd_parts = edited_ba.apply(
            lambda r: r["Total"] * (usdsgd or 1.0) if r.get("currency") == "USD" else r["Total"], axis=1
        )
        grand_total = total_sgd_parts.sum()

        st.dataframe(
            edited_ba[["bank_name", "account_name", "cash", "fixed_deposits", "outstanding_loans", "currency", "Total"]],
            column_config={
                "bank_name": st.column_config.TextColumn("Bank"),
                "account_name": st.column_config.TextColumn("Account Name"),
                "cash": st.column_config.NumberColumn("Cash", format="%.2f"),
                "fixed_deposits": st.column_config.NumberColumn("Fixed Deposits", format="%.2f"),
                "outstanding_loans": st.column_config.NumberColumn("Outstanding Loans", format="%.2f"),
                "currency": st.column_config.TextColumn("Currency"),
                "Total": st.column_config.NumberColumn("Total", format="%.2f"),
            },
            width='stretch',
            hide_index=True,
        )

        rate_note = f" (USD converted at {usdsgd:.4f})" if has_usd and usdsgd else ""
        st.metric("Grand Total (SGD)", f"${grand_total:,.2f}", help=f"Sum of all account totals in SGD{rate_note}")

    if st.button("Save Changes", type="primary"):
        save_bank_accounts(conn, edited_ba if not edited_ba.empty else ba_df)
        st.success("Saved.")
        st.rerun()
