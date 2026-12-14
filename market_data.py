
import logging
import math
import time

import base58
import requests

logger = logging.getLogger(__name__)

DEXSCREENER_BASE_URL = "https://api.dexscreener.com"
REQUEST_TIMEOUT = 15
MAX_RETRIES = 3

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def validate_token_address(token_address):
    """Verifica che l'indirizzo sia una Solana public key valida."""
    if not isinstance(token_address, str):
        return False

    token_address = token_address.strip()

    if not token_address or len(token_address) > 44:
        return False

    try:
        decoded = base58.b58decode(token_address)
        return len(decoded) == 32
    except (ValueError, TypeError):
        return False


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


def safe_integer(value, default=None):
    number = safe_number(value)

    if number is None or number < 0:
        return default

    if not number.is_integer():
        return default

    return int(number)


def fetch_token_pairs(token_address):
    if not validate_token_address(token_address):
        raise ValueError("Invalid Solana token address.")

    url = (
        f"{DEXSCREENER_BASE_URL}/token-pairs/v1/"
        f"solana/{token_address}"
    )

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

            if response.status_code in RETRYABLE_STATUS_CODES:
                last_error = RuntimeError(
                    f"DexScreener HTTP {response.status_code}"
                )

                if attempt < MAX_RETRIES - 1:
                    wait_time = min(2 ** attempt, 10)

                    logger.warning(
                        "DexScreener HTTP %s. Retry in %s seconds.",
                        response.status_code,
                        wait_time,
                    )

                    time.sleep(wait_time)
                    continue

                break

            # Gli errori HTTP permanenti non vengono ritentati.
            response.raise_for_status()

            try:
                data = response.json()
            except ValueError as exc:
                raise RuntimeError(
                    "DexScreener returned invalid JSON."
                ) from exc

            if not isinstance(data, list):
                raise ValueError(
                    "Unexpected DexScreener response format."
                )

            return data

        except requests.HTTPError:
            raise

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

        except RuntimeError:
            raise

        if attempt < MAX_RETRIES - 1:
            time.sleep(min(2 ** attempt, 5))

    raise RuntimeError(
        f"Unable to retrieve market data: {last_error}"
    )


def select_best_pair(pairs, token_address):
    """
    Seleziona la pool più liquida tra quelle con:
    - token Solana corretto;
    - prezzo valido;
    - liquidità valida;
    - volume 5m disponibile.
    """

    if not isinstance(pairs, list):
        return None

    matching_pairs = []

    for pair in pairs:
        if not isinstance(pair, dict):
            continue

        chain_id = pair.get("chainId")

        if chain_id is not None and chain_id != "solana":
            continue

        base_token = pair.get("baseToken")

        if not isinstance(base_token, dict):
            continue

        if base_token.get("address") != token_address:
            continue

        liquidity = pair.get("liquidity")
        volume = pair.get("volume")

        if not isinstance(liquidity, dict):
            continue

        if not isinstance(volume, dict):
            continue

        liquidity_usd = safe_number(
            liquidity.get("usd")
        )

        price_usd = safe_number(
            pair.get("priceUsd")
        )

        volume_5m = safe_number(
            volume.get("m5")
        )

        if liquidity_usd is None or liquidity_usd <= 0:
            continue

        if price_usd is None or price_usd <= 0:
            continue

        if volume_5m is None or volume_5m < 0:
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

    if not all(
        isinstance(item, dict)
        for item in (
            base_token,
            quote_token,
            liquidity,
            volume,
            transactions,
        )
    ):
        return None

    if base_token.get("address") != token_address:
        return None

    chain_id = pair.get("chainId")

    if chain_id is not None and chain_id != "solana":
        return None

    price_usd = safe_number(
        pair.get("priceUsd")
    )

    liquidity_usd = safe_number(
        liquidity.get("usd")
    )

    if price_usd is None or price_usd <= 0:
        return None

    if liquidity_usd is None or liquidity_usd <= 0:
        return None

    volume_5m = safe_number(volume.get("m5"))
    volume_1h = safe_number(volume.get("h1"))
    volume_24h = safe_number(volume.get("h24"))

    for value in (volume_5m, volume_1h, volume_24h):
        if value is not None and value < 0:
            return None

    # Volume 5m è essenziale per l'analisi.
    if volume_5m is None:
        return None

    m5_transactions = transactions.get("m5") or {}

    if not isinstance(m5_transactions, dict):
        m5_transactions = {}

    buys_5m = safe_integer(
        m5_transactions.get("buys")
    )

    sells_5m = safe_integer(
        m5_transactions.get("sells")
    )

    pair_created_at = safe_number(
        pair.get("pairCreatedAt")
    )

    pool_age_seconds = None

    if pair_created_at is not None and pair_created_at > 0:
        created_seconds = pair_created_at / 1000

        if created_seconds <= time.time() + 60:
            pool_age_seconds = max(
                0,
                int(time.time() - created_seconds),
            )

    market_cap = safe_number(pair.get("marketCap"))
    fdv = safe_number(pair.get("fdv"))

    if market_cap is not None and market_cap < 0:
        market_cap = None

    if fdv is not None and fdv < 0:
        fdv = None

    symbol = base_token.get("symbol")
    name = base_token.get("name")

    if not isinstance(symbol, str) or not symbol.strip():
        symbol = None

    if not isinstance(name, str) or not name.strip():
        name = None

    pair_address = pair.get("pairAddress")

    if not isinstance(pair_address, str):
        pair_address = None

    dex_id = pair.get("dexId")

    if not isinstance(dex_id, str):
        dex_id = None

    url = pair.get("url")

    if not isinstance(url, str):
        url = None

    return {
        "source": "DEXSCREENER",
        "network": "SOLANA",
        "token_address": token_address,

        "symbol": symbol,
        "name": name,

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

        "pair_address": pair_address,
        "dex_id": dex_id,
        "quote_symbol": quote_token.get("symbol"),
        "url": url,

        "fetched_at": time.time(),

        # I dati di mercato non autorizzano mai
        # autonomamente l'apertura di una posizione.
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

    if not isinstance(token_addresses, (list, tuple, set)):
        return results

    for token_address in token_addresses:
        try:
            if not isinstance(token_address, str):
                continue

            results[token_address] = get_token_market_data(
                token_address
            )

        except Exception:
            logger.exception(
                "Failed to process market data for token."
            )

    return results


def get_market_data_status():
    return {
        "provider": "DEXSCREENER",
        "network": "SOLANA",
        "configured": True,
        "available": None,
        "connection_verified": False,
        "automatic_buy_authorization": False,
        "data_complete": False,
    }
    
