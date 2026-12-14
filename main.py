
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


# ============================================================
# LOGGING
# ============================================================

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


# ============================================================
# STARTUP SECURITY CHECKS
# ============================================================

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
    logger.info("Automatic copy trading: NOT IMPLEMENTED")


# ============================================================
# SYSTEM INITIALIZATION
# ============================================================

def initialize_system():
    logger.info("Initializing database")

    initialize_database()

    logger.info("Database initialized successfully")

    logger.info("Initializing trader registry")

    registry_result = initialize_trader_registry()

    if not isinstance(registry_result, dict):
        raise RuntimeError(
            "Invalid trader registry initialization response"
        )

    if registry_result.get("success") is not True:
        raise RuntimeError(
            "Trader registry initialization failed"
        )

    registry = get_registry_status()

    if not isinstance(registry, dict):
        raise RuntimeError(
            "Invalid trader registry status"
        )

    total_traders = registry.get("total_traders", 0)
    verified_wallets = registry.get("verified_wallets", 0)
    unverified_wallets = registry.get("unverified_wallets", 0)
    ready_for_monitoring = registry.get(
        "ready_for_monitoring",
        0,
    )

    logger.info(
        "Registered traders: %s",
        total_traders,
    )

    logger.info(
        "Verified wallets: %s",
        verified_wallets,
    )

    logger.info(
        "Unverified wallets: %s",
        unverified_wallets,
    )

    logger.info(
        "Monitoring ready: %s",
        ready_for_monitoring,
    )

    logger.warning(
        "Trader monitoring is not active"
    )


# ============================================================
# SIGNAL HANDLING
# ============================================================

def configure_shutdown_signals(loop, stop_event):
    configured_signals = []

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(
                sig,
                stop_event.set,
            )

            configured_signals.append(sig.name)

        except (
            NotImplementedError,
            RuntimeError,
            ValueError,
            AttributeError,
        ):
            logger.debug(
                "Async signal handler unavailable for %s",
                sig,
            )

    if configured_signals:
        logger.info(
            "Shutdown signals configured: %s",
            ", ".join(configured_signals),
        )
    else:
        logger.warning(
            "Async signal handlers unavailable; "
            "keyboard interruption will be used for shutdown"
        )


# ============================================================
# SAFE APPLICATION SHUTDOWN
# ============================================================

async def shutdown_application(
    application,
    polling_started,
    application_started,
    application_initialized,
):
    logger.info("Stopping NEXUS QUANTUM")

    updater = application.updater

    # Stop Telegram polling.
    if updater is not None:
        try:
            if updater.running or polling_started:
                await updater.stop()

                logger.info(
                    "Telegram polling stopped"
                )

        except Exception:
            logger.exception(
                "Error stopping Telegram polling"
            )

    # Stop Telegram application.
    try:
        if application.running or application_started:
            await application.stop()

            logger.info(
                "Telegram application stopped"
            )

    except Exception:
        logger.exception(
            "Error stopping Telegram application"
        )

    # Release Telegram resources.
    try:
        if application_initialized:
            await application.shutdown()

            logger.info(
                "Telegram application shutdown completed"
            )

    except Exception:
        logger.exception(
            "Error shutting down Telegram application"
        )

    logger.info("NEXUS QUANTUM stopped")


# ============================================================
# MAIN ASYNC APPLICATION
# ============================================================

async def run_application():
    application = create_telegram_application()

    application_initialized = False
    application_started = False
    polling_started = False

    try:
        logger.info(
            "Initializing Telegram application"
        )

        await application.initialize()
        application_initialized = True

        logger.info(
            "Telegram application initialized"
        )

        await application.start()
        application_started = True

        logger.info(
            "Telegram application started"
        )

        if application.updater is None:
            raise RuntimeError(
                "Telegram updater is unavailable"
            )

        logger.info(
            "Starting Telegram polling"
        )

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

        logger.warning(
            "Automatic PAPER trade execution is NOT integrated"
        )

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        configure_shutdown_signals(
            loop,
            stop_event,
        )

        logger.info(
            "NEXUS QUANTUM is waiting for Telegram commands"
        )

        await stop_event.wait()

    finally:
        await shutdown_application(
            application=application,
            polling_started=polling_started,
            application_started=application_started,
            application_initialized=application_initialized,
        )


# ============================================================
# MAIN ENTRY POINT
# ============================================================

def main():
    try:
        startup_checks()

        initialize_system()

        asyncio.run(
            run_application()
        )

    except KeyboardInterrupt:
        logger.info(
            "Shutdown requested by user"
        )

    except Exception:
        logger.exception(
            "Fatal startup or runtime error"
        )

        raise

    finally:
        logger.info(
            "NEXUS QUANTUM process finished"
        )


# ============================================================
# EXECUTION
# ============================================================

if __name__ == "__main__":
    main()
    
