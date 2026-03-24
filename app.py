from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from database import (
    get_combined_daily_totals,
    get_latest_snapshot_date,
    get_snapshots,
    init_db,
    save_snapshot,
)
from moomoo_client import capture_snapshot as moomoo_capture_snapshot
from moomoo_client import get_positions_live as moomoo_get_positions_live
from tiger_client import ACCOUNT as TIGER_ACCOUNT
from tiger_client import capture_snapshot as tiger_capture_snapshot
from tiger_client import get_client_config, get_positions
from tigeropen.trade.trade_client import TradeClient

st.set_page_config(page_title="Investment Portfolio", layout="wide")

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
st.sidebar.divider()

if st.sidebar.button("Capture Snapshot", type="primary", use_container_width=True):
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
tab_overview, tab_holdings, tab_history = st.tabs(["Overview", "Holdings", "History"])


# --- Overview ---------------------------------------------------------------
@st.fragment(run_every=30)
def overview_tab():
    df = get_combined_daily_totals(conn)

    if df.empty:
        st.info("No snapshots yet. Click **Capture Snapshot** in the sidebar to get started.")
        return

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else None

    def delta(col):
        if prev is None:
            return None
        return f"{latest[col] - prev[col]:+,.0f}"

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total (SGD)", f"${latest['total_sgd']:,.0f}", delta("total_sgd"))
    col2.metric("Cash (SGD)", f"${latest['cash_sgd']:,.0f}", delta("cash_sgd"))
    col3.metric("Equities (SGD)", f"${latest['equities_sgd']:,.0f}", delta("equities_sgd"))
    col4.metric("Last Snapshot", latest["date"])
    st.caption("Combined across Tiger Brokers and MooMoo")

    st.subheader("Total Portfolio Value Over Time")
    fig_line = px.line(
        df,
        x="date",
        y="total_sgd",
        markers=True,
        labels={"date": "Date", "total_sgd": "Value (SGD)"},
    )
    fig_line.update_layout(showlegend=False, hovermode="x unified")
    st.plotly_chart(fig_line, use_container_width=True)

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
    st.plotly_chart(fig_bar, use_container_width=True)


with tab_overview:
    overview_tab()


# --- Holdings (live) --------------------------------------------------------
with tab_holdings:
    st.subheader("Current Holdings")

    for key in ["tiger_holdings", "tiger_holdings_error", "moomoo_holdings", "moomoo_holdings_error"]:
        if key not in st.session_state:
            st.session_state[key] = None

    col_tiger, col_moomoo = st.columns(2)

    with col_tiger:
        st.markdown("**Tiger Brokers**")
        if st.button("Refresh Tiger Holdings", use_container_width=False):
            with st.spinner("Fetching live positions from Tiger..."):
                try:
                    config = get_client_config()
                    trade_client = TradeClient(config)
                    st.session_state.tiger_holdings = get_positions(trade_client, TIGER_ACCOUNT)
                    st.session_state.tiger_holdings_error = None
                except Exception as exc:
                    st.session_state.tiger_holdings = None
                    st.session_state.tiger_holdings_error = str(exc)

        if st.session_state.tiger_holdings_error:
            st.error(f"Could not fetch holdings: {st.session_state.tiger_holdings_error}")
        elif st.session_state.tiger_holdings is not None:
            positions = st.session_state.tiger_holdings
            if positions:
                pos_df = pd.DataFrame(positions)[
                    ["symbol", "quantity", "avg_cost", "market_price", "market_value", "currency"]
                ]
                pos_df.columns = ["Symbol", "Qty", "Avg Cost", "Market Price", "Market Value", "Currency"]
                st.dataframe(pos_df, use_container_width=True, hide_index=True)
            else:
                st.info("No open positions found.")
        else:
            st.caption("Click **Refresh Tiger Holdings** to load live positions.")

    with col_moomoo:
        st.markdown("**MooMoo (Futu)**")
        if st.button("Refresh MooMoo Holdings", use_container_width=False):
            with st.spinner("Fetching live positions from MooMoo..."):
                try:
                    st.session_state.moomoo_holdings = moomoo_get_positions_live()
                    st.session_state.moomoo_holdings_error = None
                except Exception as exc:
                    st.session_state.moomoo_holdings = None
                    st.session_state.moomoo_holdings_error = str(exc)

        if st.session_state.moomoo_holdings_error:
            st.error(f"Could not fetch holdings: {st.session_state.moomoo_holdings_error}")
        elif st.session_state.moomoo_holdings is not None:
            positions = st.session_state.moomoo_holdings
            if positions:
                pos_df = pd.DataFrame(positions)[
                    ["symbol", "quantity", "avg_cost", "market_price", "market_value", "currency"]
                ]
                pos_df.columns = ["Symbol", "Qty", "Avg Cost", "Market Price", "Market Value", "Currency"]
                st.dataframe(pos_df, use_container_width=True, hide_index=True)
            else:
                st.info("No open positions found.")
        else:
            st.caption("Click **Refresh MooMoo Holdings** to load live positions.")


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
    st.dataframe(display.iloc[::-1], use_container_width=True, hide_index=True)


with tab_history:
    history_tab()
