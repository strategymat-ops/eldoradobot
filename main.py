import asyncio
import logging
import sys
import os

# Ensure all prints and logs are flushed immediately to Render console
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True)

import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties

from bot.config import BOT_TOKEN, DATABASE_URL
from bot.database import init_db, seed_packages, accrue_daily_rewards
from bot.handlers import start, packages, profile, referral, admin, support

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout
)
logger = logging.getLogger(__name__)


async def handle_ping(request):
    return web.Response(text="Bot is running! Crypto Farm is active.")

async def keep_alive_task():
    """Ping own URL every 8 minutes to prevent Render free-tier from sleeping."""
    url = os.environ.get("RENDER_EXTERNAL_URL")
    if not url:
        logger.warning("RENDER_EXTERNAL_URL not set — bot may sleep on Render free tier.")
        while True:
            await asyncio.sleep(480)
        return

    logger.info("Keep-alive ping started: %s", url)
    while True:
        await asyncio.sleep(480)  # every 8 minutes
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    logger.info("Keep-alive ping OK: %s", resp.status)
        except Exception as e:
            logger.warning("Keep-alive ping failed: %s", e)


async def daily_rewards_task():
    """Accrue reward credits periodically; DB guards prevent duplicate daily accrual."""
    await asyncio.sleep(10)
    while True:
        try:
            result = await accrue_daily_rewards()
            if result.get("items"):
                logger.info(
                    "Daily rewards accrued: %s contracts, %.2f USDT",
                    result["items"],
                    result["total"],
                )
        except Exception as e:
            logger.exception("Daily rewards task failed: %s", e)
        await asyncio.sleep(3600)

async def start_web_server():
    app = web.Application()
    app.router.add_get('/', handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info("Web server started on 0.0.0.0:%d (health check endpoint ready)", port)


async def main():
    logger.info("=== STARTING CRYPTO FARM TELEGRAM BOT ===")

    # 1. Start web server FIRST so Render immediately detects open port and marks deploy successful
    await start_web_server()

    # 2. Check and log environment variables
    has_token = bool(BOT_TOKEN and len(BOT_TOKEN) > 10)
    has_db = bool(DATABASE_URL and len(DATABASE_URL) > 10)
    logger.info("Config check: BOT_TOKEN present=%s, DATABASE_URL present=%s", has_token, has_db)

    if not has_token:
        logger.critical("FATAL: BOT_TOKEN is missing or empty! Please add BOT_TOKEN in Render Environment tab.")
        while True:
            await asyncio.sleep(3600)

    if not has_db:
        logger.critical("FATAL: DATABASE_URL is missing or empty! Please add DATABASE_URL in Render Environment tab.")
        while True:
            await asyncio.sleep(3600)

    # 3. Initialize database with retry & SSL
    try:
        await init_db()
        await seed_packages()
        logger.info("Database initialized and packages synced successfully!")
    except Exception as e:
        logger.critical("Failed to initialize database: %s", e, exc_info=True)
        # Keep web server alive so user can read Render logs and fix credentials without crash loop
        while True:
            await asyncio.sleep(3600)

    # 4. Start background tasks
    asyncio.create_task(keep_alive_task())
    asyncio.create_task(daily_rewards_task())

    # 5. Create bot and dispatcher
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
    dp = Dispatcher(storage=MemoryStorage())

    # Register routers
    dp.include_router(start.router)
    dp.include_router(packages.router)
    dp.include_router(profile.router)
    dp.include_router(referral.router)
    dp.include_router(support.router)
    dp.include_router(admin.router)

    logger.info("Bot polling started! All systems operational.")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        logger.info("Bot stopped gracefully")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Process stopped.")
    except Exception as e:
        logger.critical("Fatal exception in __main__: %s", e, exc_info=True)
        sys.exit(1)
