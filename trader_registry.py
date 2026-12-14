
import logging

from config import MONITORED_TRADERS
from database import (
    database_transaction,
    get_monitored_traders,
)

logger = logging.getLogger(__name__)


def initialize_trader_registry():
    """
    Registra gli username configurati nel database.
    I wallet restano NULL finché non vengono verificati.
    """

    try:
        with database_transaction() as con:
            for username in MONITORED_TRADERS:
                normalized = username.strip().lstrip("@")

                if not normalized:
                    continue

                con.execute(
                    """
                    INSERT OR IGNORE INTO monitored_traders
                    (username, wallet)
                    VALUES (?, NULL)
                    """,
                    (normalized,),
                )

        return {
            "success": True,
            "registered": len(MONITORED_TRADERS),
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
    Non effettua verifiche automatiche dell'identità.
    """

    if not isinstance(username, str):
        return False

    if not isinstance(wallet_address, str):
        return False

    username = username.strip().lstrip("@")
    wallet_address = wallet_address.strip()

    if not username or not wallet_address:
        return False

    if username not in MONITORED_TRADERS:
        return False

    if len(wallet_address) < 32 or len(wallet_address) > 44:
        return False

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
                SET wallet = ?
                WHERE username = ?
                """,
                (wallet_address, username),
            )

            return cursor.rowcount == 1

    except Exception:
        logger.exception(
            "Unable to register verified wallet"
        )
        return False


def get_trader_registry():
    """
    Restituisce i trader registrati e i wallet associati.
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
                "monitoring_ready": bool(wallet),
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
        "ready_for_monitoring": verified,
        "monitoring_mode": "PAPER",
  }
  
