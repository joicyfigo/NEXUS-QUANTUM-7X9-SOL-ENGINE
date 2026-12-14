
import json
import logging
import math
import time

from config import (
    MIN_TOKEN_SCORE,
    MIN_LIQUIDITY_USD,
    MIN_VOLUME_5M_USD,
    MAX_TOP10_HOLDER_PERCENT,
    MAX_SINGLE_HOLDER_PERCENT,
    REJECT_MINT_AUTHORITY,
    REJECT_FREEZE_AUTHORITY,
    REJECT_SUSPICIOUS_WALLETS,
    REQUIRE_LIQUIDITY_LOCK,
    MAX_MARKET_DATA_AGE_SECONDS,
)

from database import save_token_analysis

from market_data import validate_token_address

from security_checker import evaluate_security


logger = logging.getLogger(__name__)


# ============================================================
# VALIDATION HELPERS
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


def clamp(value, minimum=0.0, maximum=100.0):
    return max(
        minimum,
        min(maximum, value),
    )


def normalize_boolean(value):
    if value is True:
        return True

    if value is False:
        return False

    return None


def validate_percentage(value):
    number = safe_number(value)

    if number is None:
        return None

    if not 0 <= number <= 100:
        return None

    return number


# ============================================================
# INPUT VALIDATION
# ============================================================

def validate_analysis_data(market_data, security_data):

    if not isinstance(market_data, dict):
        return False, "INVALID_MARKET_DATA"

    if not isinstance(security_data, dict):
        return False, "INVALID_SECURITY_DATA"

    required_market_fields = (
        "token_address",
        "price_usd",
        "liquidity_usd",
        "volume_5m_usd",
        "fetched_at",
    )

    required_security_fields = (
        "token_address",
        "mint_authority",
        "freeze_authority",
        "top10_holder_percent",
        "largest_holder_percent",
        "suspicious_wallets",
        "liquidity_locked",
        "data_complete",
    )

    for field in required_market_fields:
        if field not in market_data:
            return False, (
                f"MISSING_MARKET_FIELD_{field.upper()}"
            )

    for field in required_security_fields:
        if field not in security_data:
            return False, (
                f"MISSING_SECURITY_FIELD_{field.upper()}"
            )

    token_address = market_data.get("token_address")

    if not isinstance(token_address, str):
        return False, "INVALID_TOKEN_ADDRESS"

    token_address = token_address.strip()

    if not validate_token_address(token_address):
        return False, "INVALID_SOLANA_TOKEN_ADDRESS"

    if security_data.get("token_address") != token_address:
        return False, "TOKEN_ADDRESS_MISMATCH"

    # --------------------------------------------------------
    # NETWORK VALIDATION
    # --------------------------------------------------------

    network = market_data.get("network")

    if network is not None and network != "SOLANA":
        return False, "INVALID_MARKET_NETWORK"

    # --------------------------------------------------------
    # MARKET DATA VALIDATION
    # --------------------------------------------------------

    price = safe_number(
        market_data.get("price_usd")
    )

    liquidity = safe_number(
        market_data.get("liquidity_usd")
    )

    volume = safe_number(
        market_data.get("volume_5m_usd")
    )

    fetched_at = safe_number(
        market_data.get("fetched_at")
    )

    if price is None or price <= 0:
        return False, "INVALID_TOKEN_PRICE"

    if liquidity is None or liquidity < 0:
        return False, "INVALID_LIQUIDITY_DATA"

    if volume is None or volume < 0:
        return False, "INVALID_VOLUME_DATA"

    if fetched_at is None or fetched_at <= 0:
        return False, "INVALID_MARKET_DATA_TIMESTAMP"

    age = time.time() - fetched_at

    if age < -5:
        return False, "MARKET_DATA_TIMESTAMP_IN_FUTURE"

    if age > MAX_MARKET_DATA_AGE_SECONDS:
        return False, "MARKET_DATA_STALE"

    # --------------------------------------------------------
    # SECURITY DATA VALIDATION
    # --------------------------------------------------------

    if security_data.get("data_complete") is not True:
        return False, "SECURITY_DATA_INCOMPLETE"

    top10 = validate_percentage(
        security_data.get("top10_holder_percent")
    )

    largest = validate_percentage(
        security_data.get("largest_holder_percent")
    )

    if top10 is None:
        return False, "INVALID_TOP10_HOLDER_DATA"

    if largest is None:
        return False, "INVALID_LARGEST_HOLDER_DATA"

    return True, "VALID"


# ============================================================
# CRITICAL RISK CHECKS
# ============================================================

def check_critical_risks(market_data, security_data):

    risks = []

    mint_authority = normalize_boolean(
        security_data.get("mint_authority")
    )

    freeze_authority = normalize_boolean(
        security_data.get("freeze_authority")
    )

    suspicious_wallets = normalize_boolean(
        security_data.get("suspicious_wallets")
    )

    liquidity_locked = normalize_boolean(
        security_data.get("liquidity_locked")
    )

    # --------------------------------------------------------
    # AUTHORITIES
    # --------------------------------------------------------

    if (
        REJECT_MINT_AUTHORITY
        and mint_authority is not False
    ):
        risks.append(
            "MINT_AUTHORITY_ACTIVE_OR_UNKNOWN"
        )

    if (
        REJECT_FREEZE_AUTHORITY
        and freeze_authority is not False
    ):
        risks.append(
            "FREEZE_AUTHORITY_ACTIVE_OR_UNKNOWN"
        )

    # --------------------------------------------------------
    # SUSPICIOUS WALLETS
    # --------------------------------------------------------

    if (
        REJECT_SUSPICIOUS_WALLETS
        and suspicious_wallets is not False
    ):
        risks.append(
            "SUSPICIOUS_WALLETS_ACTIVE_OR_UNKNOWN"
        )

    # --------------------------------------------------------
    # LIQUIDITY LOCK
    # --------------------------------------------------------

    if (
        REQUIRE_LIQUIDITY_LOCK
        and liquidity_locked is not True
    ):
        risks.append(
            "LIQUIDITY_NOT_VERIFIED_AS_LOCKED"
        )

    # --------------------------------------------------------
    # MARKET LIQUIDITY AND VOLUME
    # --------------------------------------------------------

    liquidity = safe_number(
        market_data.get("liquidity_usd")
    )

    volume = safe_number(
        market_data.get("volume_5m_usd")
    )

    if (
        liquidity is None
        or liquidity < MIN_LIQUIDITY_USD
    ):
        risks.append(
            "INSUFFICIENT_LIQUIDITY"
        )

    if (
        volume is None
        or volume < MIN_VOLUME_5M_USD
    ):
        risks.append(
            "INSUFFICIENT_VOLUME"
        )

    # --------------------------------------------------------
    # HOLDER CONCENTRATION
    # --------------------------------------------------------

    top10 = validate_percentage(
        security_data.get("top10_holder_percent")
    )

    largest = validate_percentage(
        security_data.get("largest_holder_percent")
    )

    if top10 is None:
        risks.append(
            "INVALID_TOP10_HOLDER_DATA"
        )

    elif top10 > MAX_TOP10_HOLDER_PERCENT:
        risks.append(
            "TOP10_HOLDER_CONCENTRATION"
        )

    if largest is None:
        risks.append(
            "INVALID_LARGEST_HOLDER_DATA"
        )

    elif largest > MAX_SINGLE_HOLDER_PERCENT:
        risks.append(
            "LARGEST_HOLDER_CONCENTRATION"
        )

    return risks


# ============================================================
# LIQUIDITY SCORING
# ============================================================

def score_liquidity(market_data):

    liquidity = safe_number(
        market_data.get("liquidity_usd")
    )

    if (
        liquidity is None
        or liquidity < MIN_LIQUIDITY_USD
    ):
        return 0.0

    if liquidity >= 500000:
        return 100.0

    if liquidity >= 100000:
        return 85.0

    if liquidity >= 50000:
        return 70.0

    if liquidity >= 25000:
        return 55.0

    return 40.0


# ============================================================
# VOLUME SCORING
# ============================================================

def score_volume(market_data):

    volume = safe_number(
        market_data.get("volume_5m_usd")
    )

    if (
        volume is None
        or volume < MIN_VOLUME_5M_USD
    ):
        return 0.0

    if volume >= 100000:
        return 100.0

    if volume >= 50000:
        return 90.0

    if volume >= 20000:
        return 80.0

    if volume >= 10000:
        return 70.0

    return 55.0


# ============================================================
# HOLDER SCORING
# ============================================================

def score_holders(security_data):

    top10 = validate_percentage(
        security_data.get("top10_holder_percent")
    )

    largest = validate_percentage(
        security_data.get("largest_holder_percent")
    )

    if top10 is None or largest is None:
        return 0.0

    if (
        top10 > MAX_TOP10_HOLDER_PERCENT
        or largest > MAX_SINGLE_HOLDER_PERCENT
    ):
        return 0.0

    top10_score = clamp(
        100 - top10 * 2.0
    )

    largest_score = clamp(
        100 - largest * 4.0
    )

    return (
        top10_score * 0.65
        + largest_score * 0.35
    )


# ============================================================
# MARKET ACTIVITY SCORING
# ============================================================

def score_market_activity(market_data):

    buys = safe_number(
        market_data.get("buys_5m")
    )

    sells = safe_number(
        market_data.get("sells_5m")
    )

    if buys is None or sells is None:
        return 0.0

    if buys < 0 or sells < 0:
        return 0.0

    total = buys + sells

    if total <= 0:
        return 0.0

    return clamp(
        (buys / total) * 100
    )


# ============================================================
# DATA QUALITY SCORING
# ============================================================

def score_data_quality(market_data, security_data):

    required_market = (
        "price_usd",
        "liquidity_usd",
        "volume_5m_usd",
        "volume_1h_usd",
        "volume_24h_usd",
        "buys_5m",
        "sells_5m",
    )

    valid_count = 0

    for field in required_market:

        value = safe_number(
            market_data.get(field)
        )

        if value is not None and value >= 0:
            valid_count += 1

    market_score = (
        valid_count / len(required_market)
    ) * 100

    security_score = (
        100.0
        if security_data.get("data_complete") is True
        else 0.0
    )

    return (
        market_score * 0.5
        + security_score * 0.5
    )


# ============================================================
# TOTAL TOKEN SCORE
# ============================================================

def calculate_token_score(market_data, security_data):

    liquidity_score = score_liquidity(
        market_data
    )

    volume_score = score_volume(
        market_data
    )

    holder_score = score_holders(
        security_data
    )

    market_score = score_market_activity(
        market_data
    )

    quality_score = score_data_quality(
        market_data,
        security_data,
    )

    # La sicurezza non riceve punti finché i controlli
    # indipendenti non sono realmente implementati.
    security_score = 0.0

    total_score = (
        liquidity_score * 0.20
        + volume_score * 0.15
        + holder_score * 0.20
        + security_score * 0.25
        + market_score * 0.10
        + quality_score * 0.10
    )

    return {
        "total_score": round(
            clamp(total_score),
            2,
        ),

        "components": {
            "liquidity": round(
                liquidity_score,
                2,
            ),

            "volume": round(
                volume_score,
                2,
            ),

            "holders": round(
                holder_score,
                2,
            ),

            "security": security_score,

            "market_activity": round(
                market_score,
                2,
            ),

            "data_quality": round(
                quality_score,
                2,
            ),
        },
    }


# ============================================================
# DATABASE PERSISTENCE
# ============================================================

def _save_analysis(
    token_address,
    score,
    decision,
    risk_level,
    result,
):

    serialized = json.dumps(
        result,
        ensure_ascii=False,
        allow_nan=False,
    )

    save_token_analysis(
        token_address=token_address,
        score=score,
        decision=decision,
        risk_level=risk_level,
        analysis_json=serialized,
    )


# ============================================================
# TOKEN ANALYSIS
# ============================================================

def analyze_token(market_data, security_data):

    valid, validation_reason = validate_analysis_data(
        market_data,
        security_data,
    )

    token_address = (
        market_data.get("token_address")
        if isinstance(market_data, dict)
        else None
    )

    # --------------------------------------------------------
    # INVALID INPUT
    # --------------------------------------------------------

    if not valid:

        result = {
            "approved": False,
            "score": 0.0,
            "decision": "REJECT",
            "reason": validation_reason,
            "critical_risks": [
                validation_reason
            ],
            "token_address": token_address,
        }

        if (
            isinstance(token_address, str)
            and validate_token_address(token_address)
        ):
            try:
                _save_analysis(
                    token_address,
                    0.0,
                    "REJECT",
                    "HIGH",
                    result,
                )

            except Exception:
                logger.exception(
                    "Unable to save rejected token analysis"
                )

        return result

    # --------------------------------------------------------
    # CRITICAL RISKS
    # --------------------------------------------------------

    critical_risks = check_critical_risks(
        market_data,
        security_data,
    )

    # --------------------------------------------------------
    # TOKEN SCORE
    # --------------------------------------------------------

    score_result = calculate_token_score(
        market_data,
        security_data,
    )

    score = score_result["total_score"]

    # --------------------------------------------------------
    # SECURITY CHECK
    # --------------------------------------------------------

    try:
        security_decision = evaluate_security(
            security_data
        )

    except Exception:
        logger.exception(
            "Security checker failed"
        )

        security_decision = {
            "approved": False,
            "reason": "SECURITY_CHECKER_ERROR",
        }

    if not isinstance(security_decision, dict):
        security_decision = {
            "approved": False,
            "reason": "INVALID_SECURITY_CHECKER_RESPONSE",
        }

    if security_decision.get("approved") is not True:

        security_reason = security_decision.get(
            "reason",
            "SECURITY_APPROVAL_NOT_GRANTED",
        )

        if not isinstance(security_reason, str):
            security_reason = (
                "SECURITY_APPROVAL_NOT_GRANTED"
            )

        if security_reason not in critical_risks:
            critical_risks.append(
                security_reason
            )

    # --------------------------------------------------------
    # FINAL DECISION
    # --------------------------------------------------------

    approved = (
        not critical_risks
        and score >= MIN_TOKEN_SCORE
        and security_decision.get("approved") is True
    )

    decision = (
        "APPROVE"
        if approved
        else "REJECT"
    )

    if approved:
        reason = "ALL_CHECKS_PASSED"

    elif critical_risks:
        reason = "CRITICAL_RISKS"

    else:
        reason = "SCORE_BELOW_THRESHOLD"

    age = max(
        0,
        time.time() - market_data["fetched_at"],
    )

    result = {
        "approved": approved,
        "score": score,
        "decision": decision,
        "reason": reason,

        "critical_risks": critical_risks,

        "components": score_result["components"],

        "token_address": token_address,

        "security_reason": security_decision.get(
            "reason"
        ),

        "market_data_age_seconds": round(
            age,
            2,
        ),
    }

    risk_level = (
        "HIGH"
        if critical_risks
        else "NORMAL"
    )

    # --------------------------------------------------------
    # PERSISTENCE
    # --------------------------------------------------------

    try:
        _save_analysis(
            token_address,
            score,
            decision,
            risk_level,
            result,
        )

    except Exception:
        logger.exception(
            "Unable to save token analysis"
        )

        return {
            **result,
            "approved": False,
            "decision": "REJECT",
            "reason": "ANALYSIS_PERSISTENCE_FAILED",
            "critical_risks": (
                critical_risks
                + ["ANALYSIS_PERSISTENCE_FAILED"]
            ),
        }

    return result
    
