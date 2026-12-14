
import logging
import math
import uuid

from config import (
    TRADING_MODE,
    REAL_TRADING_ENABLED,
    TRADE_AMOUNT_USD,
    MAX_OPEN_POSITIONS,
    MAX_PORTFOLIO_EXPOSURE_USD,
    MAX_TOKEN_EXPOSURE_USD,
    SIMULATE_FEES,
    SIMULATE_SLIPPAGE,
    DEFAULT_FEE_BPS,
    DEFAULT_SLIPPAGE_BPS,
)

from database import (
    database_transaction,
    get_connection,
    get_account,
    get_open_positions,
    utc_now,
)

from market_data import validate_token_address

logger = logging.getLogger(__name__)


# ============================================================
# SAFETY
# ============================================================

def verify_paper_mode():
    if TRADING_MODE != "PAPER":
        raise RuntimeError("Only PAPER trading is permitted.")

    if REAL_TRADING_ENABLED is not False:
        raise RuntimeError("Real trading is permanently disabled.")

    return True


def _valid_price(price):
    if isinstance(price, bool):
        return False

    try:
        price = float(price)
    except (TypeError, ValueError, OverflowError):
        return False

    return math.isfinite(price) and price > 0


def _valid_amount(amount):
    if isinstance(amount, bool):
        return False

    try:
        amount = float(amount)
    except (TypeError, ValueError, OverflowError):
        return False

    return math.isfinite(amount) and amount > 0


def _config_number(value, name):
    if isinstance(value, bool):
        raise RuntimeError(f"Invalid {name} configuration.")

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise RuntimeError(f"Invalid {name} configuration.")

    if not math.isfinite(number):
        raise RuntimeError(f"Invalid {name} configuration.")

    return number


def _validate_execution_config():
    fee_bps = _config_number(
        DEFAULT_FEE_BPS,
        "fee",
    )

    slippage_bps = _config_number(
        DEFAULT_SLIPPAGE_BPS,
        "slippage",
    )

    if fee_bps < 0 or fee_bps >= 10000:
        raise RuntimeError("Invalid fee configuration.")

    if slippage_bps < 0 or slippage_bps >= 10000:
        raise RuntimeError("Invalid slippage configuration.")

    if not isinstance(SIMULATE_FEES, bool):
        raise RuntimeError("SIMULATE_FEES must be boolean.")

    if not isinstance(SIMULATE_SLIPPAGE, bool):
        raise RuntimeError("SIMULATE_SLIPPAGE must be boolean.")

    return fee_bps, slippage_bps


def _valid_limits():
    limits = {
        "trade_amount": TRADE_AMOUNT_USD,
        "max_positions": MAX_OPEN_POSITIONS,
        "max_portfolio_exposure": MAX_PORTFOLIO_EXPOSURE_USD,
        "max_token_exposure": MAX_TOKEN_EXPOSURE_USD,
    }

    trade_amount = _config_number(
        limits["trade_amount"],
        "trade amount",
    )

    portfolio_limit = _config_number(
        limits["max_portfolio_exposure"],
        "portfolio exposure",
    )

    token_limit = _config_number(
        limits["max_token_exposure"],
        "token exposure",
    )

    if (
        isinstance(limits["max_positions"], bool)
        or not isinstance(limits["max_positions"], int)
        or limits["max_positions"] <= 0
    ):
        raise RuntimeError("Invalid maximum positions configuration.")

    if trade_amount <= 0:
        raise RuntimeError("Invalid trade amount configuration.")

    if portfolio_limit <= 0 or token_limit <= 0:
        raise RuntimeError("Invalid exposure configuration.")

    if trade_amount > token_limit:
        raise RuntimeError(
            "Trade amount exceeds maximum token exposure."
        )

    return trade_amount, portfolio_limit, token_limit


# ============================================================
# SIMULATION
# ============================================================

def calculate_fee(amount_usd):
    if not _valid_amount(amount_usd):
        raise ValueError("Invalid fee calculation amount.")

    fee_bps, _ = _validate_execution_config()

    if not SIMULATE_FEES:
        return 0.0

    return float(amount_usd) * fee_bps / 10000.0


def calculate_buy_price(market_price):
    if not _valid_price(market_price):
        raise ValueError("Invalid market price.")

    _, slippage_bps = _validate_execution_config()

    if not SIMULATE_SLIPPAGE:
        return float(market_price)

    return float(market_price) * (
        1 + slippage_bps / 10000.0
    )


def calculate_sell_price(market_price):
    if not _valid_price(market_price):
        raise ValueError("Invalid market price.")

    _, slippage_bps = _validate_execution_config()

    if not SIMULATE_SLIPPAGE:
        return float(market_price)

    execution_price = float(market_price) * (
        1 - slippage_bps / 10000.0
    )

    if not _valid_price(execution_price):
        raise ValueError("Invalid simulated sell price.")

    return execution_price


# ============================================================
# POSITION HELPERS
# ============================================================

def get_open_position(token_address):
    if not isinstance(token_address, str):
        return None

    token_address = token_address.strip()

    if not token_address:
        return None

    con = get_connection()

    try:
        row = con.execute("""
            SELECT *
            FROM positions
            WHERE token_address = ?
              AND status = 'OPEN'
            LIMIT 1
        """, (token_address,)).fetchone()

        return dict(row) if row else None

    finally:
        con.close()


def transaction_already_used(con, signature):
    if not signature:
        return False

    row = con.execute("""
        SELECT 1
        FROM trades
        WHERE transaction_signature = ?
          AND side = 'BUY'
        LIMIT 1
    """, (signature,)).fetchone()

    return row is not None


# ============================================================
# OPEN PAPER POSITION
# ============================================================

def open_position(
    token_address,
    symbol,
    market_price,
    trader_username=None,
    transaction_signature=None,
    amount_usd=None,
):
    verify_paper_mode()

    if not isinstance(token_address, str):
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    token_address = token_address.strip()

    if not validate_token_address(token_address):
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    if not _valid_price(market_price):
        return {
            "success": False,
            "reason": "INVALID_MARKET_PRICE",
        }

    market_price = float(market_price)

    if symbol is not None:
        if not isinstance(symbol, str):
            return {
                "success": False,
                "reason": "INVALID_SYMBOL",
            }

        symbol = symbol.strip()[:32] or None

    if trader_username is not None:
        if not isinstance(trader_username, str):
            return {
                "success": False,
                "reason": "INVALID_TRADER_USERNAME",
            }

        trader_username = trader_username.strip().lstrip("@").lower()

        if not trader_username:
            trader_username = None

    if transaction_signature is not None:
        if not isinstance(transaction_signature, str):
            return {
                "success": False,
                "reason": "INVALID_TRANSACTION_SIGNATURE",
            }

        transaction_signature = transaction_signature.strip()

        if not transaction_signature:
            return {
                "success": False,
                "reason": "INVALID_TRANSACTION_SIGNATURE",
            }

    trade_amount, portfolio_limit, token_limit = _valid_limits()

    amount = (
        trade_amount
        if amount_usd is None
        else amount_usd
    )

    if not _valid_amount(amount):
        return {
            "success": False,
            "reason": "INVALID_TRADE_AMOUNT",
        }

    amount = float(amount)

    if not math.isclose(
        amount,
        trade_amount,
        rel_tol=0,
        abs_tol=0.000001,
    ):
        return {
            "success": False,
            "reason": "TRADE_AMOUNT_MUST_BE_FIXED",
        }

    if amount > token_limit:
        return {
            "success": False,
            "reason": "TOKEN_EXPOSURE_LIMIT",
        }

    execution_price = calculate_buy_price(market_price)

    quantity = amount / execution_price
    entry_fee = calculate_fee(amount)
    total_cost = amount + entry_fee

    now = utc_now()
    trade_id = str(uuid.uuid4())

    try:
        with database_transaction() as con:

            # Prevent replay of an already simulated transaction.
            if transaction_already_used(
                con,
                transaction_signature,
            ):
                return {
                    "success": False,
                    "reason": "TRANSACTION_ALREADY_PROCESSED",
                }

            account = con.execute("""
                SELECT *
                FROM paper_account
                WHERE id = 1
            """).fetchone()

            if account is None:
                return {
                    "success": False,
                    "reason": "PAPER_ACCOUNT_NOT_INITIALIZED",
                }

            cash_balance = float(account["cash_balance"])

            if not math.isfinite(cash_balance):
                return {
                    "success": False,
                    "reason": "INVALID_VIRTUAL_BALANCE",
                }

            if cash_balance + 0.00000001 < total_cost:
                return {
                    "success": False,
                    "reason": "INSUFFICIENT_VIRTUAL_BALANCE",
                }

            open_count = con.execute("""
                SELECT COUNT(*) AS total
                FROM positions
                WHERE status = 'OPEN'
            """).fetchone()["total"]

            if int(open_count) >= MAX_OPEN_POSITIONS:
                return {
                    "success": False,
                    "reason": "MAX_OPEN_POSITIONS_REACHED",
                }

            exposure_row = con.execute("""
                SELECT COALESCE(SUM(invested_usd), 0) AS total
                FROM positions
                WHERE status = 'OPEN'
            """).fetchone()

            exposure = float(exposure_row["total"])

            if not math.isfinite(exposure):
                return {
                    "success": False,
                    "reason": "INVALID_PORTFOLIO_EXPOSURE",
                }

            if (
                exposure + amount
                > portfolio_limit + 0.000001
            ):
                return {
                    "success": False,
                    "reason": "MAX_PORTFOLIO_EXPOSURE_REACHED",
                }

            existing = con.execute("""
                SELECT status
                FROM positions
                WHERE token_address = ?
                LIMIT 1
            """, (token_address,)).fetchone()

            if existing and existing["status"] == "OPEN":
                return {
                    "success": False,
                    "reason": "POSITION_ALREADY_OPEN",
                }

            con.execute("""
                UPDATE paper_account
                SET cash_balance = cash_balance - ?,
                    total_fees = total_fees + ?,
                    updated_at = ?
                WHERE id = 1
            """, (
                total_cost,
                entry_fee,
                now,
            ))

            if existing:
                con.execute("""
                    UPDATE positions
                    SET symbol = ?,
                        quantity = ?,
                        entry_price = ?,
                        invested_usd = ?,
                        entry_fee = ?,
                        current_price = ?,
                        unrealized_pnl = 0,
                        status = 'OPEN',
                        opened_at = ?,
                        closed_at = NULL
                    WHERE token_address = ?
                """, (
                    symbol,
                    quantity,
                    execution_price,
                    amount,
                    entry_fee,
                    market_price,
                    now,
                    token_address,
                ))

            else:
                con.execute("""
                    INSERT INTO positions (
                        token_address,
                        symbol,
                        quantity,
                        entry_price,
                        invested_usd,
                        entry_fee,
                        current_price,
                        unrealized_pnl,
                        status,
                        opened_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'OPEN', ?)
                """, (
                    token_address,
                    symbol,
                    quantity,
                    execution_price,
                    amount,
                    entry_fee,
                    market_price,
                    now,
                ))

            _, slippage_bps = _validate_execution_config()

            con.execute("""
                INSERT INTO trades (
                    trade_id,
                    token_address,
                    symbol,
                    side,
                    quantity,
                    price,
                    amount_usd,
                    fee_usd,
                    slippage_bps,
                    realized_pnl,
                    trader_username,
                    transaction_signature,
                    created_at
                )
                VALUES (?, ?, ?, 'BUY', ?, ?, ?, ?, ?, NULL, ?, ?, ?)
            """, (
                trade_id,
                token_address,
                symbol,
                quantity,
                execution_price,
                amount,
                entry_fee,
                slippage_bps if SIMULATE_SLIPPAGE else 0,
                trader_username,
                transaction_signature,
                now,
            ))

        logger.info(
            "PAPER BUY: %s | %.2f USD | price %.12f",
            symbol or token_address,
            amount,
            execution_price,
        )

        return {
            "success": True,
            "side": "BUY",
            "trade_id": trade_id,
            "token_address": token_address,
            "symbol": symbol,
            "quantity": quantity,
            "market_price": market_price,
            "execution_price": execution_price,
            "amount_usd": amount,
            "fee_usd": entry_fee,
            "total_cost_usd": total_cost,
            "trader_username": trader_username,
        }

    except Exception:
        logger.exception("Failed to open PAPER position.")
        raise


# ============================================================
# UPDATE POSITION PRICE
# ============================================================

def update_position_price(token_address, market_price):
    verify_paper_mode()

    if not isinstance(token_address, str):
        return False

    token_address = token_address.strip()

    if not token_address or not _valid_price(market_price):
        return False

    market_price = float(market_price)

    with database_transaction() as con:

        position = con.execute("""
            SELECT *
            FROM positions
            WHERE token_address = ?
              AND status = 'OPEN'
        """, (token_address,)).fetchone()

        if position is None:
            return False

        quantity = float(position["quantity"])
        invested = float(position["invested_usd"])
        entry_fee = float(position["entry_fee"])

        estimated_sell_price = calculate_sell_price(market_price)

        estimated_gross = quantity * estimated_sell_price
        estimated_exit_fee = calculate_fee(estimated_gross)

        estimated_pnl = (
            estimated_gross
            - estimated_exit_fee
            - invested
            - entry_fee
        )

        con.execute("""
            UPDATE positions
            SET current_price = ?,
                unrealized_pnl = ?
            WHERE token_address = ?
              AND status = 'OPEN'
        """, (
            market_price,
            estimated_pnl,
            token_address,
        ))

    return True


# ============================================================
# CLOSE PAPER POSITION
# ============================================================

def close_position(
    token_address,
    market_price,
    reason="SIGNAL",
):
    verify_paper_mode()

    if not isinstance(token_address, str):
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    token_address = token_address.strip()

    if not validate_token_address(token_address):
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    if not _valid_price(market_price):
        return {
            "success": False,
            "reason": "INVALID_MARKET_PRICE",
        }

    if not isinstance(reason, str) or not reason.strip():
        reason = "SIGNAL"

    market_price = float(market_price)
    reason = reason.strip()[:100]

    execution_price = calculate_sell_price(market_price)

    now = utc_now()
    trade_id = str(uuid.uuid4())

    try:
        with database_transaction() as con:

            position = con.execute("""
                SELECT *
                FROM positions
                WHERE token_address = ?
                  AND status = 'OPEN'
                LIMIT 1
            """, (token_address,)).fetchone()

            if position is None:
                return {
                    "success": False,
                    "reason": "POSITION_NOT_OPEN",
                }

            quantity = float(position["quantity"])
            invested = float(position["invested_usd"])
            entry_fee = float(position["entry_fee"])

            if (
                not math.isfinite(quantity)
                or quantity <= 0
                or not math.isfinite(invested)
                or invested <= 0
                or not math.isfinite(entry_fee)
                or entry_fee < 0
            ):
                return {
                    "success": False,
                    "reason": "INVALID_POSITION_DATA",
                }

            gross_proceeds = quantity * execution_price
            exit_fee = calculate_fee(gross_proceeds)
            net_proceeds = gross_proceeds - exit_fee

            realized_pnl = (
                net_proceeds
                - invested
                - entry_fee
            )

            if (
                not math.isfinite(gross_proceeds)
                or not math.isfinite(net_proceeds)
                or not math.isfinite(realized_pnl)
                or net_proceeds < 0
            ):
                return {
                    "success": False,
                    "reason": "INVALID_SELL_CALCULATION",
                }

            con.execute("""
                UPDATE paper_account
                SET cash_balance = cash_balance + ?,
                    realized_pnl = realized_pnl + ?,
                    total_fees = total_fees + ?,
                    updated_at = ?
                WHERE id = 1
            """, (
                net_proceeds,
                realized_pnl,
                exit_fee,
                now,
            ))

            con.execute("""
                UPDATE positions
                SET current_price = ?,
                    unrealized_pnl = 0,
                    status = 'CLOSED',
                    closed_at = ?
                WHERE token_address = ?
                  AND status = 'OPEN'
            """, (
  
