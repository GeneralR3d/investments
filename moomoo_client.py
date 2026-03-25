from datetime import datetime

import requests
import yfinance as yf
from futu import OpenSecTradeContext, RET_OK, SecurityFirm, TrdEnv, TrdMarket

MOOMOO_HOST = "127.0.0.1"
MOOMOO_PORT = 11111
# All real accounts are under FUTUSG; NONE filter makes all markets visible
SECURITY_FIRM = SecurityFirm.FUTUSG
FX_API_URL = "https://open.er-api.com/v6/latest/USD"
FALLBACK_RATES = {"USDSGD": 1.35, "HKDSGD": 0.173}

# Only SG accounts are available
_MARKETS = [
    (TrdMarket.SG, SecurityFirm.FUTUSG),
]


def _open_ctx() -> OpenSecTradeContext:
    return OpenSecTradeContext(
        filter_trdmarket=TrdMarket.NONE,
        host=MOOMOO_HOST,
        port=MOOMOO_PORT,
        security_firm=SECURITY_FIRM,
    )


def get_fx_rates() -> dict:
    """Returns {'USDSGD': float, 'HKDSGD': float}."""
    try:
        resp = requests.get(FX_API_URL, timeout=5)
        resp.raise_for_status()
        rates = resp.json()["rates"]
        usd_to_sgd = float(rates["SGD"])
        usd_to_hkd = float(rates["HKD"])
        return {"USDSGD": usd_to_sgd, "HKDSGD": usd_to_sgd / usd_to_hkd}
    except Exception as exc:
        print(f"Warning: could not fetch FX rates ({exc}), using fallback {FALLBACK_RATES}")
        return FALLBACK_RATES


def _open_ctx(market, security_firm) -> OpenSecTradeContext:
    return OpenSecTradeContext(
        filter_trdmarket=market,
        security_firm=security_firm,
        host=MOOMOO_HOST,
        port=MOOMOO_PORT,
    )


def get_sgx_prices(symbols: list[str]) -> dict[str, float]:
    """Return {symbol: last_price_sgd} for the given SGX tickers via Yahoo Finance."""
    if not symbols:
        return {}
    # Append .SI if not already present
    yf_tickers = [s if s.upper().endswith(".SI") else f"{s.upper()}.SI" for s in symbols]
    data = yf.download(yf_tickers, period="2d", auto_adjust=True, progress=False)
    if data.empty or "Close" not in data:
        return {}
    close = data["Close"].iloc[-1]
    prices: dict[str, float] = {}
    for sym, yf_ticker in zip(symbols, yf_tickers):
        price = close.get(yf_ticker, None)
        if price is not None and not (hasattr(price, "__float__") and __import__("math").isnan(float(price))):
            prices[sym.upper()] = float(price)
    return prices


def _get_real_acc_ids() -> list[int]:
    """Return IDs of all real NORMAL accounts."""
    with _open_ctx() as ctx:
        ret, data = ctx.get_acc_list()
    if ret != RET_OK or data.empty:
        return []
    real = data[(data["trd_env"] == "REAL") & (data["acc_role"] == "NORMAL")]
    return [int(v) for v in real["acc_id"].tolist()]


def _get_positions(trd_ctx: OpenSecTradeContext, acc_id: int) -> list[dict]:
    ret, data = trd_ctx.position_list_query(trd_env=TrdEnv.REAL, acc_id=acc_id)
    if ret != RET_OK or data.empty:
        return []
    result = []
    for market, firm in _MARKETS:
        with _open_ctx(market, firm) as ctx:
            ret, data = ctx.position_list_query(trd_env=TrdEnv.REAL)
            if ret != RET_OK:
                raise RuntimeError(f"position_list_query failed: {data}")
            if data.empty:
                continue
            for _, row in data.iterrows():
                symbol = str(row["code"]).split(".", 1)[-1]
                result.append({
                    "symbol": symbol,
                    "quantity": float(row.get("qty", 0) or 0),
                    "avg_cost": float(row.get("cost_price", 0) or 0),
                    "market_price": float(row.get("last_price", 0) or 0),
                    "market_value": float(row.get("market_val", 0) or 0),
                    "currency": str(row.get("currency", "USD")),
                })
    return result


def capture_snapshot() -> tuple[dict, list[dict]]:
    usdsgd = get_usdsgd_rate()
    positions = []
    cash_sgd = 0.0
    cash_usd = 0.0

    for market, firm in _MARKETS:
        with _open_ctx(market, firm) as ctx:
            ret, data = ctx.position_list_query(trd_env=TrdEnv.REAL)
            if ret != RET_OK:
                raise RuntimeError(f"position_list_query failed: {data}")
            if not data.empty:
                for _, row in data.iterrows():
                    symbol = str(row["code"]).split(".", 1)[-1]
                    positions.append({
                        "symbol": symbol,
                        "quantity": float(row.get("qty", 0) or 0),
                        "avg_cost": float(row.get("cost_price", 0) or 0),
                        "market_price": float(row.get("last_price", 0) or 0),
                        "market_value": float(row.get("market_val", 0) or 0),
                        "currency": str(row.get("currency", "USD")),
                    })

            ret2, info = ctx.accinfo_query(trd_env=TrdEnv.REAL)
            if ret2 != RET_OK:
                raise RuntimeError(f"accinfo_query failed: {info}")
            for _, row in info.iterrows():
                currency = str(row.get("currency", "USD"))
                cash = float(row.get("cash", 0) or 0)
                if currency == "SGD":
                    cash_sgd += cash
                elif currency == "USD":
                    cash_usd += cash
def _to_sgd(amount: float, currency: str, rates: dict) -> float:
    if currency == "SGD":
        return amount
    if currency == "USD":
        return amount * rates["USDSGD"]
    if currency == "HKD":
        return amount * rates["HKDSGD"]
    if amount != 0.0:
        print(f"Warning: unknown cash currency '{currency}' with amount {amount}, treating as SGD")
    return amount


def _fund_position(row, rates: dict) -> dict | None:
    """Return a synthetic MMF position if the account holds fund assets.

    fund_assets is reported in the account's base currency (HKD).
    The underlying fund is USD-denominated, so we back-convert HKD → USD.
    """
    raw = row.get("fund_assets", 0)
    fund_hkd = float(raw) if str(raw) not in ("", "N/A", "nan", "None") else 0.0
    if fund_hkd <= 0:
        return None
    fund_usd = fund_hkd * rates["HKDSGD"] / rates["USDSGD"]
    return {
        "symbol": "MMF",
        "quantity": 1,
        "avg_cost": 0.0,
        "market_price": round(fund_usd, 2),
        "market_value": round(fund_usd, 2),
        "currency": "USD",
    }


def capture_snapshot() -> tuple[dict, list[dict]]:
    rates = get_fx_rates()
    acc_ids = _get_real_acc_ids()
    if not acc_ids:
        raise RuntimeError("No real NORMAL accounts found via MooMoo OpenAPI")

    all_positions: list[dict] = []
    total_cash_sgd = 0.0

    with _open_ctx() as trd_ctx:
        for acc_id in acc_ids:
            all_positions.extend(_get_positions(trd_ctx, acc_id))

            # accinfo gives cash (in base currency) + fund_assets
            ret, data = trd_ctx.accinfo_query(trd_env=TrdEnv.REAL, acc_id=acc_id)
            if ret == RET_OK and not data.empty:
                row = data.iloc[0]
                currency = str(row.get("currency", "HKD"))
                cash = float(row.get("cash", 0) or 0)
                total_cash_sgd += _to_sgd(cash, currency, rates)

                fund_pos = _fund_position(row, rates)
                if fund_pos:
                    all_positions.append(fund_pos)

    total_cash_sgd = cash_sgd + cash_usd * usdsgd
    equities_sgd = 0.0
    for pos in all_positions:
        pos["market_value_sgd"] = _to_sgd(pos["market_value"], pos["currency"], rates)
        equities_sgd += pos["market_value_sgd"]

    now = datetime.now()
    snapshot = {
        "captured_at": now.isoformat(),
        "date": now.date().isoformat(),
        "total_sgd": total_cash_sgd + equities_sgd,
        "cash_sgd": total_cash_sgd,
        "equities_sgd": equities_sgd,
        "usdsgd_rate": rates["USDSGD"],
    }

    return snapshot, all_positions


def get_positions_live() -> list[dict]:
    rates = get_fx_rates()
    acc_ids = _get_real_acc_ids()
    if not acc_ids:
        return []
    all_positions: list[dict] = []
    with _open_ctx() as trd_ctx:
        for acc_id in acc_ids:
            all_positions.extend(_get_positions(trd_ctx, acc_id))

            ret, data = trd_ctx.accinfo_query(trd_env=TrdEnv.REAL, acc_id=acc_id)
            if ret == RET_OK and not data.empty:
                fund_pos = _fund_position(data.iloc[0], rates)
                if fund_pos:
                    all_positions.append(fund_pos)
    return all_positions
