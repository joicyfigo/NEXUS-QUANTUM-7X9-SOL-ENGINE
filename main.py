
import asyncio
import logging
import signal
import sys

from config import (
    TRADING_MODE,
    REAL_TRADING_ENABLED,
    validate_config,
    TRANSACTION_POLL_INTERVAL,
)

from database import (
    initialize_database,
    verify_database,
)

from trader_registry import (
    initialize_trader_registry,
    get_registry_status,
)

from wallet_monitor import (
    scan_all_traders,
    get_monitor_status,
)

from telegram_bot import create_telegram_application
from copy_trader import process_wallet_events


# ============================================================
# CONFIGURATION
# ============================================================

WALLET_SCAN_INTERVAL_SECONDS = max(
    5,
    int(TRANSACTION_POLL_INTERVAL),
)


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
# STARTUP SECURITY
# ============================================================

def startup_checks():

    logger.info("Starting NEXUS QUANTUM")

    if TRADING_MODE != "PAPER":
        raise RuntimeError(
            "SECURITY ERROR: PAPER mode is mandatory."
        )

    if REAL_TRADING_ENABLED is not False:
        raise RuntimeError(
            "SECURITY ERROR: Real trading must remain disabled."
        )

    validate_config()

    logger.info("Trading mode: PAPER")
    logger.info("Real trading: PERMANENTLY DISABLED")
    logger.info("Network: SOLANA")
    logger.info("Automatic execution: NOT CONNECTED")


# ============================================================
# SYSTEM INITIALIZATION
# ============================================================

def initialize_system():

    logger.info("Initializing database")

    initialize_database()

    if not verify_database():
        raise RuntimeError(
            "Database integrity verification failed."
        )

    logger.info("Database initialized and verified")

    logger.info("Initializing trader registry")

    registry_result = initialize_trader_registry()

    if not isinstance(registry_result, dict):
        raise RuntimeError(
            "Invalid trader registry initialization response."
        )

    if registry_result.get("success") is not True:
        raise RuntimeError(
            "Trader registry initialization failed."
        )

    registry = get_registry_status()

    if not isinstance(registry, dict):
        raise RuntimeError(
            "Invalid trader registry status."
        )

    logger.info(
        "Trader registry status: %s",
        registry,
    )

    monitor_status = get_monitor_status()

    if not isinstance(monitor_status, dict):
        raise RuntimeError(
            "Invalid wallet monitor status."
        )

    logger.info(
        "Wallet monitor status: %s",
        monitor_status,
    )

    if not monitor_status.get("rpc_configured"):
        logger.warning(
            "Solana RPC is not configured correctly."
        )

    if registry.get("verified_wallets", 0) == 0:
        logger.warning(
            "No independently verified trader wallets."
        )

    logger.warning(
        "Detected transactions are not automatically "
        "classified as confirmed swaps."
    )

    logger.warning(
        "Automatic PAPER trade execution is not connected."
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
                sig.name,
            )

    if configured_signals:
        logger.info(
            "Shutdown signals configured: %s",
            ", ".join(configured_signals),
        )
    else:
        logger.warning(
            "Async signal handlers unavailable."
        )


# ============================================================
# WALLET MONITORING LOOP
# ============================================================

async def wallet_monitor_loop(stop_event, application):

    logger.info(
        "Solana wallet monitoring loop started."
    )

    while not stop_event.is_set():

        try:

            logger.info(
                "Starting monitored wallet scan."
            )

            result = await asyncio.to_thread(
                scan_all_traders
            )

            if isinstance(result, list):
                detected_count = len(result)
            else:
                detected_count = 0

            logger.info(
                "Wallet scan completed. "
                "Detected records: %s",
                detected_count,
            )

            if detected_count > 0:
                pipeline = await process_wallet_events(
                    result, application
                )
                logger.info("PAPER copy-trader pipeline: %s", pipeline)

        except asyncio.CancelledError:
            raise

        except Exception:

            logger.exception(
                "Wallet monitoring scan failed."
            )

        try:

            await asyncio.wait_for(
                stop_event.wait(),
                timeout=WALLET_SCAN_INTERVAL_SECONDS,
            )

        except asyncio.TimeoutError:
            continue

    logger.info(
        "Solana wallet monitoring loop stopped."
    )


# ============================================================
# SAFE TELEGRAM SHUTDOWN
# ============================================================

async def shutdown_application(
    application,
    polling_started,
    application_started,
    application_initialized,
):

    logger.info("Stopping NEXUS QUANTUM.")

    updater = application.updater

    if updater is not None:

        try:

            if updater.running or polling_started:

                await updater.stop()

                logger.info(
                    "Telegram polling stopped."
                )

        except Exception:

            logger.exception(
                "Error stopping Telegram polling."
            )

    try:

        if application.running or application_started:

            await application.stop()

            logger.info(
                "Telegram application stopped."
            )

    except Exception:

        logger.exception(
            "Error stopping Telegram application."
        )

    try:

        if application_initialized:

            await application.shutdown()

            logger.info(
                "Telegram application shutdown completed."
            )

    except Exception:

        logger.exception(
            "Error shutting down Telegram application."
        )

    logger.info("NEXUS QUANTUM stopped.")


# ============================================================
# ASYNC APPLICATION
# ============================================================

async def run_application():

    application = create_telegram_application()

    if application is None:
        raise RuntimeError(
            "Telegram application creation failed."
        )

    application_initialized = False
    application_started = False
    polling_started = False

    stop_event = asyncio.Event()
    monitor_task = None

    loop = asyncio.get_running_loop()

    configure_shutdown_signals(
        loop,
        stop_event,
    )

    try:

        # ----------------------------------------------------
        # TELEGRAM INITIALIZATION
        # ----------------------------------------------------

        logger.info(
            "Initializing Telegram application."
        )

        await application.initialize()

        application_initialized = True

        logger.info(
            "Telegram application initialized."
        )

        # ----------------------------------------------------
        # TELEGRAM START
        # ----------------------------------------------------

        await application.start()

        application_started = True

        logger.info(
            "Telegram application started."
        )

        if application.updater is None:
            raise RuntimeError(
                "Telegram updater is unavailable."
            )

        # ----------------------------------------------------
        # TELEGRAM POLLING
        # ----------------------------------------------------

        logger.info(
            "Starting Telegram polling."
        )

        await application.updater.start_polling(
            drop_pending_updates=True,
            allowed_updates=["message"],
        )

        polling_started = True

        logger.info(
            "Telegram polling started successfully."
        )

        # ----------------------------------------------------
        # WALLET MONITOR
        # ----------------------------------------------------

        monitor_task = asyncio.create_task(
            wallet_monitor_loop(stop_event, application),
            name="nexus-wallet-monitor",
        )

        logger.info(
            "NEXUS QUANTUM is running."
        )

        logger.info(
            "Telegram commands: ACTIVE"
        )

        logger.info(
            "Solana wallet scanning: ACTIVE"
        )

        logger.info(
            "PAPER pipeline: CONNECTED (verified swaps only)"
        )

        logger.info(
            "Real trading: DISABLED"
        )

        await stop_event.wait()

    finally:

        stop_event.set()

        # ----------------------------------------------------
        # STOP MONITOR
        # ----------------------------------------------------

        if monitor_task is not None:

            monitor_task.cancel()

            try:

                await monitor_task

            except asyncio.CancelledError:
                pass

            except Exception:

                logger.exception(
                    "Error stopping wallet monitor."
                )

        # ----------------------------------------------------
        # STOP TELEGRAM
        # ----------------------------------------------------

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
            "Shutdown requested by user."
        )

    except Exception:

        logger.exception(
            "Fatal startup or runtime error."
        )

        raise

    finally:

        logger.info(
            "NEXUS QUANTUM process finished."
        )


# ============================================================
# EXECUTION
# ============================================================

if __name__ == "__main__":
    main()
    
