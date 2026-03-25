from datetime import datetime

import requests
import yfinance as yf
from futu import OpenSecTradeContext, RET_OK, SecurityFirm, TrdEnv, TrdMarket

MOOMOO_HOST = "127.0.0.1"
MOOMOO_PORT = 11111
FX_API_URL = "https://open.er-api.com/v6/latest/USD"
FALLBACK_USDSGD = 1.35  # stale placeholder — only used if FX API is unreachable

# Only SG accounts are available
_MARKETS = [
    (TrdMarket.SG, SecurityFirm.FUTUSG),
]


def get_usdsgd_rate() -> float:
    try:
        resp = requests.get(FX_API_URL, timeout=5)
        resp.raise_for_status()
        return float(resp.json()["rates"]["SGD"])
    except Exception as exc:
        print(f"Warning: could not fetch FX rate ({exc}), using fallback {FALLBACK_USDSGD}")
        return FALLBACK_USDSGD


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


def get_positions_live() -> list[dict]:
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

    total_cash_sgd = cash_sgd + cash_usd * usdsgd
    equities_sgd = 0.0
    for pos in positions:
        if pos["currency"] == "USD":
            pos["market_value_sgd"] = pos["market_value"] * usdsgd
        else:
            pos["market_value_sgd"] = pos["market_value"]
        equities_sgd += pos["market_value_sgd"]

    now = datetime.now()
    snapshot = {
        "captured_at": now.isoformat(),
        "date": now.date().isoformat(),
        "total_sgd": total_cash_sgd + equities_sgd,
        "cash_sgd": total_cash_sgd,
        "equities_sgd": equities_sgd,
        "usdsgd_rate": usdsgd,
    }

    return snapshot, positions
