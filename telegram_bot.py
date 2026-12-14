
import logging
import html

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

from config import (
    BOT_TOKEN,
    ADMIN_USER_ID,
    TRADING_MODE,
)

from paper_engine import get_portfolio_summary
from trader_registry import get_registry_status
from risk_manager import get_risk_manager_status


logger = logging.getLogger(__name__)


def is_admin(user_id):
    return (
        ADMIN_USER_ID is not None
        and str(user_id) == str(ADMIN_USER_ID)
    )


async def send_message(application, message):
    if not BOT_TOKEN:
        logger.error("Telegram BOT_TOKEN is missing")
        return False

    if ADMIN_USER_ID is None:
        logger.error("Telegram ADMIN_USER_ID is missing")
        return False

    try:
        await application.bot.send_message(
            chat_id=ADMIN_USER_ID,
            text=message,
            parse_mode=ParseMode.HTML,
        )
        return True

    except Exception:
        logger.exception("Telegram message failed")
        return False


async def notify_buy(
    application,
    symbol,
    token_address,
    amount_usd,
    price,
    trader_username,
):
    message = (
        "🟢 <b>PAPER BUY</b>\n\n"
        f"Token: <code>{html.escape(str(symbol))}</code>\n"
        f"Trader: @{html.escape(str(trader_username))}\n"
        f"Importo: ${amount_usd:.2f}\n"
        f"Prezzo simulato: ${price:.10f}\n"
        f"Indirizzo: <code>{html.escape(str(token_address))}</code>\n\n"
        "⚠️ Operazione esclusivamente simulata."
    )

    return await send_message(application, message)


async def notify_sell(
    application,
    symbol,
    token_address,
    amount_usd,
    price,
    realized_pnl,
    reason,
):
    emoji = "🟢" if realized_pnl >= 0 else "🔴"

    message = (
        f"{emoji} <b>PAPER SELL</b>\n\n"
        f"Token: <code>{html.escape(str(symbol))}</code>\n"
        f"Valore vendita: ${amount_usd:.2f}\n"
        f"Prezzo simulato: ${price:.10f}\n"
        f"Risultato: ${realized_pnl:+.2f}\n"
        f"Motivo: {html.escape(str(reason))}\n"
        f"Indirizzo: <code>{html.escape(str(token_address))}</code>\n\n"
        "⚠️ Operazione esclusivamente simulata."
    )

    return await send_message(application, message)


async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    await update.message.reply_text(
        "🚀 <b>NEXUS QUANTUM</b>\n\n"
        "Sistema PAPER TRADING.\n"
        "Trading reale: DISABILITATO.\n\n"
        "Comandi disponibili:\n"
        "/status - Stato sistema\n"
        "/portfolio - Portafoglio virtuale\n"
        "/traders - Trader monitorati\n"
        "/help - Aiuto",
        parse_mode=ParseMode.HTML,
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    await update.message.reply_text(
        "/start - Avvio\n"
        "/status - Stato dei moduli\n"
        "/portfolio - Saldo e risultati\n"
        "/traders - Stato dei trader\n"
        "/help - Aiuto"
    )


async def status_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    risk = get_risk_manager_status()
    registry = get_registry_status()

    message = (
        "🧠 <b>NEXUS QUANTUM STATUS</b>\n\n"
        f"Modalità: {html.escape(str(TRADING_MODE))}\n"
        "Trading reale: DISABILITATO\n"
        f"Risk manager: {html.escape(str(risk['status']))}\n"
        f"Trader registrati: {registry['total_traders']}\n"
        f"Wallet verificati: {registry['verified_wallets']}\n"
        f"Wallet non verificati: {registry['unverified_wallets']}\n"
    )

    await update.message.reply_text(
        message,
        parse_mode=ParseMode.HTML,
    )


async def portfolio_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    try:
        portfolio = get_portfolio_summary()

        message = (
            "💰 <b>PAPER PORTFOLIO</b>\n\n"
            f"Capitale iniziale: ${portfolio['initial_capital']:.2f}\n"
            f"Saldo disponibile: ${portfolio['cash_balance']:.2f}\n"
            f"Esposizione: ${portfolio['open_exposure']:.2f}\n"
            f"Valore posizioni: ${portfolio['positions_value']:.2f}\n"
            f"Equity: ${portfolio['equity']:.2f}\n"
            f"Profitto/perdita: ${portfolio['total_pnl']:+.2f}\n"
            f"Posizioni aperte: {portfolio['open_positions']}\n"
        )

        await update.message.reply_text(
            message,
            parse_mode=ParseMode.HTML,
        )

    except Exception:
        logger.exception("Portfolio command failed")
        await update.message.reply_text(
            "Errore durante la lettura del portafoglio."
        )


async def traders_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    traders = get_registry_status()

    await update.message.reply_text(
        "👥 <b>TRADER REGISTRY</b>\n\n"
        f"Registrati: {traders['total_traders']}\n"
        f"Wallet verificati: {traders['verified_wallets']}\n"
        f"Wallet mancanti: {traders['unverified_wallets']}\n"
        "\nIl monitoraggio richiede wallet verificati.",
        parse_mode=ParseMode.HTML,
    )


def create_telegram_application():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if ADMIN_USER_ID is None:
        raise RuntimeError("ADMIN_USER_ID is missing")

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start_command)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        CommandHandler("status", status_command)
    )

    application.add_handler(
        CommandHandler("portfolio", portfolio_command)
    )

    application.add_handler(
        CommandHandler("traders", traders_command)
    )

    return application
      
