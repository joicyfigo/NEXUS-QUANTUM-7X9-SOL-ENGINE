
import logging
import math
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
    DEFAULT_FEE_BPS,
)

from database import (
    get_available_balance,
    get_open_position_count,
    get_open_exposure,
)

from paper_engine import get_open_position
from market_data import validate_token_address


logger = logging.getLogger(__name__)


# ============================================================
# RISK DECISION
# ============================================================

class RiskDecision:

    def __init__(self, approved, reason, details=None):
        self.approved = bool(approved)
        self.reason = str(reason)
        self.details = details if isinstance(details, dict) else {}

    def to_dict(self):
        return {
            "approved": self.approved,
            "reason": self.reason,
            "details": self.details,
        }


# ============================================================
# VALIDATION
# ============================================================

def safe_number(value, default=None):

    try:
        if value is None or isinstance(value, bool):
            return default

        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (TypeError, ValueError, OverflowError):
        return default


def parse_timestamp(value):

    if value is None or isinstance(value, bool):
        return None

    try:
        if isinstance(value, (int, float)):
            timestamp = float(value)

            if not math.isfinite(timestamp):
                return None

            return datetime.fromtimestamp(
                timestamp,
                tz=timezone.utc,
            )

        timestamp = str(value).strip()

        if not timestamp:
            return None

        if timestamp.endswith("Z"):
            timestamp = timestamp[:-1] + "+00:00"

        parsed = datetime.fromisoformat(timestamp)

        if parsed.tzinfo is None:
            parsed = parsed.replace(
                tzinfo=timezone.utc
            )

        return parsed.astimezone(timezone.utc)

    except (TypeError, ValueError, OverflowError):
        return None


def _valid_positive_config(value):
    number = safe_number(value)

    return number is not None and number > 0


def _valid_limits_config():

    if not _valid_positive_config(TRADE_AMOUNT_USD):
        return False

    if not _valid_positive_config(MAX_OPEN_POSITIONS):
        return False

    if not _valid_positive_config(MAX_PORTFOLIO_EXPOSURE_USD):
        return False

    if not _valid_positive_config(MAX_TOKEN_EXPOSURE_USD):
        return False

    if not _valid_positive_config(MIN_LIQUIDITY_USD):
        return False

    if not _valid_positive_config(MIN_VOLUME_5M_USD):
        return False

    if not _valid_positive_config(MAX_MARKET_DATA_AGE_SECONDS):
        return False

    fee_bps = safe_number(DEFAULT_FEE_BPS)

    if fee_bps is None or not 0 <= fee_bps < 10000:
        return False

    score = safe_number(MIN_TOKEN_SCORE)

    if score is None or not 0 <= score <= 100:
        return False

    if TRADE_AMOUNT_USD > MAX_TOKEN_EXPOSURE_USD:
        return False

    if TRADE_AMOUNT_USD > MAX_PORTFOLIO_EXPOSURE_USD:
        return False

    return True


# ============================================================
# TRADING MODE
# ============================================================

def check_trading_mode():

    if TRADING_MODE != "PAPER":
        return False, "TRADING_MODE_NOT_PAPER"

    if REAL_TRADING_ENABLED is not False:
        return False, "REAL_TRADING_MUST_REMAIN_DISABLED"

    return True, "PAPER_MODE_CONFIRMED"


# ============================================================
# MARKET DATA
# ============================================================

def check_market_data(market_data, token_address=None):

    if not isinstance(market_data, dict):
        return False, "INVALID_MARKET_DATA"

    if token_address is not None:
        if market_data.get("token_address") != token_address:
            return False, "TOKEN_ADDRESS_MISMATCH"

    price = safe_number(
        market_data.get("price_usd")
    )

    liquidity = safe_number(
        market_data.get("liquidity_usd")
    )

    volume = safe_number(
        market_data.get("volume_5m_usd")
    )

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

    age_seconds = (
        now - fetched_at
    ).total_seconds()

    if age_seconds < -5:
        return False, "MARKET_DATA_TIMESTAMP_IN_FUTURE"

    if age_seconds > MAX_MARKET_DATA_AGE_SECONDS:
        return False, "MARKET_DATA_TOO_OLD"

    return True, "MARKET_DATA_VALID"


# ============================================================
# TOKEN ANALYSIS
# ============================================================

def check_token_analysis(token_analysis, token_address=None):

    if not isinstance(token_analysis, dict):
        return False, "INVALID_TOKEN_ANALYSIS"

    if token_address is not None:
        if token_analysis.get("token_address") != token_address:
            return False, "ANALYSIS_TOKEN_ADDRESS_MISMATCH"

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

    critical_risks = token_analysis.get("critical_risks")

    if critical_risks:
        return False, "CRITICAL_TOKEN_RISK"

    if token_analysis.get("decision") not in (
        None,
        "APPROVE",
    ):
        return False, "TOKEN_DECISION_NOT_APPROVED"

    return True, "TOKEN_ANALYSIS_VALID"


# ============================================================
# PORTFOLIO LIMITS
# ============================================================

def check_portfolio_limits(token_address):

    if not validate_token_address(token_address):
        return RiskDecision(
            False,
            "INVALID_TOKEN_ADDRESS",
        )

    if not _valid_limits_config():
        return RiskDecision(
            False,
            "INVALID_RISK_CONFIGURATION",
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

        open_count = safe_number(
            get_open_position_count()
        )

        if open_count is None:
            return RiskDecision(
                False,
                "POSITION_COUNT_UNAVAILABLE",
            )

        if open_count < 0 or not open_count.is_integer():
            return RiskDecision(
                False,
                "INVALID_POSITION_COUNT",
            )

        open_count = int(open_count)

        maximum_positions = int(MAX_OPEN_POSITIONS)

        if open_count >= maximum_positions:
            return RiskDecision(
                False,
                "MAX_OPEN_POSITIONS_REACHED",
                {
                    "open_positions": open_count,
                    "maximum": maximum_positions,
                },
            )

        exposure = safe_number(
            get_open_exposure()
        )

        if exposure is None or exposure < 0:
            return RiskDecision(
                False,
                "PORTFOLIO_EXPOSURE_UNAVAILABLE",
            )

        requested_amount = safe_number(
            TRADE_AMOUNT_USD
        )

        if requested_amount is None or requested_amount <= 0:
            return RiskDecision(
                False,
                "INVALID_TRADE_AMOUNT",
            )

        if requested_amount > MAX_TOKEN_EXPOSURE_USD:
            return RiskDecision(
                False,
                "MAX_TOKEN_EXPOSURE_EXCEEDED",
            )

        projected_exposure = (
            exposure + requested_amount
        )

        if projected_exposure > MAX_PORTFOLIO_EXPOSURE_USD:
            return RiskDecision(
                False,
                "MAX_PORTFOLIO_EXPOSURE_REACHED",
                {
                    "current_exposure": exposure,
                    "requested_amount": requested_amount,
                    "projected_exposure": projected_exposure,
                    "maximum_exposure": MAX_PORTFOLIO_EXPOSURE_USD,
                },
            )

        balance = safe_number(
            get_available_balance()
        )

        if balance is None or balance < 0:
            return RiskDecision(
                False,
                "ACCOUNT_BALANCE_UNAVAILABLE",
            )

        entry_fee = (
            requested_amount
            * DEFAULT_FEE_BPS
            / 10000
        )

        required_balance = (
            requested_amount + entry_fee
        )

        if balance < required_balance:
            return RiskDecision(
                False,
                "INSUFFICIENT_PAPER_BALANCE",
                {
                    "available_balance": balance,
                    "required_balance": required_balance,
                    "trade_amount": requested_amount,
                    "estimated_entry_fee": entry_fee,
                },
            )

        return RiskDecision(
            True,
            "PORTFOLIO_LIMITS_PASSED",
            {
                "open_positions": open_count,
                "current_exposure": exposure,
                "projected_exposure": projected_exposure,
                "available_balance": balance,
                "trade_amount": requested_amount,
                "estimated_entry_fee": entry_fee,
            },
        )

    except Exception as exc:

        logger.exception(
            "Portfolio risk check failed"
        )

        return RiskDecision(
            False,
            "PORTFOLIO_RISK_CHECK_ERROR",
            {
                "error": str(exc),
            },
        )


# ============================================================
# COMPLETE RISK EVALUATION
# ============================================================

def evaluate_trade_risk(
    token_address,
    market_data,
    token_analysis,
):
    """
    Valuta un possibile acquisto PAPER.

    Non esegue operazioni e non invia transazioni Solana.
    """

    mode_ok, mode_reason = check_trading_mode()

    if not mode_ok:
        return RiskDecision(
            False,
            mode_reason,
        )

    if not validate_token_address(token_address):
        return RiskDecision(
            False,
            "INVALID_TOKEN_ADDRESS",
        )

    if not _valid_limits_config():
        return RiskDecision(
            False,
            "INVALID_RISK_CONFIGURATION",
        )

    market_ok, market_reason = check_market_data(
        market_data,
        token_address,
    )

    if not market_ok:
        return RiskDecision(
            False,
            market_reason,
        )

    analysis_ok, analysis_reason = check_token_analysis(
        token_analysis,
        token_address,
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


# ============================================================
# STATUS
# ============================================================

def get_risk_manager_status():

    mode_ok, mode_reason = check_trading_mode()

    config_ok = _valid_limits_config()

    ready = mode_ok and config_ok

    return {
        "module": "risk_manager",
        "status": "READY" if ready else "BLOCKED",
        "trading_mode": TRADING_MODE,
        "real_trading_enabled": REAL_TRADING_ENABLED,
        "trade_amount_usd": TRADE_AMOUNT_USD,
        "max_open_positions": MAX_OPEN_POSITIONS,
        "max_portfolio_exposure_usd": MAX_PORTFOLIO_EXPOSURE_USD,
        "max_token_exposure_usd": MAX_TOKEN_EXPOSURE_USD,
        "min_token_score": MIN_TOKEN_SCORE,
        "daily_loss_limit": None,
        "configuration_valid": config_ok,
        "mode_check": mode_reason,
        "automatic_execution": False,
    }
    
