
import copy
import logging
import threading
import time
from collections import OrderedDict

import requests

from market_data import validate_token_address, safe_number


logger = logging.getLogger(__name__)

RUGCHECK_BASE_URL = "https://api.rugcheck.xyz/v1/tokens"

REQUEST_TIMEOUT = 15
MAX_RETRIES = 3
CACHE_TTL_SECONDS = 30
MAX_CACHE_SIZE = 500

SYSTEM_PROGRAM_ADDRESS = "11111111111111111111111111111111"

_cache = OrderedDict()
_cache_lock = threading.Lock()


# ============================================================
# CACHE
# ============================================================

def _get_cached(token_address):
    now = time.time()

    with _cache_lock:
        entry = _cache.get(token_address)

        if entry is None:
            return None

        timestamp, data = entry

        if now - timestamp > CACHE_TTL_SECONDS:
            del _cache[token_address]
            return None

        _cache.move_to_end(token_address)

        return copy.deepcopy(data)


def _set_cached(token_address, data):
    with _cache_lock:
        _cache[token_address] = (
            time.time(),
            copy.deepcopy(data),
        )

        _cache.move_to_end(token_address)

        while len(_cache) > MAX_CACHE_SIZE:
            _cache.popitem(last=False)


# ============================================================
# RUGCHECK API
# ============================================================

def fetch_rugcheck_report(token_address):
    if not validate_token_address(token_address):
        raise ValueError("Invalid Solana token address")

    cached = _get_cached(token_address)

    if cached is not None:
        return cached

    url = f"{RUGCHECK_BASE_URL}/{token_address}/report"

    headers = {
        "Accept": "application/json",
        "User-Agent": "NEXUS-QUANTUM-PAPER/2.0",
    }

    last_error = None

    for attempt in range(MAX_RETRIES):

        try:
            response = requests.get(
                url,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            )

            try:
                if response.status_code == 429:
                    last_error = RuntimeError(
                        "RugCheck rate limit exceeded"
                    )

                elif response.status_code in (
                    500,
                    502,
                    503,
                    504,
                ):
                    last_error = RuntimeError(
                        f"RugCheck server error: "
                        f"{response.status_code}"
                    )

                else:
                    response.raise_for_status()

                    data = response.json()

                    if not isinstance(data, dict):
                        raise ValueError(
                            "Invalid RugCheck JSON response"
                        )

                    if data.get("mint") != token_address:
                        raise ValueError(
                            "RugCheck returned a mismatched token"
                        )

                    _set_cached(token_address, data)

                    return data

            finally:
                response.close()

        except (
            requests.RequestException,
            ValueError,
        ) as exc:

            last_error = exc

        logger.warning(
            "RugCheck request failed (%s/%s): %s",
            attempt + 1,
            MAX_RETRIES,
            last_error,
        )

        if attempt < MAX_RETRIES - 1:
            time.sleep(min(2 ** attempt, 5))

    raise RuntimeError(
        f"RugCheck unavailable: {last_error}"
    )


# ============================================================
# AUTHORITY VALIDATION
# ============================================================

def _extract_authority(value):
    """
    True  = authority address is active.
    False = recognized revoked representation.
    None  = missing, empty or unknown.

    Important:
    Missing or null values are not automatically
    interpreted as revoked.
    """

    if not isinstance(value, str):
        return None

    normalized = value.strip()

    if not normalized:
        return None

    if normalized == SYSTEM_PROGRAM_ADDRESS:
        return False

    if not validate_token_address(normalized):
        return None

    return True


# ============================================================
# HOLDER ANALYSIS
# ============================================================

def _extract_holder_data(report):
    holders = report.get("topHolders")

    if not isinstance(holders, list) or not holders:
        return None

    percentages = []

    for holder in holders:

        if not isinstance(holder, dict):
            return None

        percentage = safe_number(
            holder.get("pct")
        )

        if percentage is None:
            return None

        if not 0 <= percentage <= 100:
            return None

        percentages.append(percentage)

    percentages.sort(reverse=True)

    return {
        "top10_holder_percent": sum(percentages[:10]),
        "largest_holder_percent": percentages[0],
        "holder_count": len(percentages),
    }


# ============================================================
# RISK ANALYSIS
# ============================================================

def _extract_risk_information(report):
    risks = report.get("risks")

    if not isinstance(risks, list):
        return None

    parsed_risks = []

    for risk in risks:

        if not isinstance(risk, dict):
            return None

        name = risk.get("name")
        description = risk.get("description")
        level = risk.get("level")

        if not isinstance(name, str) or not name.strip():
            return None

        if not isinstance(level, str) or not level.strip():
            return None

        parsed_risks.append({
            "name": name.strip(),

            "description": (
                description
                if isinstance(description, str)
                else None
            ),

            "level": level.strip(),

            "score": safe_number(
                risk.get("score")
            ),
        })

    return parsed_risks


# ============================================================
# RUGCHECK SCORE
# ============================================================

def _extract_normalized_score(report):
    for key in (
        "score_normalised",
        "score_normalized",
    ):
        if key not in report:
            continue

        value = safe_number(
            report.get(key)
        )

        if value is not None and value >= 0:
            return value

    return None


# ============================================================
# REPORT ANALYSIS
# ============================================================

def analyze_rugcheck_report(report, token_address):
    if not isinstance(report, dict):
        raise ValueError("Invalid RugCheck report")

    if not validate_token_address(token_address):
        raise ValueError("Invalid token address")

    if report.get("mint") != token_address:
        raise ValueError(
            "RugCheck token address missing or mismatched"
        )

    mint_authority = _extract_authority(
        report.get("mintAuthority")
    )

    freeze_authority = _extract_authority(
        report.get("freezeAuthority")
    )

    holder_data = _extract_holder_data(report)

    risks = _extract_risk_information(report)

    score_normalised = _extract_normalized_score(
        report
    )

    top10_holder_percent = None
    largest_holder_percent = None
    holder_count = None

    if holder_data is not None:

        top10_holder_percent = (
            holder_data["top10_holder_percent"]
        )

        largest_holder_percent = (
            holder_data["largest_holder_percent"]
        )

        holder_count = (
            holder_data["holder_count"]
        )

    data_complete = all([
        mint_authority is not None,
        freeze_authority is not None,
        holder_data is not None,
        risks is not None,
        score_normalised is not None,
    ])

    return {
        "token_address": token_address,

        "mint_authority": mint_authority,
        "freeze_authority": freeze_authority,

        "top10_holder_percent": top10_holder_percent,
        "largest_holder_percent": largest_holder_percent,
        "holder_count": holder_count,

        "risks": risks,

        "rugcheck_score_normalised": score_normalised,

        # These checks are not performed by this module.
        "liquidity_locked": None,
        "suspicious_wallets": None,

        "data_complete": data_complete,

        "source": "RUGCHECK",

        "fetched_at": time.time(),
    }


# ============================================================
# SECURITY DECISION
# ============================================================

def evaluate_security(analysis):
    if not isinstance(analysis, dict):
        return {
            "approved": False,
            "reason": "INVALID_SECURITY_ANALYSIS",
        }

    if analysis.get("data_complete") is not True:
        return {
            "approved": False,
            "reason": "INCOMPLETE_SECURITY_DATA",
        }

    if analysis.get("mint_authority") is not False:
        return {
            "approved": False,
            "reason": "MINT_AUTHORITY_NOT_CONFIRMED_REVOKED",
        }

    if analysis.get("freeze_authority") is not False:
        return {
            "approved": False,
            "reason": "FREEZE_AUTHORITY_NOT_CONFIRMED_REVOKED",
        }

    if analysis.get("liquidity_locked") is not True:
        return {
            "approved": False,
            "reason": "LIQUIDITY_LOCK_NOT_VERIFIED",
        }

    if analysis.get("suspicious_wallets") is not False:
        return {
            "approved": False,
            "reason": "SUSPICIOUS_WALLETS_NOT_VERIFIED",
        }

    # Automatic approval remains disabled.
    # Independent security checks are still required.

    return {
        "approved": False,
        "reason": "AUTOMATIC_SECURITY_APPROVAL_NOT_ENABLED",
    }


# ============================================================
# PUBLIC SECURITY CHECK
# ============================================================

def check_token_security(token_address):
    if not validate_token_address(token_address):
        return {
            "success": False,
            "approved": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    try:
        report = fetch_rugcheck_report(
            token_address
        )

        analysis = analyze_rugcheck_report(
            report,
            token_address,
        )

        decision = evaluate_security(
            analysis
        )

        return {
            "success": True,
            "approved": decision["approved"],
            "reason": decision["reason"],
            "data": analysis,
        }

    except Exception as exc:

        logger.exception(
            "Security check failed for %s",
            token_address,
        )

        return {
            "success": False,
            "approved": False,
            "reason": "SECURITY_DATA_UNAVAILABLE",
            "error": str(exc),
        }


# ============================================================
# STATUS
# ============================================================

def get_security_status():
    return {
        "provider": "RUGCHECK",

        "public_endpoint_configured": True,
        "connection_verified": False,

        "cache_ttl_seconds": CACHE_TTL_SECONDS,

        "lp_lock_verification": False,
        "suspicious_wallet_verification": False,

        "automatic_approval": False,
        "fail_closed": True,

        "paper_only": True,
        "real_trading_enabled": False,
            }
    
