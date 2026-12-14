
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
    try:
        price = float(price)
    except (TypeError, ValueError, OverflowError):
        return False

    return math.isfinite(price) and price > 0


def _valid_amount(amount):
    try:
        amount = float(amount)
    except (TypeError, ValueError, OverflowError):
        return False

    return math.isfinite(amount) and amount > 0


def _validate_execution_config():
    if not math.isfinite(DEFAULT_FEE_BPS) or DEFAULT_FEE_BPS < 0:
        raise RuntimeError("Invalid fee configuration.")

    if (
        not math.isfinite(DEFAULT_SLIPPAGE_BPS)
        or DEFAULT_SLIPPAGE_BPS < 0
        or DEFAULT_SLIPPAGE_BPS >= 10000
    ):
        raise RuntimeError("Invalid slippage configuration.")


# ============================================================
# SIMULATION
# ============================================================

def calculate_fee(amount_usd):
    if not _valid_amount(amount_usd):
        raise ValueError("Invalid fee calculation amount.")

    _validate_execution_config()

    if not SIMULATE_FEES:
        return 0.0

    return float(amount_usd) * DEFAULT_FEE_BPS / 10000.0


def calculate_buy_price(market_price):
    if not _valid_price(market_price):
        raise ValueError("Invalid market price.")

    _validate_execution_config()

    if not SIMULATE_SLIPPAGE:
        return float(market_price)

    return float(market_price) * (
        1 + DEFAULT_SLIPPAGE_BPS / 10000.0
    )


def calculate_sell_price(market_price):
    if not _valid_price(market_price):
        raise ValueError("Invalid market price.")

    _validate_execution_config()

    if not SIMULATE_SLIPPAGE:
        return float(market_price)

    execution_price = float(market_price) * (
        1 - DEFAULT_SLIPPAGE_BPS / 10000.0
    )

    if not _valid_price(execution_price):
        raise ValueError("Invalid simulated sell price.")

    return execution_price


# ============================================================
# POSITION HELPERS
# ============================================================

def get_open_position(token_address):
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

    if not isinstance(token_address, str) or not token_address.strip():
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    token_address = token_address.strip()

    if not _valid_price(market_price):
        return {
            "success": False,
            "reason": "INVALID_MARKET_PRICE",
        }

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

    amount = (
        TRADE_AMOUNT_USD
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
        TRADE_AMOUNT_USD,
        rel_tol=0,
        abs_tol=0.000001,
    ):
        return {
            "success": False,
            "reason": "TRADE_AMOUNT_MUST_BE_FIXED",
        }

    if amount > MAX_TOKEN_EXPOSURE_USD:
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

            if (
                exposure + amount
                > MAX_PORTFOLIO_EXPOSURE_USD + 0.000001
            ):
                return {
                    "success": False,
                    "reason": "MAX_PORTFOLIO_EXPOSURE_REACHED",
                }

            existing = con.execute("""
                SELECT status
                FROM positions
                WHERE token_address = ?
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
                    float(market_price),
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
                    float(market_price),
                    now,
                ))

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
                DEFAULT_SLIPPAGE_BPS if SIMULATE_SLIPPAGE else 0,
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
            "market_price": float(market_price),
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

    if not token_address or not _valid_price(market_price):
        return False

    now = utc_now()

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
            float(market_price),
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

    if not isinstance(token_address, str) or not token_address.strip():
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    if not _valid_price(market_price):
        return {
            "success": False,
            "reason": "INVALID_MARKET_PRICE",
        }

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
            """, (token_address,)).fetchone()

            if position is None:
                return {
                    "success": False,
                    "reason": "POSITION_NOT_OPEN",
                }

            quantity = float(position["quantity"])
            invested = float(position["invested_usd"])
            entry_fee = float(position["entry_fee"])

            gross_proceeds = quantity * execution_price
            exit_fee = calculate_fee(gross_proceeds)
            net_proceeds = gross_proceeds - exit_fee

            realized_pnl = (
                net_proceeds
                - invested
                - entry_fee
            )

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
                float(market_price),
                now,
                token_address,
            ))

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
                VALUES (?, ?, ?, 'SELL', ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
            """, (
                trade_id,
                token_address,
                position["symbol"],
                quantity,
                execution_price,
                gross_proceeds,
                exit_fee,
                DEFAULT_SLIPPAGE_BPS if SIMULATE_SLIPPAGE else 0,
                realized_pnl,
                now,
            ))

        logger.info(
            "PAPER SELL: %s | PnL %.4f USD | reason %s",
            position["symbol"] or token_address,
            realized_pnl,
            reason,
        )

        return {
            "success": True,
            "side": "SELL",
            "trade_id": trade_id,
            "token_address": token_address,
            "symbol": position["symbol"],
            "quantity": quantity,
            "market_price": float(market_price),
            "execution_price": execution_price,
            "gross_proceeds_usd": gross_proceeds,
            "exit_fee_usd": exit_fee,
            "net_proceeds_usd": net_proceeds,
            "entry_fee_usd": entry_fee,
            "realized_pnl_usd": realized_pnl,
            "reason": reason,
        }

    except Exception:
        logger.exception("Failed to close PAPER position.")
        raise


# ============================================================
# PORTFOLIO SUMMARY
# ============================================================

def get_portfolio_summary():
    verify_paper_mode()

    account = get_account()

    if account is None:
        raise RuntimeError("Paper account is not initialized.")

    positions = get_open_positions()

    cash = float(account["cash_balance"])
    initial_capital = float(account["initial_capital"])
    realized_pnl = float(account["realized_pnl"])

    market_value = 0.0
    unrealized_pnl = 0.0
    exposure = 0.0

    for position in positions:

        quantity = float(position["quantity"])
        current_price = float(position["current_price"])
        invested = float(position["invested_usd"])
        entry_fee = float(position["entry_fee"])

        estimated_sell_price = calculate_sell_price(
            current_price
        )

        gross_value = quantity * estimated_sell_price
        estimated_exit_fee = calculate_fee(gross_value)

        net_value = gross_value - estimated_exit_fee

        market_value += net_value
        exposure += invested

        unrealized_pnl += (
            net_value
            - invested
            - entry_fee
        )

    equity = cash + market_value
    total_pnl = equity - initial_capital

    open_count = len(positions)

    return {
        "mode": "PAPER",

        "initial_capital_usd": initial_capital,
        "cash_balance_usd": cash,
        "open_positions": open_count,
        "open_exposure_usd": exposure,
        "market_value_after_estimated_exit_costs_usd": market_value,
        "realized_pnl_usd": realized_pnl,
        "unrealized_pnl_usd": unrealized_pnl,
        "total_pnl_usd": total_pnl,
        "equity_usd": equity,

        # Compatibility aliases for telegram_bot.py
        "initial_capital": initial_capital,
        "cash_balance": cash,
        "open_exposure": exposure,
        "positions_value": market_value,
        "equity": equity,
        "total_pnl": total_pnl,
            }
                    
