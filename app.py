from datetime import date, datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from analytics import (
    compute_cagr_components,
    project_growth,
    project_growth_range,
    required_monthly_contribution,
)
from database import (
    get_combined_daily_totals,
    get_bank_accounts,
    get_cdp_holdings,
    get_crypto_holdings,
    get_last_usdsgd_rate,
    get_snapshots,
    has_snapshot_today,
    init_db,
    save_bank_account_snapshot,
    save_bank_accounts,
    save_cdp_holdings,
    save_crypto_holdings,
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

def _compute_bank_totals_sgd(conn):
    """Return (cash_sgd, fixed_deposits_sgd, outstanding_loans_sgd, total_sgd) for current bank accounts."""
    ba_df = get_bank_accounts(conn)
    if ba_df.empty:
        return 0.0, 0.0, 0.0, 0.0
    usdsgd = get_last_usdsgd_rate(conn) or 1.0
    ba_df = ba_df.copy()
    for col in ["cash", "fixed_deposits", "outstanding_loans"]:
        ba_df[col] = ba_df[col].fillna(0).astype(float)
    def to_sgd(row, col):
        return row[col] * usdsgd if row["currency"] == "USD" else row[col]
    cash_sgd = ba_df.apply(lambda r: to_sgd(r, "cash"), axis=1).sum()
    fd_sgd   = ba_df.apply(lambda r: to_sgd(r, "fixed_deposits"), axis=1).sum()
    loan_sgd = ba_df.apply(lambda r: to_sgd(r, "outstanding_loans"), axis=1).sum()
    return cash_sgd, fd_sgd, loan_sgd, cash_sgd + fd_sgd - loan_sgd


def _run_capture_snapshot(conn, write=None):
    """Capture all snapshots. write(msg) is an optional progress callback."""
    if write is None:
        write = lambda _: None
    today = date.today().isoformat()
    errors = []

    try:
        write("Fetching Tiger Brokers...")
        snapshot, positions = tiger_capture_snapshot(TIGER_ACCOUNT)
        save_snapshot(conn, snapshot, positions, broker="tiger")
        write(f"Tiger: SGD {snapshot['total_sgd']:,.2f}")
    except Exception as exc:
        errors.append(f"Tiger: {exc}")

    try:
        write("Fetching MooMoo...")
        snapshot, positions = moomoo_capture_snapshot()
        save_snapshot(conn, snapshot, positions, broker="moomoo")
        write(f"MooMoo: SGD {snapshot['total_sgd']:,.2f}")
    except Exception as exc:
        errors.append(f"MooMoo: {exc}")

    try:
        write("Fetching CDP (SGX) prices...")
        cdp_df = get_cdp_holdings(conn)
        if not cdp_df.empty:
            symbols = cdp_df["symbol"].str.upper().tolist()
            prices = get_sgx_prices(symbols)
            cdp_positions = []
            cdp_total = 0.0
            for _, row in cdp_df.iterrows():
                sym = str(row["symbol"]).upper()
                qty = float(row["quantity"] or 0)
                price = prices.get(sym, 0.0)
                value = qty * price
                cdp_total += value
                cdp_positions.append({
                    "symbol": sym,
                    "quantity": qty,
                    "avg_cost": None,
                    "market_price": price,
                    "market_value": value,
                    "currency": "SGD",
                    "market_value_sgd": value,
                })
            usdsgd = get_last_usdsgd_rate(conn) or 1.0
            cdp_snapshot = {
                "captured_at": datetime.now().isoformat(),
                "date": today,
                "total_sgd": cdp_total,
                "cash_sgd": 0.0,
                "equities_sgd": cdp_total,
                "usdsgd_rate": usdsgd,
            }
            save_snapshot(conn, cdp_snapshot, cdp_positions, broker="cdp")
            write(f"CDP: SGD {cdp_total:,.2f}")
        else:
            write("CDP: no holdings, skipping")
    except Exception as exc:
        errors.append(f"CDP: {exc}")

    try:
        write("Saving bank account snapshot...")
        cash_sgd, fd_sgd, loan_sgd, bank_total = _compute_bank_totals_sgd(conn)
        save_bank_account_snapshot(conn, today, bank_total, cash_sgd, fd_sgd, loan_sgd)
        write(f"Banks: SGD {bank_total:,.2f}")
    except Exception as exc:
        errors.append(f"Banks: {exc}")

    try:
        write("Saving crypto snapshot...")
        crypto_df = get_crypto_holdings(conn)
        if not crypto_df.empty:
            crypto_total = (crypto_df["quantity"].astype(float) * crypto_df["manual_price_sgd"].astype(float)).sum()
            usdsgd_rate = get_last_usdsgd_rate(conn) or 1.0
            crypto_snapshot = {
                "captured_at": datetime.now().isoformat(),
                "date": today,
                "total_sgd": crypto_total,
                "cash_sgd": 0.0,
                "equities_sgd": 0.0,
                "usdsgd_rate": usdsgd_rate,
            }
            save_snapshot(conn, crypto_snapshot, [], broker="crypto")
            write(f"Crypto: SGD {crypto_total:,.2f}")
        else:
            write("Crypto: no holdings, skipping")
    except Exception as exc:
        errors.append(f"Crypto: {exc}")

    return errors


if st.sidebar.button("Capture Snapshot", type="primary", width='stretch'):
    with st.sidebar.status("Capturing net worth snapshot...", expanded=True) as status:
        errors = _run_capture_snapshot(conn, write=status.write)
        if errors:
            status.update(label="Completed with errors: " + "; ".join(errors), state="error")
        else:
            status.update(label="Saved successfully", state="complete")
    st.rerun()

# ---------------------------------------------------------------------------
# Auto-capture on first load if no snapshot exists for today
# ---------------------------------------------------------------------------
if "auto_snapshot_checked" not in st.session_state:
    st.session_state["auto_snapshot_checked"] = True
    if not has_snapshot_today(conn):
        with st.spinner("Taking today's snapshot automatically..."):
            errors = _run_capture_snapshot(conn)
        if errors:
            st.toast("Auto-snapshot completed with errors: " + "; ".join(errors), icon="⚠️")
        else:
            st.toast("Today's snapshot captured automatically.", icon="✅")
        st.rerun()

# ---------------------------------------------------------------------------
# Live data fetch (shared by Overview and Holdings)
# ---------------------------------------------------------------------------
@st.fragment(run_every=30)
def fetch_live_data():
    usdsgd = get_last_usdsgd_rate(conn) or 1.0

    try:
        config = get_client_config()
        trade_client = TradeClient(config)
        positions = get_positions(trade_client, TIGER_ACCOUNT)
        total_sgd = sum(
            p["market_value"] * usdsgd if p["currency"] == "USD" else p["market_value"]
            for p in positions
        )
        st.session_state["tiger_holdings"] = positions
        st.session_state["tiger_equities_sgd"] = total_sgd
        st.session_state["tiger_holdings_error"] = None
    except Exception as exc:
        st.session_state["tiger_holdings_error"] = str(exc)

    try:
        accounts = moomoo_get_positions_live()
        moomoo_eq = sum(
            sum(p["market_value_sgd"] for p in acc["positions"])
            for acc in accounts
        )
        moomoo_mmf = sum(
            acc["mmf"]["market_value_sgd"] if acc["mmf"] else 0.0
            for acc in accounts
        )
        st.session_state["moomoo_accounts"] = accounts
        st.session_state["moomoo_equities_sgd"] = moomoo_eq
        st.session_state["moomoo_mmf_sgd"] = moomoo_mmf
        st.session_state["moomoo_holdings_error"] = None
    except Exception as exc:
        st.session_state["moomoo_holdings_error"] = str(exc)

    cdp_df = get_cdp_holdings(conn)
    if not cdp_df.empty:
        symbols = cdp_df["symbol"].str.upper().tolist()
        try:
            prices = get_sgx_prices(symbols)
            cdp_total = sum(
                float(row["quantity"] or 0) * prices.get(str(row["symbol"]).upper(), 0.0)
                for _, row in cdp_df.iterrows()
            )
            st.session_state["cdp_equities_sgd"] = cdp_total
            st.session_state["cdp_prices"] = prices
        except Exception:
            pass
    else:
        st.session_state["cdp_equities_sgd"] = 0.0

    crypto_df = get_crypto_holdings(conn)
    if not crypto_df.empty:
        st.session_state["crypto_total_sgd"] = (
            crypto_df["quantity"].astype(float) * crypto_df["manual_price_sgd"].astype(float)
        ).sum()
    else:
        st.session_state["crypto_total_sgd"] = 0.0

    st.session_state["live_data_updated_at"] = datetime.now().strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# Main tabs
# ---------------------------------------------------------------------------
st.title("Investment Portfolio")
fetch_live_data()
tab_overview, tab_equities, tab_cash, tab_crypto, tab_history = st.tabs(["Overview", "Equities", "Cash", "Crypto", "History"])


# --- Overview ---------------------------------------------------------------
@st.fragment(run_every=30)
def overview_tab():
    hidden = st.session_state.get("hide_amounts", False)

    def mask(val):
        if not hidden:
            return val
        # Keep last 3 characters (digits), replace the rest with *
        s = str(val)
        if len(s) <= 3:
            return s
        return "*" * (len(s) - 3) + s[-3:]

    # Live equities from all 3 brokers (populated by fetch_live_data)
    tiger_eq = st.session_state.get("tiger_equities_sgd") or 0.0
    moomoo_eq = st.session_state.get("moomoo_equities_sgd") or 0.0
    cdp_eq = st.session_state.get("cdp_equities_sgd") or 0.0
    total_equities = tiger_eq + moomoo_eq + cdp_eq

    # Cash = bank accounts + MooMoo MMF
    moomoo_mmf = st.session_state.get("moomoo_mmf_sgd") or 0.0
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
    total_cash = bank_total_sgd + moomoo_mmf

    # Crypto
    crypto_total = st.session_state.get("crypto_total_sgd") or 0.0

    net_worth = total_cash + total_equities + crypto_total

    # Metrics row: Net Worth, Cash, Equities, Crypto
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Net Worth (SGD)", mask(f"${net_worth:,.0f}"))
    col2.metric("Cash (SGD)", mask(f"${total_cash:,.0f}"))
    col3.metric("Equities (SGD)", mask(f"${total_equities:,.0f}"))
    col4.metric("Crypto (SGD)", mask(f"${crypto_total:,.0f}"))

    # Cash-to-equity ratio
    if total_equities > 0:
        ratio = total_cash / total_equities
        st.caption(f"Cash-to-Equity Ratio: **{ratio:.1%}**")
    else:
        st.caption("Cash-to-Equity Ratio: **N/A**")

    updated_at = st.session_state.get("live_data_updated_at", "—")
    st.caption(f"Live data · Last updated: {updated_at}")

    df = get_combined_daily_totals(conn)
    if df.empty:
        return

    st.subheader("Net Worth Over Time")
    fig_line = go.Figure()
    fig_line.add_trace(go.Scatter(x=df["date"], y=df["net_worth_sgd"], mode="lines+markers", name="Net Worth", line=dict(color="#2196F3")))
    fig_line.add_trace(go.Scatter(x=df["date"], y=df["equities_sgd"], mode="lines+markers", name="Equities", line=dict(color="#FF9800")))
    fig_line.add_trace(go.Scatter(x=df["date"], y=df["total_cash_sgd"], mode="lines+markers", name="Cash", line=dict(color="#FFD600")))
    fig_line.add_trace(go.Scatter(x=df["date"], y=df["crypto_sgd"], mode="lines+markers", name="Crypto", line=dict(color="#E91E63")))
    fig_line.update_layout(
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(visible=not hidden),
    )
    st.plotly_chart(fig_line, width='stretch')

    st.subheader("Breakdown Over Time")
    fig_bar = px.bar(
        df,
        x="date",
        y=["total_cash_sgd", "equities_sgd", "crypto_sgd"],
        barmode="stack",
        labels={"date": "Date", "value": "Value (SGD)", "variable": ""},
        color_discrete_map={
            "total_cash_sgd": "#FFD600",
            "equities_sgd": "#FF9800",
            "crypto_sgd": "#E91E63",
        },
    )
    fig_bar.for_each_trace(
        lambda t: t.update(
            name={"total_cash_sgd": "Cash", "equities_sgd": "Equities", "crypto_sgd": "Crypto"}.get(t.name, t.name)
        )
    )
    fig_bar.update_layout(hovermode="x unified", yaxis=dict(visible=not hidden))
    st.plotly_chart(fig_bar, width='stretch')

    # --- CAGR ---------------------------------------------------------------
    cagrs = compute_cagr_components(df)
    if cagrs["net_worth"] is not None:
        st.subheader("Annualised Growth (CAGR)")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Net Worth", f"{cagrs['net_worth']:.1%}")
        c2.metric("Equities", f"{cagrs['equities']:.1%}" if cagrs["equities"] is not None else "N/A")
        c3.metric("Cash", f"{cagrs['cash']:.1%}" if cagrs["cash"] is not None else "N/A")
        c4.metric("Crypto", f"{cagrs['crypto']:.1%}" if cagrs["crypto"] is not None else "N/A")
        st.caption("Compound annual growth rate from first to latest snapshot.")

    # --- Projections --------------------------------------------------------
    st.subheader("Net Worth Projection")
    proj_c1, proj_c2, proj_c3 = st.columns(3)
    proj_rate = proj_c1.slider("Annual growth rate (%)", 0.0, 30.0, 8.0, 0.5, key="proj_rate") / 100
    proj_years = proj_c2.slider("Years", 1, 30, 10, key="proj_years")
    proj_contrib = proj_c3.number_input("Monthly contribution (SGD)", 0, 100000, 0, 500, key="proj_contrib")

    proj_df = project_growth_range(net_worth, proj_rate, proj_years, float(proj_contrib))

    fig_proj = go.Figure()
    fig_proj.add_trace(go.Scatter(
        x=proj_df["date"], y=proj_df["optimistic"],
        mode="lines", line=dict(width=0), showlegend=False,
    ))
    fig_proj.add_trace(go.Scatter(
        x=proj_df["date"], y=proj_df["pessimistic"],
        mode="lines", line=dict(width=0), fill="tonexty",
        fillcolor="rgba(33,150,243,0.15)", showlegend=False,
    ))
    fig_proj.add_trace(go.Scatter(
        x=proj_df["date"], y=proj_df["base"],
        mode="lines", name="Projected",
        line=dict(color="#2196F3", width=2),
    ))
    fig_proj.update_layout(
        yaxis_title="SGD",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(visible=not hidden),
    )
    st.plotly_chart(fig_proj, width='stretch')
    st.caption("Shaded band = ±3 pp around the selected growth rate.")

    # --- Contribution calculator --------------------------------------------
    st.subheader("Target Contribution Calculator")
    tgt_c1, tgt_c2, tgt_c3 = st.columns(3)
    tgt_value = tgt_c1.number_input("Target net worth (SGD)", 100_000, 100_000_000, 5_000_000, 100_000, key="tgt_value")
    tgt_rate = tgt_c2.slider("Expected annual return (%)", 0.0, 30.0, 6.0, 0.5, key="tgt_rate") / 100
    tgt_years = tgt_c3.slider("Years to target", 1, 30, 30, key="tgt_years")

    req = required_monthly_contribution(net_worth, float(tgt_value), tgt_rate, tgt_years)
    if req is not None:
        st.metric("Required Monthly Contribution (SGD)", f"${req:,.0f}")
    elif tgt_value <= net_worth:
        st.success("You've already reached this target!")
    else:
        st.info("Adjust the parameters above.")

    # --- Annual milestone chart ------------------------------------------
    monthly_contribution_for_milestones = req if req is not None else 0.0
    monthly_proj = project_growth(net_worth, tgt_rate, tgt_years, monthly_contribution_for_milestones)

    today_date = datetime.today()
    current_year = today_date.year
    months_to_year_end = 12 - today_date.month  # months from now to Dec of this year
    if months_to_year_end == 0:
        months_to_year_end = 12

    milestones = []
    for y in range(tgt_years + 1):
        year = current_year + y
        m = y * 12 + months_to_year_end
        if m > tgt_years * 12:
            milestones.append({"year": year, "target": float(tgt_value)})
            break
        row = monthly_proj[monthly_proj["month"] == m]
        if not row.empty:
            milestones.append({"year": year, "target": row["value"].iloc[0]})

    milestone_df = pd.DataFrame(milestones)

    if not milestone_df.empty:
        st.subheader("Annual Net Worth Milestones")

        end_of_current_year_target = milestone_df[milestone_df["year"] == current_year]["target"].values
        end_of_current_year_target = float(end_of_current_year_target[0]) if len(end_of_current_year_target) else None

        bar_colors = [
            "#FF9800" if yr == current_year else "#2196F3"
            for yr in milestone_df["year"]
        ]

        fig_ms = go.Figure()
        fig_ms.add_trace(go.Bar(
            x=milestone_df["year"],
            y=milestone_df["target"],
            marker_color=bar_colors,
            name="Year-end Target",
            hovertemplate="%{x}: $%{y:,.0f}<extra></extra>",
        ))

        # Current net worth marker on the current-year bar
        if end_of_current_year_target is not None:
            fig_ms.add_trace(go.Scatter(
                x=[current_year],
                y=[net_worth],
                mode="markers+text",
                marker=dict(color="#E91E63", size=12, symbol="diamond"),
                text=[f"Now: ${net_worth:,.0f}" if not hidden else "Now"],
                textposition="top center",
                name="Current Net Worth",
                hovertemplate=f"Current: ${net_worth:,.0f}<extra></extra>",
            ))

        fig_ms.update_layout(
            xaxis=dict(title="Year", tickmode="linear", dtick=1 if tgt_years <= 15 else 2),
            yaxis=dict(title="SGD", visible=not hidden),
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        )
        st.plotly_chart(fig_ms, width="stretch")

        if end_of_current_year_target is not None:
            gap = end_of_current_year_target - net_worth
            if gap > 0:
                st.subheader(
                    f"End-of-{current_year} target: ${end_of_current_year_target:,.0f} · \n"
                    f"Current: {net_worth:,.0f} · \n"
                    f"Gap: ${gap:,.0f}"
                )
            else:
                st.caption(f"You are already ahead of your end-of-{current_year} milestone!")


with tab_overview:
    overview_tab()


# --- Holdings (live) --------------------------------------------------------
@st.fragment(run_every=30)
def broker_holdings_fragment():
    usdsgd = get_last_usdsgd_rate(conn) or 1.0
    col_tiger, col_moomoo = st.columns(2)

    with col_tiger:
        st.markdown("**Tiger Brokers**")
        if st.session_state.get("tiger_holdings_error"):
            st.error(f"Could not fetch holdings: {st.session_state['tiger_holdings_error']}")
        elif st.session_state.get("tiger_holdings") is not None:
            positions = st.session_state["tiger_holdings"]
            if positions:
                pos_df = pd.DataFrame(positions)[
                    ["symbol", "quantity", "avg_cost", "market_price", "market_value", "currency"]
                ].copy()
                pos_df["market_value_sgd"] = pos_df.apply(
                    lambda r: r["market_value"] * usdsgd if r["currency"] == "USD" else r["market_value"], axis=1
                )
                pos_df.columns = ["Symbol", "Qty", "Avg Cost", "Market Price", "Market Value", "Currency", "Value (SGD)"]
                st.dataframe(pos_df, width='stretch', hide_index=True)
                total_sgd = pos_df["Value (SGD)"].sum()
                st.metric("Tiger Equities Total (SGD)", f"${total_sgd:,.2f}", help=f"USD converted at {usdsgd:.4f}")
            else:
                st.info("No open positions found.")
        else:
            st.info("Loading...")

    with col_moomoo:
        st.markdown("**MooMoo (Futu)**")
        if st.session_state.get("moomoo_holdings_error"):
            st.error(f"Could not fetch holdings: {st.session_state['moomoo_holdings_error']}")
        elif st.session_state.get("moomoo_accounts") is not None:
            accounts = st.session_state["moomoo_accounts"]
            if accounts:
                moomoo_total_sgd = 0.0
                for acc in accounts:
                    st.caption(f"Account {acc['acc_id']}")
                    positions = acc["positions"]
                    if positions:
                        pos_df = pd.DataFrame(positions)[
                            ["symbol", "quantity", "avg_cost", "market_price", "market_value", "currency", "market_value_sgd"]
                        ].copy()
                        pos_df.columns = ["Symbol", "Qty", "Avg Cost", "Market Price", "Market Value", "Currency", "Value (SGD)"]
                        st.dataframe(pos_df, width='stretch', hide_index=True)
                        moomoo_total_sgd += pos_df["Value (SGD)"].sum()
                    else:
                        st.info("No equity positions.")
                st.metric("MooMoo Equities Total (SGD)", f"${moomoo_total_sgd:,.2f}")
            else:
                st.info("No accounts found.")
        else:
            st.info("Loading...")

    updated_at = st.session_state.get("live_data_updated_at", "—")
    st.caption(f"Auto-refreshes every 30s · Last updated: {updated_at}")


with tab_equities:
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
        prices = st.session_state.get("cdp_prices", {})
        if prices:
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
        else:
            st.info("CDP prices loading... (auto-refreshes every 30s)")


# --- Crypto -----------------------------------------------------------------
with tab_crypto:
    st.subheader("Crypto")

    crypto_df = get_crypto_holdings(conn)

    edited_crypto = st.data_editor(
        crypto_df,
        column_config={
            "symbol": st.column_config.TextColumn("Symbol", required=True, width="small"),
            "quantity": st.column_config.NumberColumn("Quantity", min_value=0, format="%.6f", width="small"),
            "manual_price_sgd": st.column_config.NumberColumn("Price (SGD)", min_value=0, format="%.2f", width="small"),
        },
        num_rows="dynamic",
        width="stretch",
        hide_index=True,
        key="crypto_editor",
    )

    if st.button("Save Crypto Holdings", type="primary"):
        save_crypto_holdings(conn, edited_crypto)
        st.success("Saved.")
        st.rerun()

    if not crypto_df.empty:
        crypto_rows = []
        total_crypto_sgd = 0.0
        for _, row in crypto_df.iterrows():
            sym = str(row["symbol"]).upper()
            qty = float(row["quantity"] or 0)
            price = float(row["manual_price_sgd"] or 0)
            value = qty * price
            total_crypto_sgd += value
            crypto_rows.append({
                "Symbol": sym,
                "Quantity": qty,
                "Price (SGD)": price,
                "Value (SGD)": value,
            })
        crypto_val_df = pd.DataFrame(crypto_rows)
        st.dataframe(
            crypto_val_df,
            column_config={
                "Quantity": st.column_config.NumberColumn("Quantity", format="%.6f"),
                "Price (SGD)": st.column_config.NumberColumn("Price (SGD)", format="%.2f"),
                "Value (SGD)": st.column_config.NumberColumn("Value (SGD)", format="%.2f"),
            },
            width="stretch",
            hide_index=True,
        )
        st.metric("Crypto Total (SGD)", f"${total_crypto_sgd:,.2f}")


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


# --- Cash -------------------------------------------------------------------
with tab_cash:
    # MMF + Bank Accounts grand total at top
    moomoo_mmf_val = st.session_state.get("moomoo_mmf_sgd") or 0.0

    ba_df = get_bank_accounts(conn)
    usdsgd_cash_tab = get_last_usdsgd_rate(conn) or 1.0
    if ba_df.empty:
        bank_total_cash_tab = 0.0
    else:
        ba_tmp = ba_df.copy()
        for c in ["cash", "fixed_deposits", "outstanding_loans"]:
            ba_tmp[c] = ba_tmp[c].fillna(0).astype(float)
        ba_tmp["subtotal"] = ba_tmp["cash"] + ba_tmp["fixed_deposits"] - ba_tmp["outstanding_loans"]
        ba_tmp["subtotal_sgd"] = ba_tmp.apply(
            lambda r: r["subtotal"] * usdsgd_cash_tab if r["currency"] == "USD" else r["subtotal"], axis=1
        )
        bank_total_cash_tab = ba_tmp["subtotal_sgd"].sum()

    grand_cash_total = bank_total_cash_tab + moomoo_mmf_val
    st.metric("Total Cash (SGD)", f"${grand_cash_total:,.0f}")

    st.divider()
    st.markdown("**Money Market Funds (MooMoo)**")
    st.metric("MMF (SGD)", f"${moomoo_mmf_val:,.2f}")

    st.divider()
    st.markdown("**Bank Accounts**")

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
        st.metric("Bank Accounts Total (SGD)", f"${grand_total:,.2f}", help=f"Sum of all account totals in SGD{rate_note}")

    if st.button("Save Changes", type="primary"):
        save_bank_accounts(conn, edited_ba if not edited_ba.empty else ba_df)
        st.success("Saved.")
        st.rerun()
