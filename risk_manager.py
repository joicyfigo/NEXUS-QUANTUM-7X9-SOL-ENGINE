
import logging
from datetime import datetime, timezone

from config import (
    TRADING_MODE,
    REAL_TRADING_ENABLED,
    TRADE_AMOUNT_USD,
    MAX_OPEN_POSITIONS,
    MAX_PORTFOLIO_EXPOSURE_USD,
    MAX_TOKEN_EXPOSURE_USD,
    MIN_TOKEN_SCORE,
    MIN_LIQUIDITY_USD,
    MIN_VOLUME_5M_USD,
    MAX_MARKET_DATA_AGE_SECONDS,
)

from database import (
    get_available_balance,
    get_open_position_count,
    get_open_exposure,
)

from paper_engine import get_open_position


logger = logging.getLogger(__name__)


class RiskDecision:
    def __init__(self, approved, reason, details=None):
        self.approved = bool(approved)
        self.reason = str(reason)
        self.details = details or {}

    def to_dict(self):
        return {
            "approved": self.approved,
            "reason": self.reason,
            "details": self.details,
        }


def safe_number(value, default=None):
    try:
        if value is None:
            return default

        number = float(value)

        if number != number:
            return default

        if number in (float("inf"), float("-inf")):
            return default

        return number

    except (TypeError, ValueError, OverflowError):
        return default


def parse_timestamp(value):
    if not value:
        return None

    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(
                float(value),
                tz=timezone.utc,
            )

        timestamp = str(value).strip()

        if timestamp.endswith("Z"):
            timestamp = timestamp[:-1] + "+00:00"

        parsed = datetime.fromisoformat(timestamp)

        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        return parsed.astimezone(timezone.utc)

    except (TypeError, ValueError, OverflowError):
        return None


def check_trading_mode():
    if TRADING_MODE != "PAPER":
        return False, "TRADING_MODE_NOT_PAPER"

    if REAL_TRADING_ENABLED is not False:
        return False, "REAL_TRADING_MUST_REMAIN_DISABLED"

    return True, "PAPER_MODE_CONFIRMED"


def check_market_data(market_data):
    if not isinstance(market_data, dict):
        return False, "INVALID_MARKET_DATA"

    price = safe_number(market_data.get("price_usd"))
    liquidity = safe_number(market_data.get("liquidity_usd"))
    volume = safe_number(market_data.get("volume_5m_usd"))

    if price is None or price <= 0:
        return False, "INVALID_TOKEN_PRICE"

    if liquidity is None or liquidity < MIN_LIQUIDITY_USD:
        return False, "INSUFFICIENT_LIQUIDITY"

    if volume is None or volume < MIN_VOLUME_5M_USD:
        return False, "INSUFFICIENT_VOLUME"

    fetched_at = parse_timestamp(
        market_data.get("fetched_at")
    )

    if fetched_at is None:
        return False, "MISSING_MARKET_DATA_TIMESTAMP"

    now = datetime.now(timezone.utc)

    age_seconds = (now - fetched_at).total_seconds()

    if age_seconds < 0:
        return False, "MARKET_DATA_TIMESTAMP_IN_FUTURE"

    if age_seconds > MAX_MARKET_DATA_AGE_SECONDS:
        return False, "MARKET_DATA_TOO_OLD"

    return True, "MARKET_DATA_VALID"


def check_token_analysis(token_analysis):
    if not isinstance(token_analysis, dict):
        return False, "INVALID_TOKEN_ANALYSIS"

    if token_analysis.get("approved") is not True:
        return False, "TOKEN_ANALYSIS_NOT_APPROVED"

    score = safe_number(
        token_analysis.get("score")
    )

    if score is None:
        score = safe_number(
            token_analysis.get("total_score")
        )

    if score is None:
        return False, "MISSING_TOKEN_SCORE"

    if score < MIN_TOKEN_SCORE:
        return False, "TOKEN_SCORE_TOO_LOW"

    if token_analysis.get("critical_risks"):
        return False, "CRITICAL_TOKEN_RISK"

    return True, "TOKEN_ANALYSIS_VALID"


def check_portfolio_limits(token_address):
    if not token_address:
        return RiskDecision(
            False,
            "MISSING_TOKEN_ADDRESS",
        )

    try:
        existing_position = get_open_position(
            token_address
        )

        if existing_position:
            return RiskDecision(
                False,
                "POSITION_ALREADY_OPEN",
            )

        open_count = get_open_position_count()

        if open_count is None:
            return RiskDecision(
                False,
                "POSITION_COUNT_UNAVAILABLE",
            )

        if open_count >= MAX_OPEN_POSITIONS:
            return RiskDecision(
                False,
                "MAX_OPEN_POSITIONS_REACHED",
                {"open_positions": open_count},
            )

        exposure = safe_number(
            get_open_exposure()
        )

        if exposure is None:
            return RiskDecision(
                False,
                "PORTFOLIO_EXPOSURE_UNAVAILABLE",
            )

        if exposure + TRADE_AMOUNT_USD > MAX_PORTFOLIO_EXPOSURE_USD:
            return RiskDecision(
                False,
                "MAX_PORTFOLIO_EXPOSURE_REACHED",
                {
                    "current_exposure": exposure,
                    "requested_amount": TRADE_AMOUNT_USD,
                    "maximum_exposure": MAX_PORTFOLIO_EXPOSURE_USD,
                },
            )

        if TRADE_AMOUNT_USD > MAX_TOKEN_EXPOSURE_USD:
            return RiskDecision(
                False,
                "MAX_TOKEN_EXPOSURE_EXCEEDED",
            )

        balance = safe_number(
            get_available_balance()
        )

        if balance is None:
            return RiskDecision(
                False,
                "ACCOUNT_BALANCE_UNAVAILABLE",
            )

        if balance < TRADE_AMOUNT_USD:
            return RiskDecision(
                False,
                "INSUFFICIENT_PAPER_BALANCE",
                {
                    "available_balance": balance,
                    "required_balance": TRADE_AMOUNT_USD,
                },
            )

        return RiskDecision(
            True,
            "PORTFOLIO_LIMITS_PASSED",
            {
                "open_positions": open_count,
                "current_exposure": exposure,
                "available_balance": balance,
                "trade_amount": TRADE_AMOUNT_USD,
            },
        )

    except Exception as exc:
        logger.exception(
            "Portfolio risk check failed"
        )

        return RiskDecision(
            False,
            "PORTFOLIO_RISK_CHECK_ERROR",
            {"error": str(exc)},
        )


def evaluate_trade_risk(
    token_address,
    market_data,
    token_analysis,
):
    """
    Valuta se un acquisto PAPER può essere autorizzato.

    Non esegue acquisti e non invia transazioni.
    Restituisce esclusivamente una decisione.
    """

    mode_ok, mode_reason = check_trading_mode()

    if not mode_ok:
        return RiskDecision(
            False,
            mode_reason,
        )

    market_ok, market_reason = check_market_data(
        market_data
    )

    if not market_ok:
        return RiskDecision(
            False,
            market_reason,
        )

    analysis_ok, analysis_reason = check_token_analysis(
        token_analysis
    )

    if not analysis_ok:
        return RiskDecision(
            False,
            analysis_reason,
        )

    portfolio_decision = check_portfolio_limits(
        token_address
    )

    if not portfolio_decision.approved:
        return portfolio_decision

    return RiskDecision(
        True,
        "ALL_RISK_CHECKS_PASSED",
        {
            "trading_mode": "PAPER",
            "token_address": token_address,
            "trade_amount_usd": TRADE_AMOUNT_USD,
            "market_data": market_reason,
            "token_analysis": analysis_reason,
            "portfolio": portfolio_decision.details,
        },
    )


def get_risk_manager_status():
    mode_ok, mode_reason = check_trading_mode()

    return {
        "module": "risk_manager",
        "status": "READY" if mode_ok else "BLOCKED",
        "trading_mode": TRADING_MODE,
        "real_trading_enabled": REAL_TRADING_ENABLED,
        "trade_amount_usd": TRADE_AMOUNT_USD,
        "max_open_positions": MAX_OPEN_POSITIONS,
        "max_portfolio_exposure_usd": MAX_PORTFOLIO_EXPOSURE_USD,
        "min_token_score": MIN_TOKEN_SCORE,
        "mode_check": mode_reason,
      }
  
