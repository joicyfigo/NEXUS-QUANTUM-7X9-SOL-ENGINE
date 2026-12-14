
import os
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
# CONFIGURATION VALIDATION
# ============================================================

def validate_config():

    if TRADING_MODE != "PAPER":
        raise RuntimeError(
            "Only PAPER trading is permitted."
        )

    if REAL_TRADING_ENABLED is not False:
        raise RuntimeError(
            "Real trading must remain disabled."
        )

    if INITIAL_CAPITAL_USD <= 0:
        raise ValueError(
            "Initial capital must be positive."
        )

    if TRADE_AMOUNT_USD <= 0:
        raise ValueError(
            "Trade amount must be positive."
        )

    if TRADE_AMOUNT_USD > MAX_TOKEN_EXPOSURE_USD:
        raise ValueError(
            "Trade amount exceeds token exposure limit."
        )

    if MAX_PORTFOLIO_EXPOSURE_USD > INITIAL_CAPITAL_USD:
        raise ValueError(
            "Portfolio exposure exceeds initial capital."
        )

    if MAX_OPEN_POSITIONS <= 0:
        raise ValueError(
            "Maximum open positions must be positive."
        )

    if MAX_PORTFOLIO_EXPOSURE_USD <= 0:
        raise ValueError(
            "Portfolio exposure must be positive."
        )

    if MAX_TOKEN_EXPOSURE_USD <= 0:
        raise ValueError(
            "Token exposure must be positive."
        )

    if MAX_MONITORED_TRADERS != len(MONITORED_TRADERS):
        raise ValueError(
            "Monitored trader configuration is inconsistent."
        )

    normalized = [
        trader.strip().lstrip("@").lower()
        for trader in MONITORED_TRADERS
    ]

    if len(set(normalized)) != len(normalized):
        raise ValueError(
            "Duplicate monitored traders detected."
        )

    if not 0 <= MIN_TOKEN_SCORE <= 100:
        raise ValueError(
            "Token score must be between 0 and 100."
        )

    if MIN_LIQUIDITY_USD <= 0:
        raise ValueError(
            "Minimum liquidity must be positive."
        )

    if MIN_VOLUME_5M_USD <= 0:
        raise ValueError(
            "Minimum volume must be positive."
        )

    if MAX_MARKET_DATA_AGE_SECONDS <= 0:
        raise ValueError(
            "Market data age must be positive."
        )

    if MARKET_DATA_TIMEOUT_SECONDS <= 0:
        raise ValueError(
            "Market data timeout must be positive."
        )

    if MARKET_DATA_RETRY_COUNT < 0:
        raise ValueError(
            "Market data retries cannot be negative."
        )

    if DEFAULT_SLIPPAGE_BPS < 0:
        raise ValueError(
            "Slippage cannot be negative."
        )

    if DEFAULT_FEE_BPS < 0:
        raise ValueError(
            "Fees cannot be negative."
        )

    if DATABASE_TIMEOUT_SECONDS <= 0:
        raise ValueError(
            "Database timeout must be positive."
        )

    if DATABASE_BUSY_TIMEOUT_MS < 0:
        raise ValueError(
            "Database busy timeout cannot be negative."
        )

    if not SOLANA_RPC_URL.startswith(("https://", "http://")):
        raise ValueError(
            "Invalid Solana RPC URL."
        )

    if not LOG_LEVEL:
        raise ValueError(
            "LOG_LEVEL cannot be empty."
        )


validate_config()
