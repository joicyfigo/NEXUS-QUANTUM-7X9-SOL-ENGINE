"""Fail-closed PAPER copy-trading pipeline for verified Solana swaps.

This module deliberately refuses UNCONFIRMED_SWAP events.  It never signs,
submits, or broadcasts blockchain transactions.
"""
import logging

from config import TRADE_AMOUNT_USD
from market_data import get_token_market_data
from security_checker import check_token_security
from token_analyzer import analyze_token
from risk_manager import evaluate_trade_risk
from paper_engine import open_position, close_position
from telegram_bot import notify_buy, notify_sell

logger = logging.getLogger(__name__)


def _verified_event(event, expected):
    if not isinstance(event, dict):
        return False
    return (
        event.get("classification") == expected
        and event.get("swap_verified") is True
        and bool(event.get("signature"))
        and bool(event.get("wallet"))
        and bool(event.get("token_address"))
    )


async def process_wallet_events(events, telegram_application):
    """Process only events independently marked as verified swaps.

    Current wallet_monitor emits UNCONFIRMED_SWAP until its on-chain swap
    classifier can prove a DEX swap. That is intentional: no transfer is
    silently promoted into a buy/sell.
    """
    summary = {"received": 0, "ignored_unverified": 0,
               "bought": 0, "sold": 0, "rejected": 0}

    if not isinstance(events, list):
        return summary

    for event in events:
        summary["received"] += 1
        if not isinstance(event, dict):
            summary["ignored_unverified"] += 1
            continue

        token = event.get("token_address")
        signature = event.get("signature")
        trader = event.get("trader")

        if _verified_event(event, "VERIFIED_BUY"):
            market_result = await __import__("asyncio").to_thread(
                get_token_market_data, token
            )
            if not isinstance(market_result, dict) or market_result.get("success") is not True:
                summary["rejected"] += 1
                logger.info("PAPER BUY rejected: market data unavailable (%s)", token)
                continue
            market = market_result.get("data")

            security_result = await __import__("asyncio").to_thread(
                check_token_security, token
            )
            if not isinstance(security_result, dict) or security_result.get("success") is not True:
                summary["rejected"] += 1
                logger.info("PAPER BUY rejected: security data unavailable (%s)", token)
                continue
            security = security_result.get("data")
            if not isinstance(security, dict):
                summary["rejected"] += 1
                continue

            analysis = await __import__("asyncio").to_thread(
                analyze_token, market, security
            )
            decision = await __import__("asyncio").to_thread(
                evaluate_trade_risk, token, market, analysis
            )
            if not getattr(decision, "approved", False):
                summary["rejected"] += 1
                logger.info("PAPER BUY risk rejected: %s", getattr(decision, "reason", "UNKNOWN"))
                continue

            result = await __import__("asyncio").to_thread(
                open_position,
                token,
                market.get("symbol") or "UNKNOWN",
                market.get("price_usd"),
                trader,
                signature,
                TRADE_AMOUNT_USD,
            )
            if isinstance(result, dict) and result.get("success") is True:
                summary["bought"] += 1
                await notify_buy(
                    telegram_application,
                    market.get("symbol") or "UNKNOWN",
                    token,
                    TRADE_AMOUNT_USD,
                    market.get("price_usd"),
                    trader,
                )
            else:
                summary["rejected"] += 1
                logger.info("PAPER BUY not opened: %s", (result or {}).get("reason", "UNKNOWN"))
            continue

        # A full exit is required. Partial sells are not converted into a
        # full-position close because the current paper engine has no partial close.
        if _verified_event(event, "VERIFIED_SELL") and event.get("full_position_exit") is True:
            market_result = await __import__("asyncio").to_thread(
                get_token_market_data, token
            )
            if not isinstance(market_result, dict) or market_result.get("success") is not True:
                summary["rejected"] += 1
                continue
            market = market_result.get("data") or {}
            result = await __import__("asyncio").to_thread(
                close_position,
                token,
                market.get("price_usd"),
                "VERIFIED_TRADER_EXIT",
            )
            if isinstance(result, dict) and result.get("success") is True:
                summary["sold"] += 1
                await notify_sell(
                    telegram_application,
                    market.get("symbol") or "UNKNOWN",
                    token,
                    result.get("net_proceeds_usd", 0),
                    market.get("price_usd"),
                    result.get("realized_pnl_usd", 0),
                    "VERIFIED_TRADER_EXIT",
                )
            else:
                summary["rejected"] += 1
            continue

        summary["ignored_unverified"] += 1

    return summary
