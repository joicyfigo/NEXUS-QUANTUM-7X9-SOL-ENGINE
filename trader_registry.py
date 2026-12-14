
import logging

import base58

from config import MONITORED_TRADERS
from database import (
    database_transaction,
    get_monitored_traders,
    utc_now,
)

logger = logging.getLogger(__name__)


def normalize_username(username):
    if not isinstance(username, str):
        return None

    username = username.strip().lstrip("@").lower()

    return username or None


def validate_wallet_address(wallet_address):
    """Verifica che il wallet sia una public key Solana Base58 valida."""
    if not isinstance(wallet_address, str):
        return False

    wallet_address = wallet_address.strip()

    if not wallet_address or len(wallet_address) > 44:
        return False

    try:
        decoded = base58.b58decode(wallet_address)
        return len(decoded) == 32
    except (ValueError, TypeError):
        return False


def get_configured_usernames():
    usernames = set()

    for username in MONITORED_TRADERS:
        normalized = normalize_username(username)

        if normalized:
            usernames.add(normalized)

    return usernames


def initialize_trader_registry():
    """
    Registra gli username configurati nel database.
    I wallet restano NULL finché non vengono verificati.
    """

    try:
        now = utc_now()
        usernames = get_configured_usernames()

        with database_transaction() as con:
            for username in sorted(usernames):
                con.execute(
                    """
                    INSERT OR IGNORE INTO monitored_traders
                    (username, wallet, created_at, updated_at)
                    VALUES (?, NULL, ?, ?)
                    """,
                    (username, now, now),
                )

        return {
            "success": True,
            "registered": len(usernames),
        }

    except Exception:
        logger.exception(
            "Unable to initialize trader registry"
        )

        return {
            "success": False,
            "registered": 0,
        }


def register_verified_wallet(username, wallet_address):
    """
    Associa un wallet a un trader solo dopo verifica esterna.

    Non verifica automaticamente l'identità del proprietario.
    Non avvia operazioni di trading.
    """

    username = normalize_username(username)

    if not username:
        return False

    if username not in get_configured_usernames():
        return False

    if not validate_wallet_address(wallet_address):
        return False

    wallet_address = wallet_address.strip()

    try:
        with database_transaction() as con:
            existing = con.execute(
                """
                SELECT username
                FROM monitored_traders
                WHERE wallet = ?
                """,
                (wallet_address,),
            ).fetchone()

            if existing and existing["username"] != username:
                logger.warning(
                    "Wallet already assigned to another trader"
                )
                return False

            cursor = con.execute(
                """
                UPDATE monitored_traders
                SET wallet = ?,
                    updated_at = ?
                WHERE username = ?
                """,
                (
                    wallet_address,
                    utc_now(),
                    username,
                ),
            )

            if cursor.rowcount != 1:
                logger.warning(
                    "Trader not found in registry: %s",
                    username,
                )
                return False

            return True

    except Exception:
        logger.exception(
            "Unable to register verified wallet"
        )
        return False


def get_trader_registry():
    """
    Restituisce i trader registrati e i wallet associati.

    Un wallet associato non significa che il monitoraggio
    delle transazioni sia già operativo.
    """

    try:
        traders = get_monitored_traders()

        result = []

        for trader in traders:
            username = trader["username"]
            wallet = trader["wallet"]

            result.append({
                "username": username,
                "wallet": wallet,
                "wallet_verified": bool(wallet),
                "monitoring_ready": False,
            })

        return result

    except Exception:
        logger.exception(
            "Unable to read trader registry"
        )
        return []


def get_registry_status():
    traders = get_trader_registry()

    verified = sum(
        1 for trader in traders
        if trader["wallet_verified"]
    )

    return {
        "total_traders": len(traders),
        "verified_wallets": verified,
        "unverified_wallets": len(traders) - verified,
        "ready_for_monitoring": 0,
        "monitoring_active": False,
        "monitoring_mode": "PAPER",
    }
    
