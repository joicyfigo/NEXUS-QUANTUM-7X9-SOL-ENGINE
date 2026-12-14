
import logging
import math
import time
import threading
from collections import OrderedDict

import requests

from market_data import validate_token_address, safe_number

logger = logging.getLogger(__name__)

RUGCHECK_BASE_URL = "https://api.rugcheck.xyz/v1/tokens"

REQUEST_TIMEOUT = 15
MAX_RETRIES = 3
CACHE_TTL_SECONDS = 30
MAX_CACHE_SIZE = 500

_cache = OrderedDict()
_cache_lock = threading.Lock()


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

        return data.copy()


def _set_cached(token_address, data):
    with _cache_lock:
        _cache[token_address] = (
            time.time(),
            data.copy(),
        )

        _cache.move_to_end(token_address)

        while len(_cache) > MAX_CACHE_SIZE:
            _cache.popitem(last=False)


def fetch_rugcheck_report(token_address):
    if not validate_token_address(token_address):
        raise ValueError("Invalid token address.")

    cached = _get_cached(token_address)

    if cached is not None:
        return cached

    url = f"{RUGCHECK_BASE_URL}/{token_address}/report"

    headers = {
        "Accept": "application/json",
        "User-Agent": "NEXUS-QUANTUM-PAPER/1.0",
    }

    last_error = None

    for attempt in range(MAX_RETRIES):
        try:
            response = requests.get(
                url,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code == 429:
                time.sleep(min(2 ** attempt, 10))
                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise ValueError(
                    "Invalid RugCheck response."
                )

            _set_cached(token_address, data)

            return data

        except requests.RequestException as exc:
            last_error = exc

            logger.warning(
                "RugCheck request failed (%s/%s): %s",
                attempt + 1,
                MAX_RETRIES,
                exc,
            )

        if attempt < MAX_RETRIES - 1:
            time.sleep(min(2 ** attempt, 5))

    raise RuntimeError(
        f"RugCheck unavailable: {last_error}"
    )


def _extract_authority(value):
    """
    Returns:
        True  = authority active
        False = authority revoked
        None  = unknown or malformed
    """

    if value is None:
        return False

    if isinstance(value, str):
        normalized = value.strip()

        if normalized in ("", "11111111111111111111111111111111"):
            return False

        return True

    if isinstance(value, dict):
        return None

    return None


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

        if percentage < 0 or percentage > 100:
            return None

        percentages.append(percentage)

    percentages.sort(reverse=True)

    top10_percentage = sum(percentages[:10])
    largest_percentage = percentages[0]

    return {
        "top10_holder_percent": top10_percentage,
        "largest_holder_percent": largest_percentage,
        "holder_count": len(holders),
    }


def _extract_risk_information(report):
    risks = report.get("risks")

    if not isinstance(risks, list):
        return None

    parsed_risks = []

    for risk in risks:
        if not isinstance(risk, dict):
            continue

        parsed_risks.append({
            "name": risk.get("name"),
            "description": risk.get("description"),
            "level": risk.get("level"),
            "score": safe_number(
                risk.get("score")
            ),
        })

    return parsed_risks


def analyze_rugcheck_report(report, token_address):
    if not isinstance(report, dict):
        raise ValueError("Invalid RugCheck report.")

    if report.get("mint") and report.get("mint") != token_address:
        raise ValueError("RugCheck token address mismatch.")

    mint_authority = _extract_authority(
        report.get("mintAuthority")
    )

    freeze_authority = _extract_authority(
        report.get("freezeAuthority")
    )

    holder_data = _extract_holder_data(report)

    risks = _extract_risk_information(report)

    score_normalised = safe_number(
        report.get("score_normalised")
    )

    if holder_data is None:
        top10_holder_percent = None
        largest_holder_percent = None
    else:
        top10_holder_percent = holder_data[
            "top10_holder_percent"
        ]

        largest_holder_percent = holder_data[
            "largest_holder_percent"
        ]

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
        "holder_count": (
            holder_data["holder_count"]
            if holder_data else None
        ),
        "risks": risks,
        "rugcheck_score_normalised": score_normalised,

        # RugCheck does not establish LP lock status
        # through this parser.
        "liquidity_locked": None,

        # Unknown values never count as safe.
        "suspicious_wallets": None,

        "data_complete": data_complete,
        "source": "RUGCHECK",
        "fetched_at": time.time(),
    }


def check_token_security(token_address):
    if not validate_token_address(token_address):
        return {
            "success": False,
            "approved": False,
            "reason": "INVALID_TOKEN_ADDRESS",
        }

    try:
        report = fetch_rugcheck_report(token_address)

        analysis = analyze_rugcheck_report(
            report,
            token_address,
        )

        return {
            "success": True,
            "approved": False,
            "reason": "SECURITY_ANALYSIS_NOT_COMPLETE",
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

    # Critical checks must be implemented and verified
    # before any token can pass this module.
    return {
        "approved": False,
        "reason": "LP_LOCK_AND_SUSPICIOUS_WALLET_CHECKS_NOT_IMPLEMENTED",
    }


def get_security_status():
    return {
        "provider": "RUGCHECK",
        "available": True,
        "cache_ttl_seconds": CACHE_TTL_SECONDS,
        "lp_lock_verification": False,
        "suspicious_wallet_verification": False,
        "automatic_approval": False,
        "fail_closed": True,
  }
  
