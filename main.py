import asyncio
import gc
import logging
import sys
import os
import time

# Ensure all prints and logs are flushed immediately to console/log files
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True)

import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties

from bot.config import BOT_TOKEN, DATABASE_URL
from bot import database as db_module
from bot.database import init_db, seed_packages, warm_cache
from bot.handlers import start, packages, profile, referral, admin, support, fallback

_LOCK_FILE_HANDLE = None


def _acquire_instance_lock() -> bool:
    """Prevent two polling instances of the same bot from conflicting on Telegram API."""
    global _LOCK_FILE_HANDLE
    try:
        import fcntl
    except ImportError:
        return True  # Windows local dev

    lock_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".bot.lock")
    try:
        fh = open(lock_path, "w")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        _LOCK_FILE_HANDLE = fh
        return True
    except (BlockingIOError, OSError):
        return False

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
            if k == "Content-Security-Policy" and request.path == "/go/pancakeswap":
                continue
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


async def handle_open_pancakeswap(request: web.Request):
    """Redirect mobile users directly into the installed Trust Wallet DApp browser on PancakeSwap."""
    target_encoded = "https%3A%2F%2Fpancakeswap.finance"
    universal_url = f"https://link.trustwallet.com/open_url?coin_id=60&url={target_encoded}"
    trust_url = f"trust://open_url?coin_id=60&url={target_encoded}"
    intent_url = (
        f"intent://link.trustwallet.com/open_url?coin_id=60&url={target_encoded}"
        "#Intent;scheme=https;package=com.wallet.crypto.trustapp;end"
    )
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Trust Wallet — PancakeSwap</title>
  <style>
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0b0e14; color: #f1f5f9; display: flex; align-items: center;
      justify-content: center; min-height: 100vh; padding: 20px; box-sizing: border-box;
    }}
    .card {{
      max-width: 400px; width: 100%; background: #151a24; border: 1px solid #263042;
      border-radius: 16px; padding: 24px; text-align: center;
    }}
    h1 {{ font-size: 18px; margin: 0 0 10px; }}
    p {{ font-size: 14px; color: #94a3b8; line-height: 1.5; margin: 0 0 18px; }}
    .btn {{
      display: block; width: 100%; padding: 14px 16px; border-radius: 12px;
      text-decoration: none; font-weight: 600; font-size: 15px; box-sizing: border-box;
      margin-bottom: 10px;
    }}
    .btn-primary {{ background: #3375bb; color: #ffffff; }}
    .btn-secondary {{ background: #1e2636; color: #cbd5e1; border: 1px solid #334155; }}
    .hint {{ font-size: 12px; color: #64748b; margin-top: 12px; margin-bottom: 0; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>🥞 Открытие PancakeSwap в Trust Wallet</h1>
    <p>Перенаправление в браузер Trust Wallet...</p>
    <a id="openBtn" class="btn btn-primary" href="{trust_url}">Открыть PancakeSwap в Trust Wallet</a>
    <a class="btn btn-secondary" href="{universal_url}">Запасная ссылка (Universal Link)</a>
    <p class="hint">Если открылся только кошелёк без сайта, нажмите <b>⋮ → Открыть в браузере</b> и затем кнопку выше.</p>
  </div>
  <script>
    (function () {{
      var trustUrl = "{trust_url}";
      var intentUrl = "{intent_url}";
      var isAndroid = /Android/i.test(navigator.userAgent || "");
      var btn = document.getElementById("openBtn");
      if (isAndroid) {{
        btn.href = intentUrl;
        window.location.replace(intentUrl);
      }} else {{
        btn.href = trustUrl;
        window.location.replace(trustUrl);
      }}
    }})();
  </script>
</body>
</html>"""
    return web.Response(
        text=html,
        content_type="text/html",
        charset="utf-8",
        headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
        },
    )


async def handle_catch_all(request: web.Request):
    """Silent blank 404 for any unknown path to reveal zero reconnaissance data."""
    return web.Response(status=404, text="", content_type="text/plain", headers=_SECURITY_HEADERS)


async def keep_alive_task():
    """Ping own external URL every 7 minutes to prevent Render free-tier from sleeping."""
    url = os.environ.get("RENDER_EXTERNAL_URL")
    if not url:
        return

    logger.info("Keep-alive task active for: %s", url)
    timeout = aiohttp.ClientTimeout(total=15)
    await asyncio.sleep(15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            await asyncio.sleep(420)
            try:
                async with session.get(url) as resp:
                    logger.info("Keep-alive ping OK (%d): %s", resp.status, url)
            except Exception as e:
                logger.warning("Keep-alive ping warning: %s", e)


async def memory_cleanup_task():
    """Periodic memory maintenance to keep RSS footprint minimal on shared hosting."""
    await asyncio.sleep(60)
    while True:
        await asyncio.sleep(900)
        try:
            now = time.monotonic()
            for ip in [k for k, v in _BLOCKED_IPS.items() if now >= v]:
                _BLOCKED_IPS.pop(ip, None)
            for ip in [k for k, ts in _IP_REQUESTS.items() if not ts or (now - ts[-1]) > 120]:
                _IP_REQUESTS.pop(ip, None)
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
    app.router.add_get('/go/pancakeswap', handle_open_pancakeswap)
    app.router.add_route('*', '/{tail:.*}', handle_catch_all)

    runner = web.AppRunner(app)
    await runner.setup()
    host = os.environ.get("IP", "0.0.0.0")
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, host, port)
    await site.start()
    logger.info("Web server started on %s:%d (armored with active WAF firewall)", host, port)
    return runner


async def _register_bot_commands(bot: Bot):
    """Register Telegram native menu commands asynchronously after startup."""
    try:
        from aiogram.types import BotCommand
        await bot.set_my_commands([
            BotCommand(command="start", description="🏛 Главное меню / Main Menu / Menu Principale"),
            BotCommand(command="tariffs", description="🪙 Монеты Рима / Roman Coins / Monete di Roma"),
            BotCommand(command="wallet", description="💳 Кошелёк выплат / Payout Wallet / Portafoglio"),
            BotCommand(command="referral", description="🤝 Партнёрская программа / Affiliate (+10%)"),
            BotCommand(command="profile", description="👤 Личный кабинет / Dashboard / Profilo"),
            BotCommand(command="help", description="ℹ️ Справка и FAQ / Help / Guida"),
            BotCommand(command="support", description="💬 Поддержка 24/7 / Support / Supporto"),
        ])
    except Exception as e:
        logger.warning("Could not set bot commands: %s", e)


async def main():
    if not _acquire_instance_lock():
        logger.warning("Another bot instance is already running (lock held). Exiting cleanly.")
        return

    logger.info("=== STARTING CRYPTO FARM TELEGRAM BOT ===")

    # 1. Start web server only in web-hosted environments (Render or Alwaysdata User Program Site)
    web_runner = None
    should_run_web = bool(
        os.environ.get("IP")
        or os.environ.get("RENDER")
        or os.environ.get("RENDER_EXTERNAL_URL")
        or os.environ.get("RUN_WEB_SERVER") == "1"
    )
    if should_run_web:
        try:
            web_runner = await start_web_server()
        except Exception as e:
            logger.warning("Web server notice: could not bind port (%s). Continuing bot polling...", e)

    # 2. Check and log environment variables
    has_token = bool(BOT_TOKEN and len(BOT_TOKEN) > 10)
    has_db = bool(DATABASE_URL and len(DATABASE_URL) > 10)
    logger.info("Config check: BOT_TOKEN present=%s, DATABASE_URL present=%s", has_token, has_db)

    if not has_token or not has_db:
        logger.critical("FATAL: Missing BOT_TOKEN or DATABASE_URL!")
        sys.exit(1)

    # 3. Initialize database with retry, connection pooling & schema indexes
    try:
        await init_db()
        await seed_packages()
        await warm_cache()
        logger.info("Database initialized, indexes verified, packages synced, and cache warmed successfully!")
    except Exception as e:
        logger.critical("Failed to initialize database: %s", e, exc_info=True)
        sys.exit(1)

    # 4. Create bot and dispatcher
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
    dp = Dispatcher(storage=MemoryStorage())

    # 5. Start background maintenance tasks
    if os.environ.get("RENDER_EXTERNAL_URL"):
        asyncio.create_task(keep_alive_task())
    asyncio.create_task(memory_cleanup_task())
    asyncio.create_task(_register_bot_commands(bot))

    # Register routers (admin.router first so administrative FSM states take precedence)
    dp.include_router(admin.router)
    dp.include_router(start.router)
    dp.include_router(packages.router)
    dp.include_router(profile.router)
    dp.include_router(referral.router)
    dp.include_router(support.router)
    dp.include_router(fallback.router)

    # Global error handler: prevent tracebacks from leaking and dismiss spinning buttons
    @dp.error()
    async def global_error_handler(event, exception=None):
        err = exception or getattr(event, "exception", None)
        update = getattr(event, "update", None)
        cb = getattr(update, "callback_query", None) if update else None
        if isinstance(err, TelegramBadRequest) and any(
            m in str(err).lower() for m in ("message is not modified", "query is too old")
        ):
            if cb:
                try:
                    await cb.answer()
                except Exception:
                    pass
            return True

        logger.error("Unhandled bot exception caught safely: %s", err, exc_info=True)
        if cb:
            try:
                await cb.answer("⚠️ Временная ошибка, попробуйте ещё раз", show_alert=False)
            except Exception:
                pass
        return True

    logger.info("Bot polling started! All systems operational.")
    try:
        while True:
            try:
                await dp.start_polling(
                    bot,
                    allowed_updates=dp.resolve_used_update_types(),
                    polling_timeout=25,
                    drop_pending_updates=False
                )
                break
            except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
                raise
            except Exception as poll_err:
                logger.error("Polling interrupted unexpectedly (%s). Reconnecting in 5s...", poll_err)
                await asyncio.sleep(5)
    finally:
        await bot.session.close()
        if web_runner is not None:
            try:
                await web_runner.cleanup()
            except Exception:
                pass
        if db_module.pool is not None:
            try:
                await db_module.pool.close()
            except Exception:
                pass
        logger.info("Bot stopped gracefully")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Process stopped.")
    except Exception as e:
        logger.critical("Fatal exception in __main__: %s", e, exc_info=True)
        sys.exit(1)
