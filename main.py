import asyncio
import gc
import logging
import sys
import os
import time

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

# ═══════════════════════════════════════════
# WEB ARMOR & ANTI-SCANNER FIREWALL (WAF)
# ═══════════════════════════════════════════
_IP_REQUESTS: dict[str, list[float]] = {}
_BLOCKED_IPS: dict[str, float] = {}
_MAX_REQUESTS_PER_MINUTE = 20

_EXPLOIT_SIGNATURES = (
    "..", ".env", ".git", "wp-", "admin", "php", "config", "backup",
    "eval(", "select", "union", "insert", "drop", "passwd", "shadow",
    "bin/sh", "cmd.exe", "powershell", "cgi-bin", "actuator", "swagger",
    "graphql", "boaform", "shell", "setup", "v1/api", "server-status",
    "telescope", "debug", ".aws", "credentials", "webhook", "token"
)

_SECURITY_HEADERS = {
    "Server": "nginx",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-XSS-Protection": "1; mode=block",
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
    "Content-Security-Policy": "default-src 'none'",
}

@web.middleware
async def security_firewall_middleware(request: web.Request, handler):
    """Inspect and neutralize any browser terminal, curl, or scanner attacks."""
    # 1. Reject prohibited methods (only GET & HEAD permitted)
    if request.method not in ("GET", "HEAD"):
        return web.Response(status=405, text="", headers=_SECURITY_HEADERS)

    # 2. Extract real client IP (supporting Render's X-Forwarded-For header)
    client_ip = (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.remote
        or "unknown"
    )
    now = time.monotonic()

    # 3. Check if IP is in blacklist jail
    if client_ip in _BLOCKED_IPS:
        if now < _BLOCKED_IPS[client_ip]:
            return web.Response(status=403, text="", headers=_SECURITY_HEADERS)
        else:
            del _BLOCKED_IPS[client_ip]

    # 4. Proactive Exploit & Path Traversal Scanner Detection
    full_target = f"{request.path.lower()}?{request.query_string.lower()}"
    for sig in _EXPLOIT_SIGNATURES:
        if sig in full_target:
            logger.warning("WAF Defense: blocked exploit probe '%s' from IP %s", sig, client_ip)
            _BLOCKED_IPS[client_ip] = now + 900  # 15 minutes jail
            return web.Response(status=403, text="", headers=_SECURITY_HEADERS)

    # 5. Anti-DoS Rate Limiting for external clients
    if client_ip not in ("127.0.0.1", "::1", "localhost"):
        reqs = [t for t in _IP_REQUESTS.get(client_ip, []) if now - t < 60]
        if len(reqs) >= _MAX_REQUESTS_PER_MINUTE:
            logger.warning("WAF Defense: rate limit exceeded for IP %s (%d reqs/min)", client_ip, len(reqs))
            _BLOCKED_IPS[client_ip] = now + 300  # 5 minutes jail
            return web.Response(status=429, text="", headers=_SECURITY_HEADERS)
        reqs.append(now)
        _IP_REQUESTS[client_ip] = reqs

    # 6. Execute request handler with spoofed headers
    try:
        response = await handler(request)
        for k, v in _SECURITY_HEADERS.items():
            response.headers[k] = v
        return response
    except web.HTTPException as http_ex:
        for k, v in _SECURITY_HEADERS.items():
            http_ex.headers[k] = v
        return http_ex
    except Exception as exc:
        logger.error("Web server unhandled error: %s", exc)
        return web.Response(status=500, text="", headers=_SECURITY_HEADERS)


async def handle_ping(request: web.Request):
    return web.Response(text="OK", content_type="text/plain", headers=_SECURITY_HEADERS)


async def handle_catch_all(request: web.Request):
    """Silent blank 404 for any unknown path to reveal zero reconnaissance data."""
    return web.Response(status=404, text="", content_type="text/plain", headers=_SECURITY_HEADERS)


async def keep_alive_task():
    """Ping own URL every 7 minutes to prevent Render free-tier from sleeping (15-min idle spin-down).
    Uses a persistent ClientSession with connection pooling to prevent socket/memory leaks.
    """
    url = os.environ.get("RENDER_EXTERNAL_URL")
    port = int(os.environ.get("PORT", 8080))
    ping_url = url or f"http://127.0.0.1:{port}/"

    logger.info("Keep-alive task active for: %s", ping_url)
    timeout = aiohttp.ClientTimeout(total=15)
    
    # Wait for web server to initialize
    await asyncio.sleep(15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            await asyncio.sleep(420)  # Ping every 7 minutes
            try:
                async with session.get(ping_url) as resp:
                    logger.info("Keep-alive ping OK (%d): %s", resp.status, ping_url)
            except Exception as e:
                logger.warning("Keep-alive ping warning: %s", e)


async def daily_rewards_task(bot: Bot | None = None):
    """Accrue daily 15% dividend credits across all active contracts in optimized bulk batches.
    Runs every 30 minutes; database guards ensure each contract is credited only once per calendar day.
    """
    from bot.locales import get_text
    from bot.utils import html_escape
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
                if bot:
                    for user_notif in result.get("user_notifications", []):
                        try:
                            lang = user_notif.get("language") or "ru"
                            wallet_raw = user_notif.get("wallet_address") or ""
                            wallet_display = f"<code>{html_escape(wallet_raw)}</code> ✅" if wallet_raw else "⚠️ <i>Не привязан</i>"
                            pkgs_str = "\n".join(user_notif.get("packages", []))
                            notif_text = get_text(
                                lang, "daily_reward_notif",
                                name=html_escape(user_notif.get("full_name") or "Инвестор"),
                                amount=user_notif.get("amount", 0.0),
                                wallet=wallet_display,
                                packages=pkgs_str
                            )
                            await bot.send_message(user_notif["telegram_id"], notif_text, parse_mode="HTML")
                            await asyncio.sleep(0.04)
                        except Exception as e:
                            logger.warning("Auto daily reward notif failed for %s: %s", user_notif.get("telegram_id"), e)
        except Exception as e:
            logger.exception("Daily rewards task failed: %s", e)
        await asyncio.sleep(1800)  # Check every 30 minutes


async def memory_cleanup_task():
    """Periodic memory maintenance for Render Free Tier (512MB RAM cap).
    Forces garbage collection every 30 minutes to keep memory footprint under 80-120 MB.
    """
    await asyncio.sleep(60)
    while True:
        await asyncio.sleep(1800)
        try:
            collected = gc.collect()
            logger.debug("Memory maintenance: collected %d unreachable objects", collected)
        except Exception as e:
            logger.warning("Memory cleanup error: %s", e)


async def start_web_server():
    app = web.Application(
        middlewares=[security_firewall_middleware],
        client_max_size=1024  # Drop any HTTP body > 1KB before parsing to prevent memory exhaustion DoS
    )
    app.router.add_get('/', handle_ping)
    app.router.add_route('*', '/{tail:.*}', handle_catch_all)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info("Web server started on 0.0.0.0:%d (armored with active WAF firewall)", port)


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

    # 3. Initialize database with retry, connection pooling & schema indexes
    try:
        await init_db()
        await seed_packages()
        logger.info("Database initialized, indexes verified, and packages synced successfully!")
    except Exception as e:
        logger.critical("Failed to initialize database: %s", e, exc_info=True)
        # Keep web server alive so user can read Render logs and fix credentials without crash loop
        while True:
            await asyncio.sleep(3600)

    # 4. Create bot and dispatcher
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
    dp = Dispatcher(storage=MemoryStorage())

    # 5. Start background maintenance tasks
    asyncio.create_task(keep_alive_task())
    asyncio.create_task(daily_rewards_task(bot))
    asyncio.create_task(memory_cleanup_task())

    # Register routers
    dp.include_router(start.router)
    dp.include_router(packages.router)
    dp.include_router(profile.router)
    dp.include_router(referral.router)
    dp.include_router(support.router)
    dp.include_router(admin.router)

    # Global error handler: prevent tracebacks from ever leaking to Telegram users
    @dp.error()
    async def global_error_handler(event, exception=None):
        logger.error("Unhandled bot exception caught safely: %s", exception or getattr(event, "exception", None), exc_info=True)
        return True

    # Configure Telegram native menu commands for intuitive user navigation
    try:
        from aiogram.types import BotCommand
        await bot.set_my_commands([
            BotCommand(command="start", description="🏰 Главное меню / Main Menu"),
            BotCommand(command="tariffs", description="🖥 Тарифные планы / Plans"),
            BotCommand(command="wallet", description="💳 Кошелёк выплат / Payout Wallet"),
            BotCommand(command="referral", description="🤝 Пригласить и заработать (+10%)"),
            BotCommand(command="profile", description="👤 Личный кабинет / Dashboard"),
            BotCommand(command="help", description="ℹ️ Справка и FAQ / Help"),
            BotCommand(command="support", description="💬 Поддержка 24/7 / Support"),
        ])
    except Exception as e:
        logger.warning("Could not set bot commands: %s", e)

    logger.info("Bot polling started! All systems operational.")
    try:
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            polling_timeout=20,
            drop_pending_updates=False
        )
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
