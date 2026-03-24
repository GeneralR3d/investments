import sqlite3
from pathlib import Path

import pandas as pd

DB_PATH = Path(__file__).parent / "portfolio.db"


def init_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS snapshots (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            captured_at  TEXT NOT NULL,
            date         TEXT NOT NULL,
            total_sgd    REAL,
            cash_sgd     REAL,
            equities_sgd REAL,
            usdsgd_rate  REAL
        )
    """)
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
    try:
        conn.execute("ALTER TABLE snapshots ADD COLUMN broker TEXT NOT NULL DEFAULT 'tiger'")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists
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


def get_combined_daily_totals(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        """
        SELECT date,
               SUM(total_sgd)    AS total_sgd,
               SUM(cash_sgd)     AS cash_sgd,
               SUM(equities_sgd) AS equities_sgd,
               AVG(usdsgd_rate)  AS usdsgd_rate
        FROM snapshots
        GROUP BY date
        ORDER BY date ASC
        """,
        conn,
    )


def get_positions_for_snapshot(conn: sqlite3.Connection, snapshot_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM positions WHERE snapshot_id = ?", conn, params=(snapshot_id,)
    )
