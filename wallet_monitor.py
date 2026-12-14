
import logging
import math
import time
from collections import defaultdict

import requests

from config import (
    SOLANA_RPC_URL,
    MARKET_DATA_TIMEOUT_SECONDS,
    MARKET_DATA_RETRY_COUNT,
)

from database import (
    get_monitored_traders,
    transaction_already_seen,
    save_detected_transaction,
    mark_transaction_processed,
)

from market_data import validate_token_address


logger = logging.getLogger(__name__)


# ============================================================
# CONFIGURATION
# ============================================================

RPC_URL = SOLANA_RPC_URL

REQUEST_TIMEOUT = MARKET_DATA_TIMEOUT_SECONDS
MAX_RETRIES = MARKET_DATA_RETRY_COUNT

SIGNATURE_LIMIT = 100
MAX_TRANSACTION_DETAILS_LENGTH = 50000

SESSION = requests.Session()


class SolanaRPCError(Exception):
    pass


# ============================================================
# VALIDATION
# ============================================================

def _valid_text(value, max_length=512):

    if not isinstance(value, str):
        return None

    value = value.strip()

    if not value or len(value) > max_length:
        return None

    return value


def _valid_number(value):

    if isinstance(value, bool):
        return False

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False

    return math.isfinite(number)


def _token_amount(balance):

    if not isinstance(balance, dict):
        return None

    try:
        token_amount = balance["uiTokenAmount"]

        if not isinstance(token_amount, dict):
            return None

        amount = token_amount.get("uiAmountString")

        if amount is None:
            amount = token_amount.get("uiAmount")

        if not _valid_number(amount):
            return None

        value = float(amount)

        if value < 0:
            return None

        return value

    except (KeyError, TypeError, ValueError, OverflowError):
        return None


# ============================================================
# SOLANA RPC
# ============================================================

def rpc_call(method, params):

    if not isinstance(RPC_URL, str) or not RPC_URL.startswith("https://"):
        raise SolanaRPCError(
            "Invalid Solana RPC URL."
        )

    if not isinstance(method, str) or not method:
        raise SolanaRPCError(
            "Invalid RPC method."
        )

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }

    for attempt in range(MAX_RETRIES + 1):

        try:

            response = SESSION.post(
                RPC_URL,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )

            try:

                if response.status_code == 429:
                    if attempt < MAX_RETRIES:
                        time.sleep(min(2 ** attempt, 15))
                        continue

                    raise SolanaRPCError(
                        "RPC rate limit exceeded."
                    )

                if response.status_code >= 500:

                    if attempt < MAX_RETRIES:
                        time.sleep(min(2 ** attempt, 15))
                        continue

                    raise SolanaRPCError(
                        "Solana RPC server error."
                    )

                response.raise_for_status()

                try:
                    data = response.json()
                except ValueError as exc:
                    raise SolanaRPCError(
                        "Invalid RPC JSON response."
                    ) from exc

                if not isinstance(data, dict):
                    raise SolanaRPCError(
                        "Invalid RPC response structure."
                    )

                if data.get("error"):
                    raise SolanaRPCError(
                        str(data["error"])
                    )

                if "result" not in data:
                    raise SolanaRPCError(
                        "RPC response has no result."
                    )

                return data["result"]

            finally:
                response.close()

        except SolanaRPCError:
            raise

        except requests.RequestException as exc:

            if attempt >= MAX_RETRIES:
                raise SolanaRPCError(
                    str(exc)
                ) from exc

            time.sleep(min(2 ** attempt, 15))

    raise SolanaRPCError(
        "RPC request failed."
    )


# ============================================================
# WALLET SIGNATURES
# ============================================================

def get_wallet_signatures(wallet):

    wallet = _valid_text(wallet, 100)

    if not wallet:
        return []

    result = rpc_call(
        "getSignaturesForAddress",
        [
            wallet,
            {
                "limit": SIGNATURE_LIMIT,
                "commitment": "finalized",
            },
        ],
    )

    if not isinstance(result, list):
        return []

    return [
        item
        for item in result
        if isinstance(item, dict)
        and isinstance(item.get("signature"), str)
        and item.get("signature")
        and item.get("err") is None
    ]


# ============================================================
# TRANSACTION DETAILS
# ============================================================

def get_transaction(signature):

    signature = _valid_text(signature, 200)

    if not signature:
        return None

    return rpc_call(
        "getTransaction",
        [
            signature,
            {
                "encoding": "jsonParsed",
                "commitment": "finalized",
                "maxSupportedTransactionVersion": 0,
            },
        ],
    )


# ============================================================
# TOKEN BALANCE PARSING
# ============================================================

def extract_wallet_token_changes(transaction, wallet):

    wallet = _valid_text(wallet, 100)

    if not wallet or not isinstance(transaction, dict):
        return []

    meta = transaction.get("meta")

    if not isinstance(meta, dict):
        return []

    if meta.get("err") is not None:
        return []

    pre = meta.get("preTokenBalances") or []
    post = meta.get("postTokenBalances") or []

    if not isinstance(pre, list) or not isinstance(post, list):
        return []

    balances = defaultdict(float)
    invalid_mints = set()

    for entry in pre:

        if not isinstance(entry, dict):
            continue

        if entry.get("owner") != wallet:
            continue

        mint = entry.get("mint")
        amount = _token_amount(entry)

        if not isinstance(mint, str):
            continue

        if amount is None:
            invalid_mints.add(mint)
            continue

        balances[mint] -= amount

    for entry in post:

        if not isinstance(entry, dict):
            continue

        if entry.get("owner") != wallet:
            continue

        mint = entry.get("mint")
        amount = _token_amount(entry)

        if not isinstance(mint, str):
            continue

        if amount is None:
            invalid_mints.add(mint)
            continue

        balances[mint] += amount

    changes = []

    for mint, delta in balances.items():

        if mint in invalid_mints:
            continue

        if abs(delta) < 1e-12:
            continue

        if not validate_token_address(mint):
            continue

        changes.append({
            "token_address": mint,
            "token_delta": delta,
            "direction": (
                "TOKEN_INCREASE"
                if delta > 0
                else "TOKEN_DECREASE"
            ),
            "classification": "UNCONFIRMED_SWAP",
        })

    return changes


# ============================================================
# TRANSACTION PERSISTENCE
# ============================================================

def persist_detected_transaction(
    trader,
    signature_info,
    changes,
):

    username = trader.get("username")

    wallet = (
        trader.get("wallet")
        or trader.get("wallet_address")
    )

    signature = signature_info.get("signature")

    if not signature or not wallet:
        return False

    if transaction_already_seen(signature, wallet):
        return False

    slot = signature_info.get("slot")
    block_time = signature_info.get("blockTime")

    details = {
        "classification": (
            "UNCONFIRMED_SWAP"
            if changes
            else "NO_TOKEN_CHANGE"
        ),
        "changes": changes,
    }

    transaction_type = (
        "UNCONFIRMED_SWAP"
        if changes
        else "NO_TOKEN_CHANGE"
    )

    saved = save_detected_transaction(
        signature=signature,
        wallet_address=wallet,
        token_address=None,
        transaction_type=transaction_type,
        trader_username=username,
        slot=slot,
        block_time=block_time,
        details=details,
    )

    if saved and not changes:

        mark_transaction_processed(
            signature,
            wallet,
        )

    return saved


# ============================================================
# SINGLE TRADER SCAN
# ============================================================

def scan_trader_wallet(trader):

    if not isinstance(trader, dict):
        return []

    username = trader.get("username")

    wallet = (
        trader.get("wallet")
        or trader.get("wallet_address")
    )

    if not wallet:
        return []

    detected = []

    signatures = get_wallet_signatures(wallet)

    # Oldest first within the current RPC batch.
    for item in reversed(signatures):

        signature = item["signature"]

        if transaction_already_seen(signature, wallet):
            continue

        try:

            transaction = get_transaction(signature)

            if transaction is None:
                # Not indexed yet: retry on the next scan.
                continue

            changes = extract_wallet_token_changes(
                transaction,
                wallet,
            )

            saved = persist_detected_transaction(
                trader,
                item,
                changes,
            )

            if not saved:
                continue

            for change in changes:

                detected.append({
                    "trader": username,
                    "wallet": wallet,
                    "signature": signature,
                    "slot": item.get("slot"),
                    "block_time": item.get("blockTime"),
                    **change,
                })

        except SolanaRPCError:

            logger.exception(
                "RPC error analyzing transaction %s",
                signature,
            )

        except Exception:

            logger.exception(
                "Unexpected error analyzing transaction %s",
                signature,
            )

    return detected


# ============================================================
# ALL TRADERS SCAN
# ============================================================

def scan_all_traders():

    traders = get_monitored_traders()

    results = []

    for trader in traders:

        if not isinstance(trader, dict):
            continue

        if not trader.get("enabled", True):
            continue

        wallet = (
            trader.get("wallet")
            or trader.get("wallet_address")
        )

        if not wallet:
            continue

        if not trader.get("wallet_verified", False):
            logger.warning(
                "Skipping unverified wallet for trader %s",
                trader.get("username"),
            )
            continue

        try:

            results.extend(
                scan_trader_wallet(trader)
            )

        except SolanaRPCError:

            logger.exception(
                "Monitoring error for trader %s",
                trader.get("username"),
            )

        except Exception:

            logger.exception(
                "Unexpected monitoring error for trader %s",
                trader.get("username"),
            )

    return results


# ============================================================
# MONITOR STATUS
# ============================================================

def get_monitor_status():

    return {
        "rpc_configured": bool(RPC_URL),
        "rpc_url": RPC_URL,
        "monitoring_method": "Solana JSON-RPC",
        "commitment": "finalized",
        "signature_limit": SIGNATURE_LIMIT,
        "automatic_trading": False,
        "transaction_persistence": True,
        "duplicate_protection": True,
        "classification": "UNCONFIRMED_SWAP",
        "swap_verification": False,
        "paper_execution": False,
        "verified_wallets_required": True,
    }
    
