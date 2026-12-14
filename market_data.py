
import logging
import math
import time
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

import base58
import requests


logger = logging.getLogger(__name__)


# ============================================================
# CONFIGURATION
# ============================================================

DEXSCREENER_BASE_URL = "https://api.dexscreener.com"

REQUEST_TIMEOUT = 15
MAX_RETRIES = 3

RETRYABLE_STATUS_CODES = {
    429,
    500,
    502,
    503,
    504,
}

MAX_RETRY_WAIT_SECONDS = 10

HTTP_SESSION = requests.Session()

HTTP_SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "NEXUS-QUANTUM-PAPER/2.0",
})


# ============================================================
# ADDRESS VALIDATION
# ============================================================

def validate_token_address(token_address):
    """
    Verifica che l'indirizzo sia una Solana public key
    Base58 decodificabile in esattamente 32 byte.
    """

    if not isinstance(token_address, str):
        return False

    token_address = token_address.strip()

    if not token_address or len(token_address) > 44:
        return False

    try:
        decoded = base58.b58decode(token_address)

        return (
            len(decoded) == 32
            and base58.b58encode(decoded).decode("ascii")
            == token_address
        )

    except (ValueError, TypeError):
        return False


# ============================================================
# SAFE CONVERSION
# ============================================================

def safe_number(value, default=None):
    try:
        if value is None or isinstance(value, bool):
            return default

        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (
        TypeError,
        ValueError,
        OverflowError,
    ):
        return default


def safe_integer(value, default=None):
    number = safe_number(value)

    if number is None or number < 0:
        return default

    if not number.is_integer():
        return default

    return int(number)


def safe_string(value, default=None):
    if not isinstance(value, str):
        return default

    value = value.strip()

    if not value:
        return default

    return value


# ============================================================
# RETRY HELPERS
# ============================================================

def get_retry_delay(response, attempt):
    """
    Rispetta Retry-After quando disponibile.
    In alternativa usa exponential backoff.
    """

    retry_after = None

    if response is not None:
        retry_after = response.headers.get("Retry-After")

    if retry_after:
        numeric_delay = safe_number(retry_after)

        if numeric_delay is not None:
            return min(
                max(numeric_delay, 0),
                MAX_RETRY_WAIT_SECONDS,
            )

        try:
            retry_date = parsedate_to_datetime(
                retry_after
            )

            if retry_date.tzinfo is None:
                retry_date = retry_date.replace(
                    tzinfo=timezone.utc
                )

            delay = (
                retry_date - datetime.now(timezone.utc)
            ).total_seconds()

            return min(
                max(delay, 0),
                MAX_RETRY_WAIT_SECONDS,
            )

        except (TypeError, ValueError, OverflowError):
            pass

    return min(
        2 ** attempt,
        MAX_RETRY_WAIT_SECONDS,
    )


# ============================================================
# DEXSCREENER API
# ============================================================

def fetch_token_pairs(token_address):
    """
    Recupera le pool Solana associate al token.

    Non restituisce mai dati non JSON o risposte
    con struttura inattesa.
    """

    if not validate_token_address(token_address):
        raise ValueError(
            "Invalid Solana token address."
        )

    token_address = token_address.strip()

    url = (
        f"{DEXSCREENER_BASE_URL}/token-pairs/v1/"
        f"solana/{token_address}"
    )

    last_error = None

    for attempt in range(MAX_RETRIES):

        response = None

        try:
            response = HTTP_SESSION.get(
                url,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code in RETRYABLE_STATUS_CODES:
                last_error = RuntimeError(
                    f"DexScreener HTTP {response.status_code}"
                )

                if attempt < MAX_RETRIES - 1:
                    wait_time = get_retry_delay(
                        response,
                        attempt,
                    )

                    logger.warning(
                        "DexScreener HTTP %s. Retry %s/%s in %.1f seconds.",
                        response.status_code,
                        attempt + 1,
                        MAX_RETRIES,
                        wait_time,
                    )

                    time.sleep(wait_time)
                    continue

                break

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
            logger.exception(
                "Permanent DexScreener HTTP error"
            )
            raise

        except requests.RequestException as exc:
            last_error = exc

            logger.warning(
                "DexScreener request failed (%s/%s): %s",
                attempt + 1,
                MAX_RETRIES,
                exc,
            )

            if attempt < MAX_RETRIES - 1:
                time.sleep(
                    min(2 ** attempt, MAX_RETRY_WAIT_SECONDS)
                )

        except (ValueError, RuntimeError):
            raise

        finally:
            if response is not None:
                response.close()

    raise RuntimeError(
        f"Unable to retrieve market data: {last_error}"
    )


# ============================================================
# PAIR VALIDATION
# ============================================================

def is_valid_solana_pair(pair, token_address):
    if not isinstance(pair, dict):
        return False

    # Non accettiamo chain mancanti o diverse da Solana.
    if pair.get("chainId") != "solana":
        return False

    base_token = pair.get("baseToken")

    if not isinstance(base_token, dict):
        return False

    if base_token.get("address") != token_address:
        return False

    return True


# ============================================================
# BEST PAIR SELECTION
# ============================================================

def select_best_pair(pairs, token_address):
    """
    Seleziona la pool più liquida tra quelle valide.

    Requisiti:
    - rete Solana esplicita;
    - token corretto come base token;
    - prezzo positivo;
    - liquidità positiva;
    - volume 5m disponibile.
    """

    if not isinstance(pairs, list):
        return None

    if not validate_token_address(token_address):
        return None

    token_address = token_address.strip()

    matching_pairs = []

    for pair in pairs:

        if not is_valid_solana_pair(
            pair,
            token_address,
        ):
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


# ============================================================
# PAIR NORMALIZATION
# ============================================================

def normalize_pair(pair, token_address):
    """
    Converte i dati DexScreener in uno schema uniforme.
    """

    if not is_valid_solana_pair(
        pair,
        token_address,
    ):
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

    price_usd = safe_number(
        pair.get("priceUsd")
    )

    liquidity_usd = safe_number(
        liquidity.get("usd")
    )

    volume_5m = safe_number(
        volume.get("m5")
    )

    volume_1h = safe_number(
        volume.get("h1")
    )

    volume_24h = safe_number(
        volume.get("h24")
    )

    if price_usd is None or price_usd <= 0:
        return None

    if liquidity_usd is None or liquidity_usd <= 0:
        return None

    if volume_5m is None or volume_5m < 0:
        return None

    for value in (
        volume_1h,
        volume_24h,
    ):
        if value is not None and value < 0:
            return None

    # --------------------------------------------------------
    # TRANSACTIONS
    # --------------------------------------------------------

    m5_transactions = transactions.get("m5") or {}

    if not isinstance(m5_transactions, dict):
        m5_transactions = {}

    buys_5m = safe_integer(
        m5_transactions.get("buys")
    )

    sells_5m = safe_integer(
        m5_transactions.get("sells")
    )

    # --------------------------------------------------------
    # POOL AGE
    # --------------------------------------------------------

    pair_created_at = safe_number(
        pair.get("pairCreatedAt")
    )

    pool_age_seconds = None

    if pair_created_at is not None and pair_created_at > 0:

        created_seconds = pair_created_at / 1000

        current_time = time.time()

        if created_seconds <= current_time + 60:
            pool_age_seconds = max(
                0,
                int(current_time - created_seconds),
            )

    # --------------------------------------------------------
    # MARKET CAP
    # --------------------------------------------------------

    market_cap = safe_number(
        pair.get("marketCap")
    )

    fdv = safe_number(
        pair.get("fdv")
    )

    if market_cap is not None and market_cap < 0:
        market_cap = None

    if fdv is not None and fdv < 0:
        fdv = None

    # --------------------------------------------------------
    # TOKEN INFORMATION
    # --------------------------------------------------------

    symbol = safe_string(
        base_token.get("symbol")
    )

    name = safe_string(
        base_token.get("name")
    )

    pair_address = safe_string(
        pair.get("pairAddress")
    )

    dex_id = safe_string(
        pair.get("dexId")
    )

    quote_symbol = safe_string(
        quote_token.get("symbol")
    )

    url = safe_string(
        pair.get("url")
    )

    # --------------------------------------------------------
    # NORMALIZED RESULT
    # --------------------------------------------------------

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
        "quote_symbol": quote_symbol,
        "url": url,

        "fetched_at": time.time(),

        # Non equivale a un'autorizzazione all'acquisto.
        # La completezza complessiva richiede anche
        # i controlli di sicurezza indipendenti.
        "data_complete": False,
    }


# ============================================================
# SINGLE TOKEN MARKET DATA
# ============================================================

def get_token_market_data(token_address):

    if not validate_token_address(token_address):
        return {
            "success": False,
            "reason": "INVALID_TOKEN_ADDRESS",
            "token_address": token_address,
        }

    token_address = token_address.strip()

    try:
        pairs = fetch_token_pairs(
            token_address
        )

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

    except Exception:
        logger.exception(
            "Market data retrieval failed for %s",
            token_address,
        )

        return {
            "success": False,
            "reason": "MARKET_DATA_ERROR",
            "token_address": token_address,
        }


# ============================================================
# MULTIPLE TOKENS MARKET DATA
# ============================================================

def get_multiple_tokens_market_data(token_addresses):

    results = {}

    if not isinstance(
        token_addresses,
        (list, tuple, set),
    ):
        return results

    for token_address in token_addresses:

        if not isinstance(token_address, str):
            continue

        token_address = token_address.strip()

        if not validate_token_address(token_address):
            results[token_address] = {
                "success": False,
                "reason": "INVALID_TOKEN_ADDRESS",
                "token_address": token_address,
            }

            continue

        if token_address in results:
            continue

        try:
            results[token_address] = (
                get_token_market_data(token_address)
            )

        except Exception:
            logger.exception(
                "Failed to process market data for token"
            )

            results[token_address] = {
                "success": False,
                "reason": "MARKET_DATA_ERROR",
                "token_address": token_address,
            }

    return results


# ============================================================
# MARKET DATA STATUS
# ============================================================

def get_market_data_status():

    return {
        "provider": "DEXSCREENER",
        "network": "SOLANA",

        "configured": True,

        "available": None,
        "connection_verified": False,

        "automatic_buy_authorization": False,
        "data_complete": False,

        "retry_attempts": MAX_RETRIES,
        "request_timeout_seconds": REQUEST_TIMEOUT,
        }
        
