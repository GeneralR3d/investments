import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd

DB_PATH = Path(__file__).parent / "portfolio.db"


def init_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS snapshots (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            captured_at  TEXT NOT NULL,
            date         TEXT NOT NULL,
            total_sgd    REAL,
            cash_sgd     REAL,
            equities_sgd REAL,
            usdsgd_rate  REAL,
            broker       TEXT DEFAULT 'tiger'
        )
    """)
    # Migration: add broker column to existing databases
    try:
        conn.execute("ALTER TABLE snapshots ADD COLUMN broker TEXT DEFAULT 'tiger'")
    except sqlite3.OperationalError:
        pass  # Column already exists
    conn.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_id      INTEGER REFERENCES snapshots(id),
            symbol           TEXT,
            quantity         REAL,
            avg_cost         REAL,
            market_price     REAL,
            market_value     REAL,
            currency         TEXT,
            market_value_sgd REAL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS bank_accounts (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            bank_name         TEXT NOT NULL,
            account_name      TEXT NOT NULL,
            cash              REAL DEFAULT 0,
            fixed_deposits    REAL DEFAULT 0,
            outstanding_loans REAL DEFAULT 0,
            currency          TEXT DEFAULT 'SGD'
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cdp_holdings (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol   TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS bank_account_snapshots (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            date                  TEXT NOT NULL UNIQUE,
            cash_sgd              REAL DEFAULT 0,
            fixed_deposits_sgd    REAL DEFAULT 0,
            outstanding_loans_sgd REAL DEFAULT 0,
            total_sgd             REAL DEFAULT 0,
            captured_at           TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS crypto_holdings (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol           TEXT NOT NULL,
            quantity         REAL NOT NULL DEFAULT 0,
            manual_price_sgd REAL NOT NULL DEFAULT 0
        )
    """)
    conn.commit()
    return conn


def save_snapshot(conn: sqlite3.Connection, snapshot: dict, positions: list[dict], broker: str = "tiger") -> int:
    cursor = conn.execute(
        """INSERT INTO snapshots (captured_at, date, total_sgd, cash_sgd, equities_sgd, usdsgd_rate, broker)
           VALUES (:captured_at, :date, :total_sgd, :cash_sgd, :equities_sgd, :usdsgd_rate, :broker)""",
        {**snapshot, "broker": broker},
    )
    snapshot_id = cursor.lastrowid
    for pos in positions:
        conn.execute(
            """INSERT INTO positions
               (snapshot_id, symbol, quantity, avg_cost, market_price, market_value, currency, market_value_sgd)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                snapshot_id,
                pos.get("symbol"),
                pos.get("quantity"),
                pos.get("avg_cost"),
                pos.get("market_price"),
                pos.get("market_value"),
                pos.get("currency"),
                pos.get("market_value_sgd"),
            ),
        )
    conn.commit()
    return snapshot_id


def get_snapshots(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query("SELECT * FROM snapshots ORDER BY date ASC", conn)


def get_latest_snapshot_date(conn: sqlite3.Connection, broker: str | None = None) -> str | None:
    if broker is None:
        row = conn.execute(
            "SELECT date FROM snapshots ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT date FROM snapshots WHERE broker = ? ORDER BY captured_at DESC LIMIT 1",
            (broker,),
        ).fetchone()
    return row[0] if row else None


def save_bank_account_snapshot(
    conn: sqlite3.Connection,
    date: str,
    total_sgd: float,
    cash_sgd: float = 0.0,
    fixed_deposits_sgd: float = 0.0,
    outstanding_loans_sgd: float = 0.0,
) -> None:
    conn.execute(
        """
        INSERT INTO bank_account_snapshots
            (date, cash_sgd, fixed_deposits_sgd, outstanding_loans_sgd, total_sgd, captured_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(date) DO UPDATE SET
            cash_sgd              = excluded.cash_sgd,
            fixed_deposits_sgd    = excluded.fixed_deposits_sgd,
            outstanding_loans_sgd = excluded.outstanding_loans_sgd,
            total_sgd             = excluded.total_sgd,
            captured_at           = excluded.captured_at
        """,
        (date, cash_sgd, fixed_deposits_sgd, outstanding_loans_sgd, total_sgd, datetime.now().isoformat()),
    )
    conn.commit()


def get_combined_daily_totals(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        """
        WITH latest AS (
            SELECT * FROM snapshots s1
            WHERE captured_at = (
                SELECT MAX(captured_at) FROM snapshots s2
                WHERE s2.date = s1.date AND s2.broker = s1.broker
            )
        )
        SELECT l.date,
               SUM(CASE WHEN l.broker != 'crypto' THEN l.equities_sgd ELSE 0 END) AS equities_sgd,
               SUM(CASE WHEN l.broker != 'crypto' THEN l.cash_sgd ELSE 0 END)
                   + COALESCE(b.total_sgd, 0) AS total_cash_sgd,
               SUM(CASE WHEN l.broker = 'crypto' THEN l.total_sgd ELSE 0 END) AS crypto_sgd,
               SUM(CASE WHEN l.broker != 'crypto' THEN l.equities_sgd ELSE 0 END)
                   + SUM(CASE WHEN l.broker != 'crypto' THEN l.cash_sgd ELSE 0 END)
                   + COALESCE(b.total_sgd, 0)
                   + SUM(CASE WHEN l.broker = 'crypto' THEN l.total_sgd ELSE 0 END) AS net_worth_sgd,
               AVG(l.usdsgd_rate) AS usdsgd_rate,
               COALESCE(b.total_sgd, 0) AS bank_total_sgd
        FROM latest l
        LEFT JOIN bank_account_snapshots b ON l.date = b.date
        GROUP BY l.date
        ORDER BY l.date ASC
        """,
        conn,
    )


def get_positions_for_snapshot(conn: sqlite3.Connection, snapshot_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM positions WHERE snapshot_id = ?", conn, params=(snapshot_id,)
    )


_BANK_COLS = ["bank_name", "account_name", "cash", "fixed_deposits", "outstanding_loans", "currency"]


def get_bank_accounts(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM bank_accounts ORDER BY id ASC", conn)
    if df.empty:
        return pd.DataFrame(columns=_BANK_COLS)
    return df[_BANK_COLS]


def save_bank_accounts(conn: sqlite3.Connection, df: pd.DataFrame) -> None:
    conn.execute("DELETE FROM bank_accounts")
    for _, row in df.iterrows():
        if not row.get("bank_name") and not row.get("account_name"):
            continue
        conn.execute(
            """INSERT INTO bank_accounts (bank_name, account_name, cash, fixed_deposits, outstanding_loans, currency)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                row.get("bank_name", ""),
                row.get("account_name", ""),
                float(row.get("cash") or 0),
                float(row.get("fixed_deposits") or 0),
                float(row.get("outstanding_loans") or 0),
                row.get("currency", "SGD"),
            ),
        )
    conn.commit()


_CDP_COLS = ["symbol", "quantity"]


def get_cdp_holdings(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM cdp_holdings ORDER BY id ASC", conn)
    if df.empty:
        return pd.DataFrame(columns=_CDP_COLS)
    return df[_CDP_COLS]


def save_cdp_holdings(conn: sqlite3.Connection, df: pd.DataFrame) -> None:
    conn.execute("DELETE FROM cdp_holdings")
    for _, row in df.iterrows():
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        conn.execute(
            "INSERT INTO cdp_holdings (symbol, quantity) VALUES (?, ?)",
            (symbol, float(row.get("quantity") or 0)),
        )
    conn.commit()


_CRYPTO_COLS = ["symbol", "quantity", "manual_price_sgd"]


def get_crypto_holdings(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM crypto_holdings ORDER BY id ASC", conn)
    if df.empty:
        return pd.DataFrame(columns=_CRYPTO_COLS)
    return df[_CRYPTO_COLS]


def save_crypto_holdings(conn: sqlite3.Connection, df: pd.DataFrame) -> None:
    conn.execute("DELETE FROM crypto_holdings")
    for _, row in df.iterrows():
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        conn.execute(
            "INSERT INTO crypto_holdings (symbol, quantity, manual_price_sgd) VALUES (?, ?, ?)",
            (symbol, float(row.get("quantity") or 0), float(row.get("manual_price_sgd") or 0)),
        )
    conn.commit()


def has_snapshot_today(conn: sqlite3.Connection) -> bool:
    today = date.today().isoformat()
    row = conn.execute(
        "SELECT 1 FROM snapshots WHERE date = ? LIMIT 1", (today,)
    ).fetchone()
    return row is not None


def get_last_usdsgd_rate(conn: sqlite3.Connection) -> float | None:
    row = conn.execute(
        "SELECT usdsgd_rate FROM snapshots ORDER BY captured_at DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None
