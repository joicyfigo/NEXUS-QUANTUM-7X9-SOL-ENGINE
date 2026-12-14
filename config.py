
import os
import math
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# ============================================================
# NEXUS QUANTUM - CENTRAL CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATABASE_PATH = DATA_DIR / "nexus_quantum.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# TELEGRAM
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

_admin_id = os.getenv("ADMIN_USER_ID", "").strip()

try:
    ADMIN_USER_ID = int(_admin_id) if _admin_id else None
except ValueError as exc:
    raise RuntimeError(
        "ADMIN_USER_ID must be a numeric Telegram user ID."
    ) from exc


# ============================================================
# PAPER TRADING - REAL TRADING PERMANENTLY DISABLED
# ============================================================

TRADING_MODE = "PAPER"
REAL_TRADING_ENABLED = False

INITIAL_CAPITAL_USD = 100.00
TRADE_AMOUNT_USD = 2.00

MAX_OPEN_POSITIONS = 15
MAX_PORTFOLIO_EXPOSURE_USD = 30.00
MAX_TOKEN_EXPOSURE_USD = 2.00


# ============================================================
# SOLANA NETWORK
# ============================================================

NETWORK = "SOLANA"
CHAIN_ID = "solana"

SOLANA_RPC_URL = os.getenv(
    "SOLANA_RPC_URL",
    "https://api.mainnet-beta.solana.com"
).strip()

TRANSACTION_POLL_INTERVAL = 2
RECONNECT_DELAY_SECONDS = 5
MAX_RECONNECT_DELAY_SECONDS = 60


# ============================================================
# SELECTED TRADERS
# ============================================================

MONITORED_TRADERS = [
    "@DumbCrayonEater",
    "@unipcs",
    "@pointfarmcap",
    "@Salem1299534",
    "@frankdegods",
]

MAX_MONITORED_TRADERS = 5


# ============================================================
# TOKEN ANALYSIS
# ============================================================

MIN_TOKEN_SCORE = 85

MIN_LIQUIDITY_USD = 15000.00
MIN_VOLUME_5M_USD = 5000.00

MAX_TOP10_HOLDER_PERCENT = 35.0
MAX_SINGLE_HOLDER_PERCENT = 15.0

REJECT_MINT_AUTHORITY = True
REJECT_FREEZE_AUTHORITY = True
REJECT_SUSPICIOUS_WALLETS = True
REQUIRE_LIQUIDITY_LOCK = True


# ============================================================
# MARKET DATA
# ============================================================

MAX_MARKET_DATA_AGE_SECONDS = 60
MARKET_DATA_TIMEOUT_SECONDS = 15
MARKET_DATA_RETRY_COUNT = 3


# ============================================================
# PAPER EXECUTION
# ============================================================

SIMULATE_FEES = True
SIMULATE_SLIPPAGE = True

DEFAULT_SLIPPAGE_BPS = 100
DEFAULT_FEE_BPS = 30


# ============================================================
# DATABASE
# ============================================================

DATABASE_TIMEOUT_SECONDS = 30
DATABASE_BUSY_TIMEOUT_MS = 30000


# ============================================================
# LOGGING
# ============================================================

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()


# ============================================================
# VALIDATION HELPERS
# ============================================================

def _require_number(name, value, minimum=None, maximum=None):
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric.")

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} must be numeric.")

    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")

    if minimum is not None and number < minimum:
        raise ValueError(f"{name} is below its minimum.")

    if maximum is not None and number > maximum:
        raise ValueError(f"{name} exceeds its maximum.")

    return number


def _require_integer(name, value, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")

    if minimum is not None and value < minimum:
        raise ValueError(f"{name} is below its minimum.")

    if maximum is not None and value > maximum:
        raise ValueError(f"{name} exceeds its maximum.")

    return value


# ============================================================
# CONFIGURATION VALIDATION
# ============================================================

def validate_config():

    # --------------------------------------------------------
    # TRADING SAFETY
    # --------------------------------------------------------

    if TRADING_MODE != "PAPER":
        raise RuntimeError(
            "Only PAPER trading is permitted."
        )

    if REAL_TRADING_ENABLED is not False:
        raise RuntimeError(
            "Real trading must remain disabled."
        )

    # --------------------------------------------------------
    # CAPITAL AND EXPOSURE
    # --------------------------------------------------------

    _require_number(
        "INITIAL_CAPITAL_USD",
        INITIAL_CAPITAL_USD,
        minimum=0.01,
    )

    _require_number(
        "TRADE_AMOUNT_USD",
        TRADE_AMOUNT_USD,
        minimum=0.01,
    )

    _require_number(
        "MAX_TOKEN_EXPOSURE_USD",
        MAX_TOKEN_EXPOSURE_USD,
        minimum=0.01,
    )

    _require_number(
        "MAX_PORTFOLIO_EXPOSURE_USD",
        MAX_PORTFOLIO_EXPOSURE_USD,
        minimum=0.01,
    )

    if TRADE_AMOUNT_USD > MAX_TOKEN_EXPOSURE_USD:
        raise ValueError(
            "Trade amount exceeds token exposure limit."
        )

    if MAX_PORTFOLIO_EXPOSURE_USD > INITIAL_CAPITAL_USD:
        raise ValueError(
            "Portfolio exposure exceeds initial capital."
        )

    if MAX_TOKEN_EXPOSURE_USD > MAX_PORTFOLIO_EXPOSURE_USD:
        raise ValueError(
            "Token exposure exceeds portfolio exposure."
        )

    _require_integer(
        "MAX_OPEN_POSITIONS",
        MAX_OPEN_POSITIONS,
        minimum=1,
        maximum=100,
    )

    # --------------------------------------------------------
    # TRADER REGISTRY
    # --------------------------------------------------------

    if not isinstance(MONITORED_TRADERS, list):
        raise ValueError(
            "MONITORED_TRADERS must be a list."
        )

    _require_integer(
        "MAX_MONITORED_TRADERS",
        MAX_MONITORED_TRADERS,
        minimum=1,
        maximum=100,
    )

    if MAX_MONITORED_TRADERS != len(MONITORED_TRADERS):
        raise ValueError(
            "Monitored trader configuration is inconsistent."
        )

    normalized = []

    for trader in MONITORED_TRADERS:

        if not isinstance(trader, str):
            raise ValueError(
                "Invalid monitored trader username."
            )

        username = trader.strip().lstrip("@").lower()

        if not username:
            raise ValueError(
                "Empty monitored trader username."
            )

        if len(username) > 64:
            raise ValueError(
                "Monitored trader username is too long."
            )

        if not all(
            character.isalnum() or character == "_"
            for character in username
        ):
            raise ValueError(
                "Invalid characters in monitored trader username."
            )

        normalized.append(username)

    if len(set(normalized)) != len(normalized):
        raise ValueError(
            "Duplicate monitored traders detected."
        )

    # --------------------------------------------------------
    # TOKEN ANALYSIS
    # --------------------------------------------------------

    _require_number(
        "MIN_TOKEN_SCORE",
        MIN_TOKEN_SCORE,
        minimum=0,
        maximum=100,
    )

    _require_number(
        "MIN_LIQUIDITY_USD",
        MIN_LIQUIDITY_USD,
        minimum=0.01,
    )

    _require_number(
        "MIN_VOLUME_5M_USD",
        MIN_VOLUME_5M_USD,
        minimum=0.01,
    )

    _require_number(
        "MAX_TOP10_HOLDER_PERCENT",
        MAX_TOP10_HOLDER_PERCENT,
        minimum=0,
        maximum=100,
    )

    _require_number(
        "MAX_SINGLE_HOLDER_PERCENT",
        MAX_SINGLE_HOLDER_PERCENT,
        minimum=0,
        maximum=100,
    )

    security_flags = [
        REJECT_MINT_AUTHORITY,
        REJECT_FREEZE_AUTHORITY,
        REJECT_SUSPICIOUS_WALLETS,
        REQUIRE_LIQUIDITY_LOCK,
    ]

    if not all(
        isinstance(flag, bool)
        for flag in security_flags
    ):
        raise ValueError(
            "Security configuration flags must be boolean."
        )

    # --------------------------------------------------------
    # MARKET DATA
    # --------------------------------------------------------

    _require_number(
        "MAX_MARKET_DATA_AGE_SECONDS",
        MAX_MARKET_DATA_AGE_SECONDS,
        minimum=1,
    )

    _require_number(
        "MARKET_DATA_TIMEOUT_SECONDS",
        MARKET_DATA_TIMEOUT_SECONDS,
        minimum=1,
        maximum=120,
    )

    _require_integer(
        "MARKET_DATA_RETRY_COUNT",
        MARKET_DATA_RETRY_COUNT,
        minimum=0,
        maximum=10,
    )

    # --------------------------------------------------------
    # EXECUTION COSTS
    # --------------------------------------------------------

    if not isinstance(SIMULATE_FEES, bool):
        raise ValueError(
            "SIMULATE_FEES must be boolean."
        )

    if not isinstance(SIMULATE_SLIPPAGE, bool):
        raise ValueError(
            "SIMULATE_SLIPPAGE must be boolean."
        )

    _require_number(
        "DEFAULT_SLIPPAGE_BPS",
        DEFAULT_SLIPPAGE_BPS,
        minimum=0,
        maximum=9999,
    )

    _require_number(
        "DEFAULT_FEE_BPS",
        DEFAULT_FEE_BPS,
        minimum=0,
        maximum=9999,
    )

    # --------------------------------------------------------
    # DATABASE
    # --------------------------------------------------------

    _require_number(
        "DATABASE_TIMEOUT_SECONDS",
        DATABASE_TIMEOUT_SECONDS,
        minimum=0.1,
        maximum=300,
    )

    _require_integer(
        "DATABASE_BUSY_TIMEOUT_MS",
        DATABASE_BUSY_TIMEOUT_MS,
        minimum=0,
        maximum=300000,
    )

    # --------------------------------------------------------
    # SOLANA
    # --------------------------------------------------------

    if NETWORK != "SOLANA":
        raise ValueError(
            "Only the Solana network is supported."
        )

    if CHAIN_ID != "solana":
        raise ValueError(
            "Invalid Solana chain identifier."
        )

    if not isinstance(SOLANA_RPC_URL, str):
        raise ValueError(
            "Invalid Solana RPC URL."
        )

    if not SOLANA_RPC_URL.startswith("https://"):
        raise ValueError(
            "Solana RPC must use HTTPS."
        )

    _require_number(
        "TRANSACTION_POLL_INTERVAL",
        TRANSACTION_POLL_INTERVAL,
        minimum=0.5,
        maximum=60,
    )

    _require_number(
        "RECONNECT_DELAY_SECONDS",
        RECONNECT_DELAY_SECONDS,
        minimum=1,
        maximum=300,
    )

    _require_number(
        "MAX_RECONNECT_DELAY_SECONDS",
        MAX_RECONNECT_DELAY_SECONDS,
        minimum=1,
        maximum=900,
    )

    if MAX_RECONNECT_DELAY_SECONDS < RECONNECT_DELAY_SECONDS:
        raise ValueError(
            "Maximum reconnect delay cannot be lower than initial delay."
        )

    # --------------------------------------------------------
    # LOGGING
    # --------------------------------------------------------

    allowed_log_levels = {
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
        "CRITICAL",
    }

    if LOG_LEVEL not in allowed_log_levels:
        raise ValueError(
            "Invalid LOG_LEVEL."
        )

    return True


validate_config()
    
