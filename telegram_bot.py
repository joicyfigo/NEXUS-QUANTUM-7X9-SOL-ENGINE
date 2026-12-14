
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

from wallet_monitor import get_monitor_status


logger = logging.getLogger(__name__)


# ============================================================
# SECURITY
# ============================================================

def is_admin(user_id):
    return (
        ADMIN_USER_ID is not None
        and user_id is not None
        and str(user_id) == str(ADMIN_USER_ID)
    )


def safe_number(value, default=0.0):
    try:
        if value is None or isinstance(value, bool):
            return default

        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (TypeError, ValueError, OverflowError):
        return default


def safe_integer(value, default=0):
    number = safe_number(value, None)

    if number is None or number < 0:
        return default

    if not number.is_integer():
        return default

    return int(number)


def escape_html(value):
    return html.escape(str(value or "N/D"))


def format_price(value):
    price = safe_number(value, None)

    if price is None or price <= 0:
        return "N/D"

    return f"${price:.10g}"


def format_usd(value):
    number = safe_number(value, None)

    if number is None:
        return "N/D"

    return f"${number:.2f}"


def admin_only(update):
    user = update.effective_user

    return bool(
        user
        and is_admin(user.id)
        and update.message
    )


# ============================================================
# TELEGRAM NOTIFICATIONS
# ============================================================

async def send_message(application, message):
    if not BOT_TOKEN:
        logger.error("Telegram BOT_TOKEN is missing")
        return False

    if ADMIN_USER_ID is None:
        logger.error("Telegram ADMIN_USER_ID is missing")
        return False

    if application is None:
        logger.error("Telegram application is missing")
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
    amount = safe_number(amount_usd, None)

    if amount is None or amount <= 0:
        logger.error("Invalid PAPER BUY notification amount")
        return False

    safe_symbol = escape_html(symbol)
    address = escape_html(token_address)

    username = escape_html(
        str(trader_username or "UNKNOWN").lstrip("@")
    )

    message = (
        "🟢 <b>PAPER BUY</b>\n\n"
        f"Token: <code>{safe_symbol}</code>\n"
        f"Trader: @{username}\n"
        f"Importo: {format_usd(amount)}\n"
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
    amount = safe_number(amount_usd, None)
    pnl = safe_number(realized_pnl, None)

    if amount is None or amount < 0:
        logger.error("Invalid PAPER SELL notification amount")
        return False

    if pnl is None:
        logger.error("Invalid PAPER SELL notification PnL")
        return False

    emoji = "🟢" if pnl >= 0 else "🔴"

    safe_symbol = escape_html(symbol)
    address = escape_html(token_address)
    safe_reason = escape_html(reason)

    message = (
        f"{emoji} <b>PAPER SELL</b>\n\n"
        f"Token: <code>{safe_symbol}</code>\n"
        f"Valore vendita: {format_usd(amount)}\n"
        f"Prezzo simulato: {format_price(price)}\n"
        f"Risultato netto: {format_usd(pnl)}\n"
        f"Motivo: {safe_reason}\n"
        f"Indirizzo: <code>{address}</code>\n\n"
        "⚠️ Operazione esclusivamente simulata."
    )

    return await send_message(application, message)


# ============================================================
# START COMMAND
# ============================================================

async def start_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not admin_only(update):
        return

    message = (
        "🚀 <b>NEXUS QUANTUM</b>\n\n"
        "Sistema: PAPER TRADING\n"
        "Capitale virtuale iniziale: $100.00\n"
        "Importo per operazione: $2.00\n"
        "Trading reale: DISABILITATO\n\n"
        "<b>Funzioni:</b>\n"
        "Monitoraggio wallet: avviato da main.py\n"
        "Analisi automatica token: non collegata\n"
        "Copy trading PAPER: non integrato\n\n"
        "<b>Comandi disponibili:</b>\n"
        "/status - Stato sistema\n"
        "/portfolio - Portafoglio virtuale\n"
        "/traders - Trader registrati\n"
        "/help - Aiuto\n\n"
        "Nessuna transazione reale viene eseguita."
    )

    await update.message.reply_text(
        message,
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# HELP COMMAND
# ============================================================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not admin_only(update):
        return

    message = (
        "📚 <b>NEXUS QUANTUM - AIUTO</b>\n\n"
        "/start - Avvio\n"
        "/status - Stato dei moduli\n"
        "/portfolio - Saldo e risultati PAPER\n"
        "/traders - Trader registrati e wallet\n"
        "/help - Aiuto\n\n"
        "<b>Configurazione:</b>\n"
        "Modalità: PAPER esclusivamente\n"
        "Capitale virtuale: $100\n"
        "Importo operazione: $2\n"
        "Trading reale: disabilitato\n\n"
        "Il monitor rileva variazioni dei saldi token. "
        "Non tutte le variazioni rappresentano swap."
    )

    await update.message.reply_text(
        message,
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# STATUS COMMAND
# ============================================================

async def status_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not admin_only(update):
        return

    try:
        risk = get_risk_manager_status()
        registry = get_registry_status()
        monitor = get_monitor_status()

        if not isinstance(risk, dict):
            risk = {}

        if not isinstance(registry, dict):
            registry = {}

        if not isinstance(monitor, dict):
            monitor = {}

        total_traders = safe_integer(
            registry.get("total_traders")
        )

        verified_wallets = safe_integer(
            registry.get("verified_wallets")
        )

        unverified_wallets = safe_integer(
            registry.get("unverified_wallets")
        )

        rpc_configured = monitor.get(
            "rpc_configured"
        ) is True

        swap_verification = monitor.get(
            "swap_verification"
        ) is True

        risk_status = risk.get(
            "status",
            "NON DISPONIBILE",
        )

        rpc_status = (
            "CONFIGURATO"
            if rpc_configured
            else "NON CONFIGURATO"
        )

        swap_status = (
            "ATTIVA"
            if swap_verification
            else "NON IMPLEMENTATA"
        )

        message = (
            "🧠 <b>NEXUS QUANTUM STATUS</b>\n\n"
            f"Modalità: {escape_html(TRADING_MODE)}\n"
            "Trading reale: DISABILITATO\n"
            f"Risk manager: {escape_html(risk_status)}\n\n"
            "<b>TRADER</b>\n"
            f"Registrati: {total_traders}\n"
            f"Wallet verificati: {verified_wallets}\n"
            f"Wallet non verificati: {unverified_wallets}\n\n"
            "<b>SOLANA MONITOR</b>\n"
            f"RPC: {rpc_status}\n"
            "Ciclo scansione: gestito da main.py\n"
            "Rilevamento variazioni token: DISPONIBILE\n"
            f"Verifica swap: {swap_status}\n\n"
            "<b>TRADING</b>\n"
            "Analisi token automatica: NON COLLEGATA\n"
            "Esecuzione PAPER automatica: NON INTEGRATA\n"
            "Esecuzione reale: IMPOSSIBILE\n"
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


# ============================================================
# PORTFOLIO COMMAND
# ============================================================

async def portfolio_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not admin_only(update):
        return

    try:
        portfolio = get_portfolio_summary()

        if not isinstance(portfolio, dict):
            raise ValueError("Invalid portfolio response")

        initial_capital = safe_number(
            portfolio.get("initial_capital")
        )

        cash_balance = safe_number(
            portfolio.get("cash_balance")
        )

        open_exposure = safe_number(
            portfolio.get("open_exposure")
        )

        positions_value = safe_number(
            portfolio.get("positions_value")
        )

        equity = safe_number(
            portfolio.get("equity")
        )

        total_pnl = safe_number(
            portfolio.get("total_pnl")
        )

        open_positions = safe_integer(
            portfolio.get("open_positions")
        )

        message = (
            "💰 <b>PAPER PORTFOLIO</b>\n\n"
            f"Capitale iniziale: {format_usd(initial_capital)}\n"
            f"Saldo disponibile: {format_usd(cash_balance)}\n"
            f"Esposizione: {format_usd(open_exposure)}\n"
            f"Valore posizioni: {format_usd(positions_value)}\n"
            f"Equity: {format_usd(equity)}\n"
            f"Profitto/perdita: {format_usd(total_pnl)}\n"
            f"Posizioni aperte: {open_positions}\n\n"
            "⚠️ Risultati esclusivamente simulati."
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


# ============================================================
# TRADERS COMMAND
# ============================================================

async def traders_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not admin_only(update):
        return

    try:
        status = get_registry_status()
        traders = get_trader_registry()

        if not isinstance(status, dict):
            status = {}

        if not isinstance(traders, list):
            traders = []

        lines = [
            "👥 <b>TRADER REGISTRY</b>",
            "",
            f"Registrati: {safe_integer(status.get('total_traders'))}",
            f"Wallet verificati: {safe_integer(status.get('verified_wallets'))}",
            f"Wallet non verificati: {safe_integer(status.get('unverified_wallets'))}",
            "",
        ]

        for trader in traders:
            if not isinstance(trader, dict):
                continue

            username = escape_html(
                trader.get("username", "UNKNOWN")
            )

            wallet = trader.get("wallet")

            wallet_verified = (
                trader.get("wallet_verified") is True
            )

            attribution_status = escape_html(
                trader.get(
                    "attribution_status",
                    "NON DISPONIBILE",
                )
            )

            evidence_source = escape_html(
                trader.get(
                    "evidence_source",
                    "N/D",
                )
            )

            if isinstance(wallet, str) and wallet.strip():
                wallet_text = (
                    f"<code>{escape_html(wallet)}</code>"
                )

                wallet_status = (
                    "VERIFICATO"
                    if wallet_verified
                    else "NON VERIFICATO"
                )

            else:
                wallet_text = "Non associato"
                wallet_status = "DA VERIFICARE"

            lines.append(
                f"• <b>@{username}</b>\n"
                f"  Wallet: {wallet_text}\n"
                f"  Verifica: {wallet_status}\n"
                f"  Attribuzione: {attribution_status}\n"
                f"  Fonte: {evidence_source}\n"
            )

        lines.extend([
            "Il formato valido di un wallet non prova "
            "l'identità del trader.",
            "",
            "Le attribuzioni pubbliche non equivalgono "
            "a verifiche indipendenti.",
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


# ============================================================
# TELEGRAM APPLICATION
# ============================================================

def create_telegram_application():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if ADMIN_USER_ID is None:
        raise RuntimeError("ADMIN_USER_ID is missing")

    if str(TRADING_MODE).upper() != "PAPER":
        raise RuntimeError(
            "NEXUS QUANTUM supports PAPER mode only."
        )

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

    logger.info(
        "NEXUS QUANTUM Telegram application initialized in PAPER mode."
    )

    return application
        
