
import sqlite3
import logging
from contextlib import contextmanager
from datetime import datetime, timezone

from config import (
    DATABASE_PATH,
    INITIAL_CAPITAL_USD,
    DATABASE_TIMEOUT_SECONDS,
    DATABASE_BUSY_TIMEOUT_MS,
)

logger = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def get_connection():
    con = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=DATABASE_TIMEOUT_SECONDS,
        isolation_level=None,
    )

    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(
        f"PRAGMA busy_timeout = {int(DATABASE_BUSY_TIMEOUT_MS)}"
    )

    return con


@contextmanager
def database_transaction():
    con = get_connection()

    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()

    except Exception:
        con.rollback()
        raise

    finally:
        con.close()


def initialize_database():

    con = get_connection()

    try:
        con.execute("PRAGMA journal_mode = WAL")
    finally:
        con.close()

    with database_transaction() as con:

        con.execute("""
            CREATE TABLE IF NOT EXISTS paper_account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                initial_capital REAL NOT NULL,
                cash_balance REAL NOT NULL,
                realized_pnl REAL NOT NULL DEFAULT 0,
                total_fees REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_address TEXT NOT NULL UNIQUE,
                symbol TEXT,
                quantity REAL NOT NULL,
                entry_price REAL NOT NULL,
                invested_usd REAL NOT NULL,
                entry_fee REAL NOT NULL DEFAULT 0,
                current_price REAL NOT NULL,
                unrealized_pnl REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'OPEN',
                opened_at TEXT NOT NULL,
                closed_at TEXT
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id TEXT NOT NULL UNIQUE,
                token_address TEXT NOT NULL,
                symbol TEXT,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                price REAL NOT NULL,
                amount_usd REAL NOT NULL,
                fee_usd REAL NOT NULL DEFAULT 0,
                slippage_bps REAL NOT NULL DEFAULT 0,
                realized_pnl REAL,
                trader_username TEXT,
                transaction_signature TEXT,
                created_at TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS monitored_traders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                wallet TEXT UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS detected_transactions (
                signature TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                token_address TEXT,
                transaction_type TEXT,
                processed INTEGER NOT NULL DEFAULT 0,
                detected_at TEXT NOT NULL,
                processed_at TEXT,
                PRIMARY KEY (signature, wallet_address)
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS token_analysis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_address TEXT NOT NULL,
                score REAL,
                decision TEXT NOT NULL,
                risk_level TEXT,
                analysis_json TEXT,
                analyzed_at TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS system_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                details_json TEXT,
                created_at TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_positions_status
            ON positions(status)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_trades_created_at
            ON trades(created_at)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_detected_processed
            ON detected_transactions(processed)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_detected_wallet
            ON detected_transactions(wallet_address)
        """)

        now = utc_now()

        con.execute("""
            INSERT OR IGNORE INTO paper_account (
                id,
                initial_capital,
                cash_balance,
                realized_pnl,
                total_fees,
                created_at,
                updated_at
            )
            VALUES (1, ?, ?, 0, 0, ?, ?)
        """, (
            INITIAL_CAPITAL_USD,
            INITIAL_CAPITAL_USD,
            now,
            now,
        ))

    logger.info("Database initialized successfully.")


def get_account():
    con = get_connection()

    try:
        row = con.execute("""
            SELECT *
            FROM paper_account
            WHERE id = 1
        """).fetchone()

        return dict(row) if row else None

    finally:
        con.close()


def get_available_balance():
    account = get_account()

    return (
        float(account["cash_balance"])
        if account else 0.0
    )


def get_realized_pnl():
    account = get_account()

    return (
        float(account["realized_pnl"])
        if account else 0.0
    )


def get_open_positions():
    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM positions
            WHERE status = 'OPEN'
            ORDER BY opened_at ASC
        """).fetchall()

        return [dict(row) for row in rows]

    finally:
        con.close()


def get_open_position_count():
    con = get_connection()

    try:
        row = con.execute("""
            SELECT COUNT(*) AS total
            FROM positions
            WHERE status = 'OPEN'
        """).fetchone()

        return int(row["total"])

    finally:
        con.close()


def get_open_exposure():
    con = get_connection()

    try:
        row = con.execute("""
            SELECT COALESCE(SUM(invested_usd), 0) AS exposure
            FROM positions
            WHERE status = 'OPEN'
        """).fetchone()

        return float(row["exposure"])

    finally:
        con.close()


def get_unrealized_pnl():
    con = get_connection()

    try:
        row = con.execute("""
            SELECT COALESCE(SUM(unrealized_pnl), 0) AS pnl
            FROM positions
            WHERE status = 'OPEN'
        """).fetchone()

        return float(row["pnl"])

    finally:
        con.close()


def get_recent_trades(limit=20):
    limit = max(1, min(int(limit), 500))

    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM trades
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

        return [dict(row) for row in rows]

    finally:
        con.close()


def get_monitored_traders():
    con = get_connection()

    try:
        rows = con.execute("""
            SELECT
                id,
                username,
                wallet,
                wallet AS wallet_address,
                enabled,
                created_at,
                updated_at
            FROM monitored_traders
            WHERE enabled = 1
            ORDER BY username ASC
        """).fetchall()

        return [dict(row) for row in rows]

    finally:
        con.close()


def transaction_already_seen(signature, wallet_address):
    con = get_connection()

    try:
        row = con.execute("""
            SELECT 1
            FROM detected_transactions
            WHERE signature = ?
              AND wallet_address = ?
            LIMIT 1
        """, (
            signature,
            wallet_address,
        )).fetchone()

        return row is not None

    finally:
        con.close()


def save_detected_transaction(
    signature,
    wallet_address,
    token_address=None,
    transaction_type=None,
):

    if not signature or not wallet_address:
        return False

    with database_transaction() as con:

        cursor = con.execute("""
            INSERT OR IGNORE INTO detected_transactions (
                signature,
                wallet_address,
                token_address,
                transaction_type,
                processed,
                detected_at
            )
            VALUES (?, ?, ?, ?, 0, ?)
        """, (
            signature,
            wallet_address,
            token_address,
            transaction_type,
            utc_now(),
        ))

        return cursor.rowcount == 1


def mark_transaction_processed(signature, wallet_address):

    with database_transaction() as con:

        cursor = con.execute("""
            UPDATE detected_transactions
            SET processed = 1,
                processed_at = ?
            WHERE signature = ?
              AND wallet_address = ?
        """, (
            utc_now(),
            signature,
            wallet_address,
        ))

        return cursor.rowcount == 1


def save_token_analysis(
    token_address,
    score,
    decision,
    risk_level=None,
    analysis_json=None,
):

    with database_transaction() as con:

        con.execute("""
            INSERT INTO token_analysis (
                token_address,
                score,
                decision,
                risk_level,
                analysis_json,
                analyzed_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            token_address,
            score,
            decision,
            risk_level,
            analysis_json,
            utc_now(),
        ))


def log_event(
    level,
    event_type,
    message,
    details_json=None,
):

    with database_transaction() as con:

        con.execute("""
            INSERT INTO system_events (
                level,
                event_type,
                message,
                details_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            level,
            event_type,
            message,
            details_json,
            utc_now(),
        ))


def get_database_status():

    con = get_connection()

    try:
        con.execute("SELECT 1")

        account = con.execute("""
            SELECT cash_balance, initial_capital
            FROM paper_account
            WHERE id = 1
        """).fetchone()

        return {
            "connected": True,
            "account_initialized": account is not None,
            "cash_balance": (
                float(account["cash_balance"])
                if account else None
            ),
        }

    finally:
        con.close()
