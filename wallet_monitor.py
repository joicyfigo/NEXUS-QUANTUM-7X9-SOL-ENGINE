
import json
import logging
import os
import time
from collections import defaultdict

import requests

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

RPC_URL = os.getenv(
    "SOLANA_RPC_URL",
    "https://api.mainnet.solana.com",
).strip()

REQUEST_TIMEOUT = 20
MAX_RETRIES = 3
SIGNATURE_LIMIT = 100

SESSION = requests.Session()


class SolanaRPCError(Exception):
    pass


# ============================================================
# SOLANA RPC
# ============================================================

def rpc_call(method, params):

    if not RPC_URL:
        raise SolanaRPCError("Solana RPC URL is missing.")

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }

    for attempt in range(MAX_RETRIES):

        try:
            response = SESSION.post(
                RPC_URL,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code == 429:
                time.sleep(2 ** attempt)
                continue

            if response.status_code >= 500:
                time.sleep(2 ** attempt)
                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise SolanaRPCError(
                    "Invalid RPC response."
                )

            if data.get("error"):
                raise SolanaRPCError(
                    str(data["error"])
                )

            return data.get("result")

        except SolanaRPCError:
            raise

        except (
            requests.RequestException,
            ValueError,
        ) as exc:

            if attempt == MAX_RETRIES - 1:
                raise SolanaRPCError(
                    str(exc)
                ) from exc

            time.sleep(2 ** attempt)

    raise SolanaRPCError("RPC request failed.")


# ============================================================
# WALLET SIGNATURES
# ============================================================

def get_wallet_signatures(wallet):

    if not isinstance(wallet, str) or not wallet:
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

    if not isinstance(signature, str) or not signature:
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

def _token_amount(balance):

    try:
        amount = balance["uiTokenAmount"]["uiAmountString"]
        value = float(amount)

        if value < 0:
            return None

        return value

    except (
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ):
        return None


def extract_wallet_token_changes(transaction, wallet):

    if not isinstance(transaction, dict):
        return []

    meta = transaction.get("meta")

    if not isinstance(meta, dict):
        return []

    if meta.get("err") is not None:
        return []

    pre = meta.get("preTokenBalances") or []
    post = meta.get("postTokenBalances") or []

    balances = defaultdict(float)

    # Balances before the transaction.
    for entry in pre:

        if not isinstance(entry, dict):
            continue

        if entry.get("owner") != wallet:
            continue

        mint = entry.get("mint")
        amount = _token_amount(entry)

        if mint and amount is not None:
            balances[mint] -= amount

    # Balances after the transaction.
    for entry in post:

        if not isinstance(entry, dict):
            continue

        if entry.get("owner") != wallet:
            continue

        mint = entry.get("mint")
        amount = _token_amount(entry)

        if mint and amount is not None:
            balances[mint] += amount

    changes = []

    for mint, delta in balances.items():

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

    if not changes:

        saved = save_detected_transaction(
            signature=signature,
            wallet_address=wallet,
            transaction_type="NO_TOKEN_CHANGE",
            trader_username=username,
            slot=slot,
            block_time=block_time,
            details_json=json.dumps({
                "classification": "NO_TOKEN_CHANGE",
                "changes": [],
            }),
        )

        if saved:
            mark_transaction_processed(
                signature,
                wallet,
            )

        return saved

    details = {
        "classification": "UNCONFIRMED_SWAP",
        "changes": changes,
    }

    # One database record per wallet/signature.
    # All token changes are stored together.
    return save_detected_transaction(
        signature=signature,
        wallet_address=wallet,
        token_address=None,
        transaction_type="UNCONFIRMED_SWAP",
        trader_username=username,
        slot=slot,
        block_time=block_time,
        details_json=json.dumps(details),
    )


# ============================================================
# SINGLE TRADER SCAN
# ============================================================

def scan_trader_wallet(trader):

    username = trader.get("username")

    wallet = (
        trader.get("wallet")
        or trader.get("wallet_address")
    )

    if not wallet:
        return []

    detected = []

    signatures = get_wallet_signatures(wallet)

    # Oldest first, within the returned batch.
    for item in reversed(signatures):

        signature = item["signature"]

        # Avoid downloading already registered transactions.
        if transaction_already_seen(signature, wallet):
            continue

        try:
            transaction = get_transaction(signature)

            if transaction is None:
                # The RPC may not have indexed it yet.
                # Retry it during the next scan.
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

        if not trader.get("enabled", True):
            continue

        if not trader.get("wallet"):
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
    }
    
