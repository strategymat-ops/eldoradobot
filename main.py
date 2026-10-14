import asyncio
import logging
import sys
import os
import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties

from bot.config import BOT_TOKEN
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
        # Ping loop anyway to keep asyncio alive
        while True:
            await asyncio.sleep(480)
        return

    logger.info(f"Keep-alive ping started: {url}")
    while True:
        await asyncio.sleep(480)  # every 8 minutes
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    logger.info(f"Keep-alive ping OK: {resp.status}")
        except Exception as e:
            logger.warning(f"Keep-alive ping failed: {e}")


async def daily_rewards_task():
    """Accrue reward credits periodically; DB guards prevent duplicate daily accrual."""
    await asyncio.sleep(10)
    while True:
        try:
            result = await accrue_daily_rewards()
            if result["items"]:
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
    logger.info(f"Web server started on port {port}")


async def main():
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN not set!")
        return

    # Initialize database
    await init_db()
    await seed_packages()
    logger.info("Database initialized and packages synced")

    # Start web server (required for Render health checks)
    await start_web_server()

    # Start keep-alive background task
    asyncio.create_task(keep_alive_task())
    asyncio.create_task(daily_rewards_task())

    # Create bot and dispatcher
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
    dp = Dispatcher(storage=MemoryStorage())

    # Register routers
    dp.include_router(start.router)
    dp.include_router(packages.router)
    dp.include_router(profile.router)
    dp.include_router(referral.router)
    dp.include_router(support.router)
    dp.include_router(admin.router)

    logger.info("Bot polling started")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        logger.info("Bot stopped gracefully")


if __name__ == "__main__":
    asyncio.run(main())
