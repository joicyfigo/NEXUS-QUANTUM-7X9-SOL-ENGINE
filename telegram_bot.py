
import logging
import html
import math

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
from trader_registry import (
    get_registry_status,
    get_trader_registry,
)
from risk_manager import get_risk_manager_status


logger = logging.getLogger(__name__)


def is_admin(user_id):
    return (
        ADMIN_USER_ID is not None
        and user_id is not None
        and str(user_id) == str(ADMIN_USER_ID)
    )


def safe_number(value, default=0.0):
    try:
        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (TypeError, ValueError, OverflowError):
        return default


def format_price(value):
    price = safe_number(value)

    if price <= 0:
        return "N/D"

    return f"${price:.10g}"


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
    amount = safe_number(amount_usd)
    symbol = html.escape(str(symbol or "UNKNOWN"))
    address = html.escape(str(token_address or "N/D"))
    username = html.escape(
        str(trader_username or "UNKNOWN").lstrip("@")
    )

    message = (
        "🟢 <b>PAPER BUY</b>\n\n"
        f"Token: <code>{symbol}</code>\n"
        f"Trader: @{username}\n"
        f"Importo: ${amount:.2f}\n"
        f"Prezzo simulato: {format_price(price)}\n"
        f"Indirizzo: <code>{address}</code>\n\n"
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
    amount = safe_number(amount_usd)
    pnl = safe_number(realized_pnl)

    emoji = "🟢" if pnl >= 0 else "🔴"

    symbol = html.escape(str(symbol or "UNKNOWN"))
    address = html.escape(str(token_address or "N/D"))
    safe_reason = html.escape(str(reason or "N/D"))

    message = (
        f"{emoji} <b>PAPER SELL</b>\n\n"
        f"Token: <code>{symbol}</code>\n"
        f"Valore vendita: ${amount:.2f}\n"
        f"Prezzo simulato: {format_price(price)}\n"
        f"Risultato: ${pnl:+.2f}\n"
        f"Motivo: {safe_reason}\n"
        f"Indirizzo: <code>{address}</code>\n\n"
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

    if not update.message:
        return

    await update.message.reply_text(
        "🚀 <b>NEXUS QUANTUM</b>\n\n"
        "Sistema PAPER TRADING.\n"
        "Trading reale: DISABILITATO.\n"
        "Monitoraggio automatico: NON ATTIVO.\n\n"
        "Comandi disponibili:\n"
        "/status - Stato sistema\n"
        "/portfolio - Portafoglio virtuale\n"
        "/traders - Trader registrati\n"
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

    if not update.message:
        return

    await update.message.reply_text(
        "📚 <b>NEXUS QUANTUM - AIUTO</b>\n\n"
        "/start - Avvio\n"
        "/status - Stato dei moduli\n"
        "/portfolio - Saldo e risultati PAPER\n"
        "/traders - Trader registrati e wallet\n"
        "/help - Aiuto\n\n"
        "Modalità esclusivamente PAPER.\n"
        "Nessuna transazione reale viene eseguita.",
        parse_mode=ParseMode.HTML,
    )


async def status_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    if not update.message:
        return

    try:
        risk = get_risk_manager_status()
        registry = get_registry_status()

        risk_status = risk.get(
            "status",
            "NON DISPONIBILE",
        )

        message = (
            "🧠 <b>NEXUS QUANTUM STATUS</b>\n\n"
            f"Modalità: {html.escape(str(TRADING_MODE))}\n"
            "Trading reale: DISABILITATO\n"
            f"Risk manager: {html.escape(str(risk_status))}\n\n"
            f"Trader registrati: {registry['total_traders']}\n"
            f"Wallet verificati: {registry['verified_wallets']}\n"
            f"Wallet non verificati: {registry['unverified_wallets']}\n"
            "Monitoraggio automatico: NON ATTIVO\n"
            "Esecuzione PAPER: non ancora integrata\n"
        )

        await update.message.reply_text(
            message,
            parse_mode=ParseMode.HTML,
        )

    except Exception:
        logger.exception("Status command failed")

        await update.message.reply_text(
            "Errore durante la lettura dello stato del sistema."
        )


async def portfolio_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        return

    if not update.message:
        return

    try:
        portfolio = get_portfolio_summary()

        message = (
            "💰 <b>PAPER PORTFOLIO</b>\n\n"
            f"Capitale iniziale: ${safe_number(portfolio.get('initial_capital')):.2f}\n"
            f"Saldo disponibile: ${safe_number(portfolio.get('cash_balance')):.2f}\n"
            f"Esposizione: ${safe_number(portfolio.get('open_exposure')):.2f}\n"
            f"Valore posizioni: ${safe_number(portfolio.get('positions_value')):.2f}\n"
            f"Equity: ${safe_number(portfolio.get('equity')):.2f}\n"
            f"Profitto/perdita: ${safe_number(portfolio.get('total_pnl')):+.2f}\n"
            f"Posizioni aperte: {int(safe_number(portfolio.get('open_positions')))}\n"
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

    if not update.message:
        return

    try:
        status = get_registry_status()
        traders = get_trader_registry()

        lines = [
            "👥 <b>TRADER REGISTRY</b>",
            "",
            f"Registrati: {status['total_traders']}",
            f"Wallet verificati: {status['verified_wallets']}",
            f"Wallet mancanti: {status['unverified_wallets']}",
            "",
        ]

        for trader in traders:
            username = html.escape(
                str(trader.get("username", "UNKNOWN"))
            )

            wallet = trader.get("wallet")

            if wallet:
                wallet_text = (
                    f"<code>{html.escape(str(wallet))}</code>"
                )
                wallet_status = "ASSOCIATO"
            else:
                wallet_text = "Non associato"
                wallet_status = "DA VERIFICARE"

            lines.append(
                f"• @{username}\n"
                f"  Wallet: {wallet_text}\n"
                f"  Stato: {wallet_status}"
            )

        lines.extend([
            "",
            "Monitoraggio automatico: NON ATTIVO",
            "L'associazione wallet non dimostra da sola "
            "l'identità del trader.",
        ])

        await update.message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
        )

    except Exception:
        logger.exception("Traders command failed")

        await update.message.reply_text(
            "Errore durante la lettura del registro trader."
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
    
