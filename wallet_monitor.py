
import logging
import os
import time
from collections import defaultdict

import requests

from database import get_monitored_traders
from market_data import validate_token_address

logger = logging.getLogger(__name__)

RPC_URL = os.getenv(
    "SOLANA_RPC_URL",
    "https://api.mainnet.solana.com",
)

REQUEST_TIMEOUT = 20
MAX_RETRIES = 3
SIGNATURE_LIMIT = 20

SESSION = requests.Session()


class SolanaRPCError(Exception):
    pass


def rpc_call(method, params):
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

            response.raise_for_status()
            data = response.json()

            if data.get("error"):
                raise SolanaRPCError(str(data["error"]))

            return data.get("result")

        except (requests.RequestException, ValueError) as exc:
            if attempt == MAX_RETRIES - 1:
                raise SolanaRPCError(str(exc)) from exc

            time.sleep(2 ** attempt)

    raise SolanaRPCError("RPC request failed")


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
        and item.get("signature")
        and item.get("err") is None
    ]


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
                "maxSupportedTransactionVersion": 1,
            },
        ],
    )


def _token_amount(balance):
    try:
        amount = balance["uiTokenAmount"]["uiAmountString"]
        value = float(amount)

        if value < 0:
            return None

        return value

    except (KeyError, TypeError, ValueError):
        return None


def extract_wallet_token_changes(transaction, wallet):
    if not isinstance(transaction, dict):
        return []

    meta = transaction.get("meta")

    if not isinstance(meta, dict) or meta.get("err") is not None:
        return []

    pre = meta.get("preTokenBalances") or []
    post = meta.get("postTokenBalances") or []

    balances = defaultdict(float)

    for entry in pre:
        if not isinstance(entry, dict):
            continue

        if entry.get("owner") != wallet:
            continue

        mint = entry.get("mint")
        amount = _token_amount(entry)

        if mint and amount is not None:
            balances[mint] -= amount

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


def scan_trader_wallet(trader):
    username = trader.get("username")
    wallet = trader.get("wallet") or trader.get("wallet_address")

    if not wallet:
        return []

    detected = []

    signatures = get_wallet_signatures(wallet)

    for item in reversed(signatures):
        signature = item["signature"]

        try:
            transaction = get_transaction(signature)

            if transaction is None:
                continue

            changes = extract_wallet_token_changes(
                transaction,
                wallet,
            )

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
                "Errore analizzando transazione %s",
                signature,
            )

    return detected


def scan_all_traders():
    traders = get_monitored_traders()
    results = []

    for trader in traders:
        if not trader.get("enabled", True):
            continue

        try:
            results.extend(scan_trader_wallet(trader))

        except SolanaRPCError:
            logger.exception(
                "Errore monitoraggio trader %s",
                trader.get("username"),
            )

    return results


def get_monitor_status():
    return {
        "rpc_configured": bool(RPC_URL),
        "rpc_url": RPC_URL,
        "monitoring_method": "Solana JSON-RPC",
        "commitment": "finalized",
        "automatic_trading": False,
        "classification": "UNCONFIRMED_SWAP",
      }
      
