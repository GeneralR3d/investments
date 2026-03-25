"""Growth analytics: CAGR calculations and net worth projections."""

from datetime import datetime

import numpy as np
import pandas as pd


def compute_cagr(df: pd.DataFrame, value_col: str = "net_worth_sgd", date_col: str = "date") -> float | None:
    """Return annualised CAGR between the first and last rows of *df*.

    Returns None when there is fewer than 2 data points or < 30 days of history.
    """
    if len(df) < 2:
        return None
    start_val = df[value_col].iloc[0]
    end_val = df[value_col].iloc[-1]
    if start_val <= 0:
        return None
    start_date = pd.to_datetime(df[date_col].iloc[0])
    end_date = pd.to_datetime(df[date_col].iloc[-1])
    years = (end_date - start_date).days / 365.25
    if years < 30 / 365.25:
        return None
    return (end_val / start_val) ** (1 / years) - 1


def compute_cagr_components(df: pd.DataFrame) -> dict[str, float | None]:
    """Compute CAGR for each asset class + net worth.

    Expects a DataFrame from ``get_combined_daily_totals()`` with columns:
    date, net_worth_sgd, equities_sgd, total_cash_sgd, crypto_sgd.
    """
    return {
        "net_worth": compute_cagr(df, "net_worth_sgd"),
        "equities": compute_cagr(df, "equities_sgd"),
        "cash": compute_cagr(df, "total_cash_sgd"),
        "crypto": compute_cagr(df, "crypto_sgd"),
    }


def project_growth(
    current_value: float,
    annual_rate: float,
    years: int = 10,
    monthly_contribution: float = 0.0,
) -> pd.DataFrame:
    """Project future net worth using compound growth + optional monthly contributions.

    Returns a DataFrame with columns: month, date, value.
    """
    months = years * 12
    monthly_rate = (1 + annual_rate) ** (1 / 12) - 1
    today = datetime.today()

    records = [{"month": 0, "date": today, "value": current_value}]
    value = current_value
    for m in range(1, months + 1):
        value = value * (1 + monthly_rate) + monthly_contribution
        future_date = _add_months(today, m)
        records.append({"month": m, "date": future_date, "value": value})

    return pd.DataFrame(records)


def project_growth_range(
    current_value: float,
    base_rate: float,
    years: int = 10,
    monthly_contribution: float = 0.0,
    spread: float = 0.03,
) -> pd.DataFrame:
    """Project base, optimistic (+spread), and pessimistic (-spread) scenarios.

    Returns a DataFrame with columns: month, date, base, optimistic, pessimistic.
    """
    base = project_growth(current_value, base_rate, years, monthly_contribution)
    optimistic = project_growth(current_value, base_rate + spread, years, monthly_contribution)
    pessimistic = project_growth(current_value, max(base_rate - spread, 0.0), years, monthly_contribution)

    result = base[["month", "date"]].copy()
    result["base"] = base["value"]
    result["optimistic"] = optimistic["value"]
    result["pessimistic"] = pessimistic["value"]
    return result


def required_monthly_contribution(
    current_value: float,
    target_value: float,
    annual_rate: float,
    years: int,
) -> float | None:
    """Calculate the fixed monthly contribution needed to reach *target_value*.

    Uses the future value of an annuity formula.
    Returns None if the target is already met or inputs are invalid.
    """
    if target_value <= current_value or years <= 0:
        return None
    months = years * 12
    monthly_rate = (1 + annual_rate) ** (1 / 12) - 1
    # FV of current lump sum
    fv_lump = current_value * (1 + monthly_rate) ** months
    gap = target_value - fv_lump
    if gap <= 0:
        return 0.0
    if monthly_rate == 0:
        return gap / months
    # FV of annuity: PMT * [((1+r)^n - 1) / r]
    annuity_factor = ((1 + monthly_rate) ** months - 1) / monthly_rate
    return gap / annuity_factor


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _add_months(dt: datetime, months: int) -> datetime:
    """Add *months* to a datetime, clamping day to last day of target month."""
    month = dt.month - 1 + months
    year = dt.year + month // 12
    month = month % 12 + 1
    import calendar
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)
