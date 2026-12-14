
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
    logger.info("Solana automatic monitoring: NOT IMPLEMENTED")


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

    logger.info(
        "Monitoring ready: %s",
        registry.get("ready_for_monitoring", 0),
    )


async def run_application():
    application = create_telegram_application()

    initialized = False
    started = False
    polling_started = False

    try:
        logger.info("Initializing Telegram application")

        await application.initialize()
        initialized = True

        await application.start()
        started = True

        if application.updater is None:
            raise RuntimeError(
                "Telegram updater is unavailable"
            )

        logger.info("Starting Telegram polling")

        await application.updater.start_polling(
            drop_pending_updates=True,
            allowed_updates=["message"],
        )

        polling_started = True

        logger.info(
            "Telegram interface started successfully"
        )

        logger.warning(
            "Automatic Solana trader monitoring is NOT active"
        )

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(
                    sig,
                    stop_event.set,
                )
            except (
                NotImplementedError,
                RuntimeError,
                ValueError,
            ):
                logger.debug(
                    "Signal handler unavailable for %s",
                    sig,
                )

        logger.info("NEXUS QUANTUM is waiting for commands")

        await stop_event.wait()

    finally:
        logger.info("Stopping NEXUS QUANTUM")

        if polling_started and application.updater is not None:
            try:
                await application.updater.stop()
            except Exception:
                logger.exception(
                    "Error stopping Telegram polling"
                )

        if started:
            try:
                await application.stop()
            except Exception:
                logger.exception(
                    "Error stopping Telegram application"
                )

        if initialized:
            try:
                await application.shutdown()
            except Exception:
                logger.exception(
                    "Error shutting down Telegram application"
                )

        logger.info("Application stopped")


def main():
    try:
        startup_checks()

        initialize_system()

        asyncio.run(run_application())

    except KeyboardInterrupt:
        logger.info("Shutdown requested by user")

    except Exception:
        logger.exception(
            "Fatal startup or runtime error"
        )
        raise


if __name__ == "__main__":
    main()
            
