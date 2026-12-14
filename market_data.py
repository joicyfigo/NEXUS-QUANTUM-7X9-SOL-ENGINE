
import logging
import math
import re
import time

import requests

logger = logging.getLogger(__name__)

DEXSCREENER_BASE_URL = "https://api.dexscreener.com"
REQUEST_TIMEOUT = 15
MAX_RETRIES = 3

BASE58_PATTERN = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def validate_token_address(token_address):
    if not isinstance(token_address, str):
        return False

    token_address = token_address.strip()

    return bool(BASE58_PATTERN.fullmatch(token_address))


def safe_number(value, default=None):
    try:
        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (TypeError, ValueError):
        return default


def fetch_token_pairs(token_address):
    if not validate_token_address(token_address):
        raise ValueError("Invalid Solana token address.")

    url = (
        f"{DEXSCREENER_BASE_URL}/token-pairs/v1/"
        f"solana/{token_address}"
    )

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
                wait_time = min(2 ** attempt, 10)
                logger.warning(
                    "DexScreener rate limit. Retry in %s seconds.",
                    wait_time,
                )
                time.sleep(wait_time)
                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, list):
                raise ValueError(
                    "Unexpected DexScreener response format."
                )

            return data

        except requests.RequestException as exc:
            last_error = exc
            logger.warning(
                "DexScreener request failed (%s/%s): %s",
                attempt + 1,
                MAX_RETRIES,
                exc,
            )

        except ValueError:
            raise

        if attempt < MAX_RETRIES - 1:
            time.sleep(min(2 ** attempt, 5))

    raise RuntimeError(
        f"Unable to retrieve market data: {last_error}"
    )


def select_best_pair(pairs, token_address):
    if not isinstance(pairs, list):
        return None

    matching_pairs = []

    for pair in pairs:
        if not isinstance(pair, dict):
            continue

        base_token = pair.get("baseToken") or {}

        if not isinstance(base_token, dict):
            continue

        # We only accept the token as the base asset.
        # This avoids interpreting the quote asset's price
        # as the target token's USD price.
        if base_token.get("address") != token_address:
            continue

        liquidity = pair.get("liquidity") or {}

        if not isinstance(liquidity, dict):
            continue

        liquidity_usd = safe_number(
            liquidity.get("usd"),
            0.0,
        )

        if liquidity_usd is None or liquidity_usd <= 0:
            continue

        matching_pairs.append(
            (liquidity_usd, pair)
        )

    if not matching_pairs:
        return None

    matching_pairs.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    return matching_pairs[0][1]


def normalize_pair(pair, token_address):
    if not isinstance(pair, dict):
        return None

    base_token = pair.get("baseToken") or {}
    quote_token = pair.get("quoteToken") or {}
    liquidity = pair.get("liquidity") or {}
    volume = pair.get("volume") or {}
    transactions = pair.get("txns") or {}

    if base_token.get("address") != token_address:
        return None

    price_usd = safe_number(pair.get("priceUsd"))
    liquidity_usd = safe_number(
        liquidity.get("usd"),
        0.0,
    )

    volume_5m = safe_number(
        volume.get("m5"),
        0.0,
    )

    volume_1h = safe_number(
        volume.get("h1"),
        0.0,
    )

    volume_24h = safe_number(
        volume.get("h24"),
        0.0,
    )

    if price_usd is None or price_usd <= 0:
        return None

    if liquidity_usd is None or liquidity_usd < 0:
        return None

    if volume_5m is None or volume_5m < 0:
        return None

    if volume_1h is None or volume_1h < 0:
        return None

    if volume_24h is None or volume_24h < 0:
        return None

    m5_transactions = transactions.get("m5") or {}

    buys_5m = int(
        safe_number(m5_transactions.get("buys"), 0)
    )

    sells_5m = int(
        safe_number(m5_transactions.get("sells"), 0)
    )

    pair_created_at = pair.get("pairCreatedAt")

    pool_age_seconds = None

    if pair_created_at:
        created_ms = safe_number(pair_created_at)

        if created_ms is not None:
            pool_age_seconds = max(
                0,
                int(time.time() - created_ms / 1000),
            )

    market_cap = safe_number(pair.get("marketCap"))
    fdv = safe_number(pair.get("fdv"))

    return {
        "source": "DEXSCREENER",
        "network": "SOLANA",
        "token_address": token_address,
        "symbol": base_token.get("symbol"),
        "name": base_token.get("name"),
        "price_usd": price_usd,
        "liquidity_usd": liquidity_usd,
        "volume_5m_usd": volume_5m,
        "volume_1h_usd": volume_1h,
        "volume_24h_usd": volume_24h,
        "buys_5m": buys_5m,
        "sells_5m": sells_5m,
        "market_cap_usd": market_cap,
        "fdv_usd": fdv,
        "pool_age_seconds": pool_age_seconds,
        "pair_address": pair.get("pairAddress"),
        "dex_id": pair.get("dexId"),
        "quote_symbol": quote_token.get("symbol"),
        "url": pair.get("url"),
        "fetched_at": time.time(),

        # Market data alone is never sufficient
        # to authorize a simulated purchase.
        "data_complete": False,
    }


def get_token_market_data(token_address):
    if not validate_token_address(token_address):
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
            "token_address": token_address,
        }

    try:
        pairs = fetch_token_pairs(token_address)

        best_pair = select_best_pair(
            pairs,
            token_address,
        )

        if best_pair is None:
            return {
                "success": False,
                "reason": "NO_VALID_LIQUIDITY_PAIR",
                "token_address": token_address,
            }

        market_data = normalize_pair(
            best_pair,
            token_address,
        )

        if market_data is None:
            return {
                "success": False,
                "reason": "INVALID_MARKET_DATA",
                "token_address": token_address,
            }

        return {
            "success": True,
            "data": market_data,
        }

    except Exception as exc:
        logger.exception(
            "Market data retrieval failed for %s",
            token_address,
        )

        return {
            "success": False,
            "reason": "MARKET_DATA_ERROR",
            "error": str(exc),
            "token_address": token_address,
        }


def get_multiple_tokens_market_data(token_addresses):
    results = {}

    for token_address in token_addresses:
        results[token_address] = get_token_market_data(
            token_address
        )

    return results


def get_market_data_status():
    return {
        "provider": "DEXSCREENER",
        "network": "SOLANA",
        "available": True,
        "automatic_buy_authorization": False,
        "data_complete": False,
      }
  
