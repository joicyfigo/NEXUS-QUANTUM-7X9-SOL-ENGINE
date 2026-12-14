
import asyncio
import logging
import signal
import sys

from config import (
    TRADING_MODE,
    REAL_TRADING_ENABLED,
    validate_config,
)

from database import initialize_database
from trader_registry import (
    initialize_trader_registry,
    get_registry_status,
)
from telegram_bot import create_telegram_application


logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s | "
        "%(levelname)s | "
        "%(name)s | "
        "%(message)s"
    ),
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)

logger = logging.getLogger("NEXUS_QUANTUM")


def startup_checks():
    logger.info("Starting NEXUS QUANTUM")

    if TRADING_MODE != "PAPER":
        raise RuntimeError(
            "SECURITY ERROR: PAPER mode is mandatory"
        )

    if REAL_TRADING_ENABLED is not False:
        raise RuntimeError(
            "SECURITY ERROR: real trading must remain disabled"
        )

    validate_config()

    logger.info("Trading mode: PAPER")
    logger.info("Real trading: DISABLED")


def initialize_system():
    logger.info("Initializing database")

    initialize_database()

    logger.info("Initializing trader registry")

    registry_result = initialize_trader_registry()

    if not registry_result.get("success"):
        raise RuntimeError(
            "Trader registry initialization failed"
        )

    registry = get_registry_status()

    logger.info(
        "Registered traders: %s",
        registry["total_traders"],
    )

    logger.info(
        "Verified wallets: %s",
        registry["verified_wallets"],
    )

    logger.info(
        "Unverified wallets: %s",
        registry["unverified_wallets"],
    )


async def run_application():
    application = create_telegram_application()

    logger.info("Initializing Telegram application")

    await application.initialize()
    await application.start()

    if application.updater is None:
        raise RuntimeError(
            "Telegram updater is unavailable"
        )

    logger.info("Starting Telegram polling")

    await application.updater.start_polling(
        drop_pending_updates=True,
        allowed_updates=["message"],
    )

    logger.info("NEXUS QUANTUM started successfully")

    try:
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(
                    sig,
                    stop_event.set,
                )
            except NotImplementedError:
                pass

        await stop_event.wait()

    finally:
        logger.info("Stopping NEXUS QUANTUM")

        if application.updater.running:
            await application.updater.stop()

        await application.stop()
        await application.shutdown()

        logger.info("Application stopped")


def main():
    try:
        startup_checks()
        initialize_system()

        asyncio.run(run_application())

    except KeyboardInterrupt:
        logger.info("Shutdown requested")

    except Exception:
        logger.exception(
            "Fatal startup or runtime error"
        )
        raise


if __name__ == "__main__":
    main()
      
