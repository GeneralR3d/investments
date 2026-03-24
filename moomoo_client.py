from datetime import datetime

import requests
from futu import OpenSecTradeContext, RET_OK, TrdEnv

MOOMOO_HOST = "127.0.0.1"
MOOMOO_PORT = 11111
FX_API_URL = "https://open.er-api.com/v6/latest/USD"
FALLBACK_USDSGD = 1.35  # stale placeholder — only used if FX API is unreachable


def get_usdsgd_rate() -> float:
    try:
        resp = requests.get(FX_API_URL, timeout=5)
        resp.raise_for_status()
        return float(resp.json()["rates"]["SGD"])
    except Exception as exc:
        print(f"Warning: could not fetch FX rate ({exc}), using fallback {FALLBACK_USDSGD}")
        return FALLBACK_USDSGD


def get_positions(trd_ctx: OpenSecTradeContext) -> list[dict]:
    ret, data = trd_ctx.position_list_query(trd_env=TrdEnv.REAL)
    if ret != RET_OK:
        raise RuntimeError(f"position_list_query failed: {data}")
    if data.empty:
        return []
    result = []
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


def get_cash_balance(trd_ctx: OpenSecTradeContext) -> dict:
    ret, data = trd_ctx.accinfo_query(trd_env=TrdEnv.REAL)
    if ret != RET_OK:
        raise RuntimeError(f"accinfo_query failed: {data}")
    cash_sgd = 0.0
    cash_usd = 0.0
    for _, row in data.iterrows():
        currency = str(row.get("currency", "USD"))
        cash = float(row.get("cash", 0) or 0)
        if currency == "SGD":
            cash_sgd += cash
        elif currency == "USD":
            cash_usd += cash
    return {"cash_sgd": cash_sgd, "cash_usd": cash_usd}


def capture_snapshot() -> tuple[dict, list[dict]]:
    usdsgd = get_usdsgd_rate()

    with OpenSecTradeContext(host=MOOMOO_HOST, port=MOOMOO_PORT) as trd_ctx:
        positions = get_positions(trd_ctx)
        cash_data = get_cash_balance(trd_ctx)

    cash_sgd = cash_data["cash_sgd"] + cash_data["cash_usd"] * usdsgd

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
        "total_sgd": cash_sgd + equities_sgd,
        "cash_sgd": cash_sgd,
        "equities_sgd": equities_sgd,
        "usdsgd_rate": usdsgd,
    }

    return snapshot, positions


def get_positions_live() -> list[dict]:
    with OpenSecTradeContext(host=MOOMOO_HOST, port=MOOMOO_PORT) as trd_ctx:
        return get_positions(trd_ctx)
