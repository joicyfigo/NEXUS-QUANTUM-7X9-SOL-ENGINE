
import sqlite3
import logging
import math
import json

from contextlib import contextmanager
from datetime import datetime, timezone

from config import (
    DATABASE_PATH,
    INITIAL_CAPITAL_USD,
    DATABASE_TIMEOUT_SECONDS,
    DATABASE_BUSY_TIMEOUT_MS,
)


logger = logging.getLogger(__name__)


# ============================================================
# VALIDATION
# ============================================================

def _valid_number(value, minimum=None):
    if isinstance(value, bool):
        return False

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False

    if not math.isfinite(number):
        return False

    if minimum is not None and number < minimum:
        return False

    return True


def _required_text(value, max_length=512):
    if not isinstance(value, str):
        return None

    value = value.strip()

    if not value or len(value) > max_length:
        return None

    return value


def _table_columns(con, table_name):
    rows = con.execute(
        f"PRAGMA table_info({table_name})"
    ).fetchall()

    return {row["name"] for row in rows}


def _add_column_if_missing(
    con,
    table_name,
    column_name,
    column_definition,
):
    columns = _table_columns(con, table_name)

    if column_name not in columns:
        con.execute(
            f"ALTER TABLE {table_name} "
            f"ADD COLUMN {column_name} {column_definition}"
        )


# ============================================================
# TIME
# ============================================================

def utc_now():
    return datetime.now(timezone.utc).isoformat()


# ============================================================
# CONNECTION
# ============================================================

def get_connection():
    if not _valid_number(
        DATABASE_TIMEOUT_SECONDS,
        0,
    ):
        raise RuntimeError(
            "Invalid database timeout."
        )

    if (
        isinstance(DATABASE_BUSY_TIMEOUT_MS, bool)
        or not isinstance(DATABASE_BUSY_TIMEOUT_MS, int)
        or DATABASE_BUSY_TIMEOUT_MS < 0
    ):
        raise RuntimeError(
            "Invalid database busy timeout."
        )

    con = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=float(DATABASE_TIMEOUT_SECONDS),
        isolation_level=None,
    )

    con.row_factory = sqlite3.Row

    con.execute("PRAGMA foreign_keys = ON")

    con.execute(
        f"PRAGMA busy_timeout = {DATABASE_BUSY_TIMEOUT_MS}"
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


# ============================================================
# DATABASE INITIALIZATION
# ============================================================

def initialize_database():

    if not _valid_number(
        INITIAL_CAPITAL_USD,
        0,
    ):
        raise RuntimeError(
            "Invalid initial capital configuration."
        )

    initial_capital = float(
        INITIAL_CAPITAL_USD
    )

    if initial_capital <= 0:
        raise RuntimeError(
            "Initial capital must be greater than zero."
        )

    con = get_connection()

    try:
        con.execute("PRAGMA journal_mode = WAL")
    finally:
        con.close()

    with database_transaction() as con:

        # ----------------------------------------------------
        # PAPER ACCOUNT
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # POSITIONS
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # TRADES
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # MONITORED TRADERS
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # DETECTED TRANSACTIONS
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # TOKEN ANALYSIS
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # SYSTEM EVENTS
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # MIGRATIONS
        # ----------------------------------------------------

        _add_column_if_missing(
            con,
            "monitored_traders",
            "wallet_verified",
            "INTEGER NOT NULL DEFAULT 0",
        )

        _add_column_if_missing(
            con,
            "monitored_traders",
            "attribution_status",
            "TEXT NOT NULL DEFAULT 'UNVERIFIED'",
        )

        _add_column_if_missing(
            con,
            "monitored_traders",
            "evidence_source",
            "TEXT",
        )

        _add_column_if_missing(
            con,
            "detected_transactions",
            "trader_username",
            "TEXT",
        )

        _add_column_if_missing(
            con,
            "detected_transactions",
            "slot",
            "INTEGER",
        )

        _add_column_if_missing(
            con,
            "detected_transactions",
            "block_time",
            "INTEGER",
        )

        _add_column_if_missing(
            con,
            "detected_transactions",
            "details_json",
            "TEXT",
        )

        # ----------------------------------------------------
        # INDEXES
        # ----------------------------------------------------

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_positions_status
            ON positions(status)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_positions_token_status
            ON positions(token_address, status)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_trades_created_at
            ON trades(created_at)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_trades_token
            ON trades(token_address)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_trades_signature
            ON trades(transaction_signature)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_detected_processed
            ON detected_transactions(processed)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_detected_wallet
            ON detected_transactions(wallet_address)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_token_analysis_address
            ON token_analysis(token_address)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_system_events_created
            ON system_events(created_at)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_traders_enabled
            ON monitored_traders(enabled)
        """)

        # ----------------------------------------------------
        # INITIAL PAPER ACCOUNT
        # ----------------------------------------------------

        now = utc_now()

        # INSERT OR IGNORE prevents resetting an existing account.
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
            initial_capital,
            initial_capital,
            now,
            now,
        ))

    logger.info(
        "Database initialized successfully."
    )


# ============================================================
# ACCOUNT
# ============================================================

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

    if account is None:
        return 0.0

    return float(account["cash_balance"])


def get_realized_pnl():
    account = get_account()

    if account is None:
        return 0.0

    return float(account["realized_pnl"])


# ============================================================
# POSITIONS
# ============================================================

def get_open_positions():
    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM positions
            WHERE status = 'OPEN'
            ORDER BY opened_at ASC
        """).fetchall()

        return [
            dict(row)
            for row in rows
        ]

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
            SELECT COALESCE(
                SUM(invested_usd),
                0
            ) AS exposure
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
            SELECT COALESCE(
                SUM(unrealized_pnl),
                0
            ) AS pnl
            FROM positions
            WHERE status = 'OPEN'
        """).fetchone()

        return float(row["pnl"])

    finally:
        con.close()


# ============================================================
# TRADES
# ============================================================

def get_recent_trades(limit=20):

    if isinstance(limit, bool):
        limit = 20

    try:
        limit = int(limit)
    except (TypeError, ValueError, OverflowError):
        limit = 20

    limit = max(1, min(limit, 500))

    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM trades
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

        return [
            dict(row)
            for row in rows
        ]

    finally:
        con.close()
        
# ============================================================
# MONITORED TRADERS
# ============================================================

def get_monitored_traders(enabled_only=True):
    con = get_connection()

    try:
        if enabled_only:
            rows = con.execute("""
                SELECT
                    username,
                    wallet AS wallet_address,
                    enabled,
                    wallet_verified,
                    attribution_status,
                    evidence_source,
                    created_at,
                    updated_at
                FROM monitored_traders
                WHERE enabled = 1
                ORDER BY username ASC
            """).fetchall()
        else:
            rows = con.execute("""
                SELECT
                    username,
                    wallet AS wallet_address,
                    enabled,
                    wallet_verified,
                    attribution_status,
                    evidence_source,
                    created_at,
                    updated_at
                FROM monitored_traders
                ORDER BY username ASC
            """).fetchall()

        return [
            dict(row)
            for row in rows
        ]

    finally:
        con.close()


def update_trader_attribution(
    username,
    wallet_address,
    attribution_status="UNVERIFIED",
    evidence_source=None,
    wallet_verified=False,
):
    username = _required_text(username, 100)
    wallet_address = _required_text(wallet_address, 100)
    attribution_status = _required_text(
        attribution_status,
        50,
    )

    if not username or not wallet_address:
        return False

    if not attribution_status:
        return False

    if not isinstance(wallet_verified, bool):
        return False

    evidence_source = (
        _required_text(evidence_source, 1000)
        if evidence_source is not None
        else None
    )

    now = utc_now()

    with database_transaction() as con:

        existing = con.execute("""
            SELECT username
            FROM monitored_traders
            WHERE wallet = ?
              AND username != ?
        """, (
            wallet_address,
            username,
        )).fetchone()

        if existing:
            return False

        con.execute("""
            INSERT INTO monitored_traders (
                username,
                wallet,
                enabled,
                created_at,
                updated_at,
                wallet_verified,
                attribution_status,
                evidence_source
            )
            VALUES (?, ?, 1, ?, ?, ?, ?, ?)
            ON CONFLICT(username)
            DO UPDATE SET
                wallet = excluded.wallet,
                wallet_verified = excluded.wallet_verified,
                attribution_status = excluded.attribution_status,
                evidence_source = excluded.evidence_source,
                updated_at = excluded.updated_at
        """, (
            username,
            wallet_address,
            now,
            now,
            int(wallet_verified),
            attribution_status,
            evidence_source,
        ))

    return True


def set_trader_enabled(username, enabled):
    username = _required_text(username, 100)

    if not username or not isinstance(enabled, bool):
        return False

    with database_transaction() as con:
        cursor = con.execute("""
            UPDATE monitored_traders
            SET enabled = ?,
                updated_at = ?
            WHERE username = ?
        """, (
            int(enabled),
            utc_now(),
            username,
        ))

        return cursor.rowcount > 0


# ============================================================
# DETECTED TRANSACTIONS
# ============================================================

def transaction_already_seen(
    signature,
    wallet_address,
):
    signature = _required_text(signature, 200)
    wallet_address = _required_text(wallet_address, 100)

    if not signature or not wallet_address:
        return True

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
    trader_username=None,
    slot=None,
    block_time=None,
    details=None,
):
    signature = _required_text(signature, 200)
    wallet_address = _required_text(wallet_address, 100)

    if not signature or not wallet_address:
        return False

    token_address = (
        _required_text(token_address, 100)
        if token_address is not None
        else None
    )

    transaction_type = (
        _required_text(transaction_type, 30)
        if transaction_type is not None
        else None
    )

    trader_username = (
        _required_text(trader_username, 100)
        if trader_username is not None
        else None
    )

    if slot is not None:
        if (
            isinstance(slot, bool)
            or not isinstance(slot, int)
            or slot < 0
        ):
            return False

    if block_time is not None:
        if (
            isinstance(block_time, bool)
            or not isinstance(block_time, int)
            or block_time < 0
        ):
            return False

    details_json = None

    if details is not None:
        try:
            details_json = json.dumps(
                details,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            return False

        if len(details_json) > 50000:
            return False

    now = utc_now()

    with database_transaction() as con:

        cursor = con.execute("""
            INSERT OR IGNORE INTO detected_transactions (
                signature,
                wallet_address,
                token_address,
                transaction_type,
                processed,
                detected_at,
                processed_at,
                trader_username,
                slot,
                block_time,
                details_json
            )
            VALUES (?, ?, ?, ?, 0, ?, NULL, ?, ?, ?, ?)
        """, (
            signature,
            wallet_address,
            token_address,
            transaction_type,
            now,
            trader_username,
            slot,
            block_time,
            details_json,
        ))

        return cursor.rowcount > 0


def get_unprocessed_transactions(limit=100):

    if isinstance(limit, bool):
        limit = 100

    try:
        limit = int(limit)
    except (TypeError, ValueError, OverflowError):
        limit = 100

    limit = max(1, min(limit, 1000))

    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM detected_transactions
            WHERE processed = 0
            ORDER BY detected_at ASC
            LIMIT ?
        """, (limit,)).fetchall()

        results = []

        for row in rows:
            item = dict(row)

            raw_details = item.get("details_json")

            if raw_details:
                try:
                    item["details"] = json.loads(raw_details)
                except (TypeError, ValueError):
                    item["details"] = None
            else:
                item["details"] = None

            results.append(item)

        return results

    finally:
        con.close()


def mark_transaction_processed(
    signature,
    wallet_address,
):
    signature = _required_text(signature, 200)
    wallet_address = _required_text(wallet_address, 100)

    if not signature or not wallet_address:
        return False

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

        return cursor.rowcount > 0


# ============================================================
# TOKEN ANALYSIS
# ============================================================

def save_token_analysis(
    token_address,
    score,
    decision,
    risk_level=None,
    analysis=None,
):
    token_address = _required_text(token_address, 100)
    decision = _required_text(decision, 50)

    if not token_address or not decision:
        return False

    if score is not None and not _valid_number(score):
        return False

    risk_level = (
        _required_text(risk_level, 50)
        if risk_level is not None
        else None
    )

    analysis_json = None

    if analysis is not None:
        try:
            analysis_json = json.dumps(
                analysis,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            return False

        if len(analysis_json) > 100000:
            return False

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
            float(score) if score is not None else None,
            decision,
            risk_level,
            analysis_json,
            utc_now(),
        ))

    return True


def get_recent_token_analyses(limit=50):

    if isinstance(limit, bool):
        limit = 50

    try:
        limit = int(limit)
    except (TypeError, ValueError, OverflowError):
        limit = 50

    limit = max(1, min(limit, 500))

    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM token_analysis
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

        results = []

        for row in rows:
            item = dict(row)

            raw = item.get("analysis_json")

            if raw:
                try:
                    item["analysis"] = json.loads(raw)
                except (TypeError, ValueError):
                    item["analysis"] = None
            else:
                item["analysis"] = None

            results.append(item)

        return results

    finally:
        con.close()


# ============================================================
# SYSTEM EVENTS
# ============================================================

def log_system_event(
    level,
    event_type,
    message,
    details=None,
):
    level = _required_text(level, 20)
    event_type = _required_text(event_type, 100)
    message = _required_text(message, 2000)

    if not level or not event_type or not message:
        return False

    details_json = None

    if details is not None:
        try:
            details_json = json.dumps(
                details,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            return False

        if len(details_json) > 50000:
            return False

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
            level.upper(),
            event_type,
            message,
            details_json,
            utc_now(),
        ))

    return True


def get_recent_system_events(limit=50):

    if isinstance(limit, bool):
        limit = 50

    try:
        limit = int(limit)
    except (TypeError, ValueError, OverflowError):
        limit = 50

    limit = max(1, min(limit, 500))

    con = get_connection()

    try:
        rows = con.execute("""
            SELECT *
            FROM system_events
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

        results = []

        for row in rows:
            item = dict(row)

            raw = item.get("details_json")

            if raw:
                try:
                    item["details"] = json.loads(raw)
                except (TypeError, ValueError):
                    item["details"] = None
            else:
                item["details"] = None

            results.append(item)

        return results

    finally:
        con.close()


# ============================================================
# DATABASE STATUS
# ============================================================

def get_database_status():
    con = get_connection()

    try:
        integrity = con.execute(
            "PRAGMA quick_check"
        ).fetchone()

        account = con.execute("""
            SELECT *
            FROM paper_account
            WHERE id = 1
        """).fetchone()

        table_names = {
            row["name"]
            for row in con.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
            """).fetchall()
        }

        required_tables = {
            "paper_account",
            "positions",
            "trades",
            "monitored_traders",
            "detected_transactions",
            "token_analysis",
            "system_events",
        }

        missing_tables = sorted(
            required_tables - table_names
        )

        return {
            "connected": True,
            "integrity": (
                integrity["quick_check"]
                if integrity
                else "UNKNOWN"
            ),
            "healthy": (
                integrity is not None
                and integrity["quick_check"] == "ok"
                and not missing_tables
                and account is not None
            ),
            "missing_tables": missing_tables,
            "account_initialized": account is not None,
            "database_path": str(DATABASE_PATH),
        }

    except sqlite3.Error as exc:
        logger.exception(
            "Database status check failed: %s",
            exc,
        )

        return {
            "connected": False,
            "healthy": False,
            "error": str(exc),
        }

    finally:
        con.close()


# ============================================================
# DATABASE MAINTENANCE
# ============================================================

def cleanup_old_system_events(days=30):

    if (
        isinstance(days, bool)
        or not isinstance(days, int)
        or days < 1
        or days > 3650
    ):
        return 0

    with database_transaction() as con:
        cursor = con.execute("""
            DELETE FROM system_events
            WHERE created_at < datetime(
                'now',
                ?
            )
        """, (
            f"-{days} days",
        ))

        return cursor.rowcount


def verify_database():
    status = get_database_status()

    if not status.get("healthy"):
        logger.error(
            "Database health check failed: %s",
            status,
        )

        return False

    return True
                                 
