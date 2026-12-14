
import logging

import base58

from config import MONITORED_TRADERS
from database import (
    database_transaction,
    get_monitored_traders,
    utc_now,
)

logger = logging.getLogger(__name__)


# Wallet pubblicamente attribuiti ai trader.
# L'attribuzione deve essere verificata indipendentemente
# prima di considerare affidabile l'identità.
TRADER_WALLETS = {
    "dumbcrayoneater": {
        "wallet": "5FGoPPj1nL8LCnfVnpTmreqQtqLuMXXAwuS1uahMrp8V",
        "source": "Scia / Trenchscan",
        "status": "PUBLIC_ATTRIBUTION_UNVERIFIED",
    },
    "unipcs": {
        "wallet": "2heJbC32Tpfcb3nbUb5ER61K11FGZVfVGtVnDm6LDogF",
        "source": "FomoRadar / Solscan",
        "status": "PUBLIC_ATTRIBUTION",
    },
    "pointfarmcap": {
        "wallet": "Beqv6dzTcjV2eodo8RRXCiCcnSYrS1vkQKhfqwHXqeit",
        "source": "Arkham / Solscan",
        "status": "PUBLIC_ATTRIBUTION",
    },
    "salem1299534": {
        "wallet": "2yXwy5Dsa1XtEXcsrkFVRJeyuWD3qKkMN3pP3p5VTW3V",
        "source": "Scia / Provadata",
        "status": "PUBLIC_ATTRIBUTION",
    },
    "frankdegods": {
        "wallet": "498g1rVnFcnjBjpfw1xyqA1WvgQXUU8RWuELjxkjAayQ",
        "source": "Scia / Provadata",
        "status": "PUBLIC_ATTRIBUTION",
    },
}


def normalize_username(username):
    if not isinstance(username, str):
        return None

    username = username.strip().lstrip("@").lower()
    return username or None


def validate_wallet_address(wallet_address):
    """Verifica il formato Base58 e la lunghezza di una public key Solana."""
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


def get_wallet_candidates():
    """Restituisce solo i wallet dei trader configurati."""
    configured = get_configured_usernames()
    candidates = {}

    for username, information in TRADER_WALLETS.items():
        if username not in configured:
            continue

        wallet = information["wallet"]

        if not validate_wallet_address(wallet):
            logger.error(
                "Invalid configured wallet for %s",
                username,
            )
            continue

        candidates[username] = dict(information)

    return candidates


def initialize_trader_registry():
    """
    Registra gli username e inserisce i wallet candidati.

    I wallet inseriti sono attribuzioni pubbliche:
    NON sono considerati identità verificate.
    Non vengono sovrascritti wallet già presenti.
    """

    try:
        now = utc_now()
        usernames = get_configured_usernames()
        candidates = get_wallet_candidates()

        with database_transaction() as con:

            for username in sorted(usernames):
                candidate = candidates.get(username)
                candidate_wallet = (
                    candidate["wallet"] if candidate else None
                )

                con.execute(
                    """
                    INSERT OR IGNORE INTO monitored_traders
                    (username, wallet, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        username,
                        candidate_wallet,
                        now,
                        now,
                    ),
                )

                if not candidate_wallet:
                    continue

                existing = con.execute(
                    """
                    SELECT wallet
                    FROM monitored_traders
                    WHERE username = ?
                    """,
                    (username,),
                ).fetchone()

                existing_wallet = (
                    existing["wallet"] if existing else None
                )

                if existing_wallet == candidate_wallet:
                    continue

                if existing_wallet is None:
                    assigned = con.execute(
                        """
                        SELECT username
                        FROM monitored_traders
                        WHERE wallet = ?
                        """,
                        (candidate_wallet,),
                    ).fetchone()

                    if assigned is None:
                        con.execute(
                            """
                            UPDATE monitored_traders
                            SET wallet = ?,
                                updated_at = ?
                            WHERE username = ?
                              AND wallet IS NULL
                            """,
                            (
                                candidate_wallet,
                                now,
                                username,
                            ),
                        )
                    else:
                        logger.warning(
                            "Candidate wallet already assigned: %s",
                            candidate_wallet,
                        )
                else:
                    logger.warning(
                        "Existing wallet preserved for %s; "
                        "candidate differs",
                        username,
                    )

        return {
            "success": True,
            "registered": len(usernames),
            "wallet_candidates": len(candidates),
        }

    except Exception:
        logger.exception(
            "Unable to initialize trader registry"
        )

        return {
            "success": False,
            "registered": 0,
            "wallet_candidates": 0,
        }


def register_verified_wallet(username, wallet_address):
    """
    Registra un wallet dopo una verifica esterna.

    La funzione controlla formato e unicità, ma NON prova
    autonomamente che il wallet appartenga al trader.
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

            return cursor.rowcount == 1

    except Exception:
        logger.exception(
            "Unable to register wallet"
        )
        return False


def get_trader_registry():
    """
    Restituisce i trader e i wallet registrati.

    wallet_verified rimane False: il database attuale
    non conserva una prova indipendente dell'identità.
    """

    try:
        traders = get_monitored_traders()
        candidates = get_wallet_candidates()

        result = []

        for trader in traders:
            username = normalize_username(
                trader.get("username")
            )

            wallet = (
                trader.get("wallet")
                or trader.get("wallet_address")
            )

            candidate = candidates.get(username, {})
            candidate_wallet = candidate.get("wallet")

            attribution_matches = (
                bool(wallet)
                and wallet == candidate_wallet
            )

            result.append({
                "username": username,
                "wallet": wallet,
                "wallet_format_valid": (
                    validate_wallet_address(wallet)
                    if wallet else False
                ),
                "wallet_verified": False,
                "attribution_status": (
                    candidate.get("status", "UNKNOWN")
                    if attribution_matches
                    else "UNVERIFIED"
                ),
                "evidence_source": (
                    candidate.get("source")
                    if attribution_matches
                    else None
                ),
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

    valid_wallets = sum(
        1 for trader in traders
        if trader["wallet_format_valid"]
    )

    attributed_wallets = sum(
        1 for trader in traders
        if trader["attribution_status"]
        in (
            "PUBLIC_ATTRIBUTION",
            "PUBLIC_ATTRIBUTION_UNVERIFIED",
        )
    )

    verified_wallets = sum(
        1 for trader in traders
        if trader["wallet_verified"]
    )

    return {
        "total_traders": len(traders),
        "configured_traders": len(get_configured_usernames()),
        "valid_wallet_formats": valid_wallets,
        "publicly_attributed_wallets": attributed_wallets,
        "verified_wallets": verified_wallets,
        "unverified_wallets": len(traders) - verified_wallets,
        "ready_for_monitoring": 0,
        "monitoring_active": False,
        "monitoring_mode": "PAPER",
        }
    
