from datetime import date, datetime
from pathlib import Path

from tigeropen.tiger_open_config import TigerOpenClientConfig
from tigeropen.trade.trade_client import TradeClient
from tigeropen.quote.quote_client import QuoteClient

PROPS_PATH = str(Path(__file__).parent)
ACCOUNT = "50595126"


def get_client_config() -> TigerOpenClientConfig:
    return TigerOpenClientConfig(props_path=PROPS_PATH)


def get_positions(trade_client: TradeClient, account: str) -> list[dict]:
    raw = trade_client.get_positions(account=account)
    result = []
    for pos in raw:
        symbol = getattr(pos.contract, "symbol", None) if hasattr(pos, "contract") else getattr(pos, "symbol", None)
        currency = (
            getattr(pos, "currency", None)
            or getattr(getattr(pos, "contract", None), "currency", None)
            or "USD"
        )
        avg_cost = getattr(pos, "average_cost", None) or getattr(pos, "avg_cost", None) or 0.0
        result.append({
            "symbol": symbol,
            "quantity": getattr(pos, "quantity", 0),
            "avg_cost": float(avg_cost) if avg_cost else 0.0,
            "market_price": float(getattr(pos, "market_price", 0) or 0),
            "market_value": float(getattr(pos, "market_value", 0) or 0),
            "currency": currency,
        })
    return result


def get_cash_balance(trade_client: TradeClient, account: str) -> dict:
    assets = trade_client.get_assets(account=account)
    cash_sgd = 0.0
    cash_usd = 0.0

    items = assets if isinstance(assets, list) else [assets]
    for item in items:
        currency = getattr(item, "currency", "SGD") or "SGD"
        cash = float(getattr(item, "cash", 0) or 0)
        if currency == "SGD":
            cash_sgd += cash
        elif currency == "USD":
            cash_usd += cash

    return {"cash_sgd": cash_sgd, "cash_usd": cash_usd}


def get_usdsgd_rate(quote_client: QuoteClient) -> float:
    # get_financial_exchange_rate returns "how many units of currency per 1 USD"
    today = date.today().isoformat()
    df = quote_client.get_financial_exchange_rate(["USD", "SGD"], today)
    if df is None or df.empty:
        raise RuntimeError("get_financial_exchange_rate returned no data")
    df = df.set_index("currency")
    usd_val = float(df.loc["USD", "value"])
    sgd_val = float(df.loc["SGD", "value"])
    return sgd_val / usd_val



def capture_snapshot(account: str = ACCOUNT) -> tuple[dict, list[dict]]:
    config = get_client_config()
    trade_client = TradeClient(config)
    quote_client = QuoteClient(config)

    positions = get_positions(trade_client, account)
    cash_data = get_cash_balance(trade_client, account)
    usdsgd = get_usdsgd_rate(quote_client)

    # Convert all values to SGD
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
