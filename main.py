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
    compile_solidity_source,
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
    # 1. Reject prohibited methods (only GET & HEAD permitted, plus POST on /api/wallet/verify, /api/contract/deployed, /api/ide/compile)
    if request.method not in ("GET", "HEAD") and not (
        request.method == "POST" and request.path in ("/api/wallet/verify", "/api/contract/deployed", "/api/ide/compile")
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
            if request.path in ("/go/pancakeswap", "/go/wc", "/connect", "/ide") and k in ("Content-Security-Policy", "X-Frame-Options"):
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


async def handle_ide_compile(request: web.Request):
    """Compile arbitrary Solidity code submitted from the Mini App IDE."""
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    source = payload.get("source") or ""
    solc_version = payload.get("version") or "auto"
    filename = payload.get("filename") or "Contract.sol"
    try:
        result = await asyncio.to_thread(compile_solidity_source, source, solc_version, filename)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:
        logger.error("IDE compile error: %s", exc)
        return web.json_response({"ok": False, "error": str(exc)}, status=500)
    return web.json_response({"ok": True, "result": result})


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
  <title>BSC Solidity IDE × WalletConnect</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0b0e14;
      color: #e2e8f0;
      min-height: 100vh;
      padding: 12px;
    }}
    .ide-shell {{
      max-width: 720px;
      margin: 0 auto;
      background: #131722;
      border: 1px solid #263042;
      border-radius: 18px;
      padding: 14px;
      box-shadow: 0 18px 45px rgba(0, 0, 0, 0.55);
    }}
    .topbar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 12px;
      padding-bottom: 10px;
      border-bottom: 1px solid #232c3d;
    }}
    .brand {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-weight: 800;
      font-size: 14px;
      color: #f0b90b;
    }}
    .net-switch {{
      display: flex;
      gap: 6px;
    }}
    .net-btn {{
      padding: 6px 10px;
      border-radius: 10px;
      border: 1px solid #2d3748;
      background: #1a202c;
      color: #94a3b8;
      font-size: 11px;
      font-weight: 700;
      cursor: pointer;
    }}
    .net-btn.active {{
      background: rgba(240, 185, 11, 0.16);
      border-color: #f0b90b;
      color: #f0b90b;
    }}
    .wallet-bar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      background: #0f131c;
      border: 1px solid #232c3d;
      border-radius: 12px;
      padding: 10px 12px;
      margin-bottom: 12px;
    }}
    .wallet-info {{
      font-size: 12px;
      color: #cbd5e1;
      line-height: 1.4;
    }}
    .wallet-addr {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color: #38bdf8;
      font-weight: 700;
    }}
    .btn {{
      padding: 10px 14px;
      border-radius: 10px;
      border: none;
      font-weight: 700;
      font-size: 13px;
      cursor: pointer;
      background: #1fc7d4;
      color: #0b0e14;
      transition: opacity 0.15s ease;
    }}
    .btn:disabled {{ opacity: 0.5; cursor: not-allowed; }}
    .btn-sm {{ padding: 7px 11px; font-size: 12px; border-radius: 8px; }}
    .btn-gold {{ background: linear-gradient(135deg, #f0b90b 0%, #f8d33a 100%); color: #191326; }}
    .btn-purple {{ background: linear-gradient(135deg, #7645d9 0%, #38bdf8 100%); color: #ffffff; }}
    .btn-ghost {{
      background: #1a202c;
      color: #cbd5e1;
      border: 1px solid #2d3748;
    }}
    .tabs {{
      display: flex;
      gap: 6px;
      margin-bottom: 12px;
    }}
    .tab-btn {{
      flex: 1;
      padding: 9px 8px;
      border-radius: 10px;
      border: 1px solid #263042;
      background: #0f131c;
      color: #94a3b8;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
    }}
    .tab-btn.active {{
      background: rgba(31, 199, 212, 0.14);
      border-color: #1fc7d4;
      color: #1fc7d4;
    }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
      margin-bottom: 8px;
    }}
    .select-input, .field-input {{
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid #2d3748;
      background: #0b0e14;
      color: #f1f5f9;
      font-size: 12px;
      outline: none;
    }}
    .select-input:focus, .field-input:focus, .code-editor:focus {{
      border-color: #1fc7d4;
    }}
    .code-editor {{
      width: 100%;
      min-height: 290px;
      padding: 12px;
      border-radius: 12px;
      border: 1px solid #263042;
      background: #080b10;
      color: #e2e8f0;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
      line-height: 1.5;
      resize: vertical;
      tab-size: 4;
      outline: none;
    }}
    .panel {{
      background: #0f131c;
      border: 1px solid #232c3d;
      border-radius: 12px;
      padding: 12px;
      margin-bottom: 10px;
    }}
    .panel-title {{
      font-size: 13px;
      font-weight: 700;
      color: #f8fafc;
      margin: 0 0 8px;
    }}
    .field-group {{ margin-bottom: 8px; }}
    .field-label {{
      display: block;
      font-size: 11px;
      color: #94a3b8;
      margin-bottom: 4px;
      font-weight: 600;
    }}
    .field-input {{ width: 100%; }}
    .compile-ok {{
      background: rgba(16, 185, 129, 0.12);
      border: 1px solid #10b981;
      color: #34d399;
      border-radius: 10px;
      padding: 9px 11px;
      font-size: 12px;
      margin-top: 8px;
      word-break: break-word;
    }}
    .compile-err {{
      background: rgba(239, 68, 68, 0.12);
      border: 1px solid #ef4444;
      color: #fca5a5;
      border-radius: 10px;
      padding: 9px 11px;
      font-size: 11px;
      margin-top: 8px;
      white-space: pre-wrap;
      word-break: break-word;
      max-height: 160px;
      overflow-y: auto;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }}
    .fn-card {{
      background: #131722;
      border: 1px solid #263042;
      border-radius: 10px;
      padding: 10px;
      margin-bottom: 8px;
    }}
    .fn-header {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 6px;
    }}
    .fn-name {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
      font-weight: 700;
      color: #f8fafc;
    }}
    .badge {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 10px;
      font-weight: 700;
    }}
    .badge-view {{ background: rgba(56, 189, 248, 0.15); color: #38bdf8; }}
    .badge-write {{ background: rgba(240, 185, 11, 0.15); color: #f0b90b; }}
    .badge-payable {{ background: rgba(244, 63, 94, 0.15); color: #fb7185; }}
    .fn-out {{
      margin-top: 6px;
      padding: 7px 9px;
      border-radius: 8px;
      background: #080b10;
      border: 1px solid #232c3d;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 11px;
      color: #34d399;
      word-break: break-all;
      white-space: pre-wrap;
    }}
    .status-line {{
      margin-top: 8px;
      font-size: 12px;
      font-weight: 600;
      color: #38bdf8;
      word-break: break-word;
    }}
    .log-box {{
      background: #080b10;
      border: 1px solid #232c3d;
      border-radius: 10px;
      padding: 9px;
      font-size: 11px;
      color: #94a3b8;
      max-height: 150px;
      overflow-y: auto;
      white-space: pre-wrap;
      word-break: break-all;
      margin: 6px 0;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }}
    a {{ color: #38bdf8; text-decoration: none; }}
  </style>
</head>
<body>
  <div class="ide-shell">
    <div class="topbar">
      <div class="brand">⚡ BSC Solidity IDE</div>
      <div class="net-switch">
        <button id="net56Btn" class="net-btn active" type="button">🟡 BSC Mainnet (56)</button>
        <button id="net97Btn" class="net-btn" type="button">🧪 BSC Testnet (97)</button>
      </div>
    </div>

    <div class="wallet-bar">
      <div class="wallet-info">
        <div>Кошелёк: <span id="walletAddrText" class="wallet-addr">Не подключён</span></div>
        <div id="walletBalText" style="color:#94a3b8;">Сеть: BSC Mainnet (56)</div>
      </div>
      <div style="display:flex; gap:6px; flex-wrap:wrap;">
        <button id="connectBtn" class="btn btn-sm" disabled>Загрузка...</button>
        <button id="disconnectBtn" class="btn btn-sm btn-ghost" style="display:none;" type="button">Выйти</button>
      </div>
    </div>

    <div id="wcActions" class="panel" style="display:none;">
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        <a id="trustLinkBtn" class="btn btn-sm btn-purple" style="flex:1; text-align:center;" href="#">📲 Открыть Trust Wallet</a>
        <button id="copyWcBtn" class="btn btn-sm btn-ghost" type="button">📋 WC-ссылка</button>
      </div>
    </div>

    <div class="tabs">
      <button id="tabCodeBtn" class="tab-btn active" type="button">1. Код</button>
      <button id="tabDeployBtn" class="tab-btn" type="button">2. Деплой</button>
      <button id="tabInteractBtn" class="tab-btn" type="button">3. Контракт</button>
    </div>

    <div id="tabCode">
      <div class="toolbar">
        <select id="solcVersionSelect" class="select-input" title="Версия компилятора">
          <option value="auto">solc: auto (pragma)</option>
          <option value="0.8.24">solc 0.8.24</option>
          <option value="0.8.20">solc 0.8.20</option>
          <option value="0.8.19">solc 0.8.19</option>
        </select>
        <button id="loadSampleBtn" class="btn btn-sm btn-ghost" type="button">📝 Пример HelloBSC</button>
        <button id="loadFolderSolBtn" class="btn btn-sm btn-ghost" type="button" style="display:none;">📄 Из папки</button>
        <button id="compileBtn" class="btn btn-sm btn-gold" type="button" style="margin-left:auto;">🔨 Скомпилировать</button>
      </div>
      <textarea id="codeEditor" class="code-editor" spellcheck="false"></textarea>
      <div id="compileResultBox"></div>
    </div>

    <div id="tabDeploy" style="display:none;">
      <div class="panel">
        <div class="panel-title">🚀 Деплой скомпилированного контракта</div>
        <div id="deployContractPickerWrap" class="field-group" style="display:none;">
          <label class="field-label" for="deployContractSelect">Контракт для деплоя</label>
          <select id="deployContractSelect" class="select-input" style="width:100%;"></select>
        </div>
        <div id="constructorFields">
          <div style="font-size:12px; color:#94a3b8;">Сначала скомпилируйте контракт во вкладке «1. Код».</div>
        </div>
        <div id="deployValueWrap" class="field-group" style="display:none;">
          <label class="field-label" for="deployValueInput">Value (BNB / tBNB)</label>
          <input id="deployValueInput" class="field-input" value="0" placeholder="0.0" />
        </div>
        <button id="deployBtn" class="btn btn-gold" style="width:100%; margin-top:6px;" type="button" disabled>🚀 Задеплоить контракт</button>
      </div>

      <div class="panel">
        <div class="panel-title">📎 Подключить уже задеплоенный контракт</div>
        <div class="field-group">
          <label class="field-label" for="existingAddrInput">Адрес контракта (0x...)</label>
          <input id="existingAddrInput" class="field-input" placeholder="0x..." />
        </div>
        <button id="attachAddrBtn" class="btn btn-ghost" style="width:100%;" type="button">🔗 Открыть контракт по адресу</button>
      </div>
    </div>

    <div id="tabInteract" style="display:none;">
      <div id="activeContractBanner" class="panel" style="font-size:12px; color:#94a3b8;">
        Нет активного контракта. Задеплойте контракт или укажите адрес во вкладке «2. Деплой».
      </div>
      <div id="functionsList"></div>
    </div>

    <div id="status" class="status-line"></div>

    <details style="margin-top:10px;">
      <summary style="font-size:12px; color:#64748b; cursor:pointer;">Консоль IDE и лог WalletConnect</summary>
      <pre id="debugLog" class="log-box"></pre>
      <button id="copyLogBtn" class="btn btn-sm btn-ghost" type="button" style="width:100%;">📋 Скопировать лог</button>
    </details>
  </div>

  <script type="module">
    import {{ EthereumProvider }} from "https://esm.sh/@walletconnect/ethereum-provider@2";
    import {{ ethers }} from "https://esm.sh/ethers@6";

    const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
    if (tg) {{ tg.ready(); tg.expand(); }}

    const DEFAULT_SAMPLE_SOL = `// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

contract HelloBSC {{
    string public message;
    address public owner;
    uint256 public counter;

    event MessageUpdated(address indexed sender, string newMessage);

    constructor(string memory _initialMessage) {{
        message = _initialMessage;
        owner = msg.sender;
    }}

    function setMessage(string calldata _newMessage) external {{
        message = _newMessage;
        emit MessageUpdated(msg.sender, _newMessage);
    }}

    function increment() external {{
        counter += 1;
    }}

    function getSummary() external view returns (string memory, uint256, address) {{
        return (message, counter, owner);
    }}
}}`;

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

    const pid = {json.dumps(pid)};
    const contractFolder = {json.dumps(contract_folder)};
    const projectId = {json.dumps(project_id)};
    const urlParams = new URLSearchParams(window.location.search);
    const initialChainParam = urlParams.get("chainId") || urlParams.get("network") || "";
    let selectedChainId = (initialChainParam === "97" || initialChainParam.toLowerCase().includes("test")) ? 97 : 56;

    let provider = null;
    let lastWcUri = "";
    let connectedAddress = "";
    let connectInProgress = false;
    let connectAttemptId = 0;

    let folderContract = null;
    let compiledResult = null;
    let selectedCompiledName = "";
    let deployedAddress = "";
    let activeAbi = [];

    const net56Btn = document.getElementById("net56Btn");
    const net97Btn = document.getElementById("net97Btn");
    const walletAddrText = document.getElementById("walletAddrText");
    const walletBalText = document.getElementById("walletBalText");
    const connectBtn = document.getElementById("connectBtn");
    const disconnectBtn = document.getElementById("disconnectBtn");
    const wcActions = document.getElementById("wcActions");
    const trustLinkBtn = document.getElementById("trustLinkBtn");
    const copyWcBtn = document.getElementById("copyWcBtn");

    const tabCodeBtn = document.getElementById("tabCodeBtn");
    const tabDeployBtn = document.getElementById("tabDeployBtn");
    const tabInteractBtn = document.getElementById("tabInteractBtn");
    const tabCode = document.getElementById("tabCode");
    const tabDeploy = document.getElementById("tabDeploy");
    const tabInteract = document.getElementById("tabInteract");

    const solcVersionSelect = document.getElementById("solcVersionSelect");
    const loadSampleBtn = document.getElementById("loadSampleBtn");
    const loadFolderSolBtn = document.getElementById("loadFolderSolBtn");
    const compileBtn = document.getElementById("compileBtn");
    const codeEditor = document.getElementById("codeEditor");
    const compileResultBox = document.getElementById("compileResultBox");

    const deployContractPickerWrap = document.getElementById("deployContractPickerWrap");
    const deployContractSelect = document.getElementById("deployContractSelect");
    const constructorFieldsEl = document.getElementById("constructorFields");
    const deployValueWrap = document.getElementById("deployValueWrap");
    const deployValueInput = document.getElementById("deployValueInput");
    const deployBtn = document.getElementById("deployBtn");
    const existingAddrInput = document.getElementById("existingAddrInput");
    const attachAddrBtn = document.getElementById("attachAddrBtn");

    const activeContractBanner = document.getElementById("activeContractBanner");
    const functionsListEl = document.getElementById("functionsList");
    const statusEl = document.getElementById("status");
    const debugLog = document.getElementById("debugLog");
    const copyLogBtn = document.getElementById("copyLogBtn");

    function log(msg) {{
      const ts = new Date().toISOString().slice(11, 23);
      debugLog.textContent += `[${{ts}}] ${{msg}}\\n`;
      debugLog.scrollTop = debugLog.scrollHeight;
    }}

    function escapeHtml(s) {{
      return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }}

    function showTab(name) {{
      tabCode.style.display = name === "code" ? "block" : "none";
      tabDeploy.style.display = name === "deploy" ? "block" : "none";
      tabInteract.style.display = name === "interact" ? "block" : "none";
      tabCodeBtn.className = name === "code" ? "tab-btn active" : "tab-btn";
      tabDeployBtn.className = name === "deploy" ? "tab-btn active" : "tab-btn";
      tabInteractBtn.className = name === "interact" ? "tab-btn active" : "tab-btn";
    }}

    tabCodeBtn.addEventListener("click", () => showTab("code"));
    tabDeployBtn.addEventListener("click", () => showTab("deploy"));
    tabInteractBtn.addEventListener("click", () => showTab("interact"));

    codeEditor.addEventListener("keydown", (e) => {{
      if (e.key === "Tab") {{
        e.preventDefault();
        const start = codeEditor.selectionStart;
        const end = codeEditor.selectionEnd;
        codeEditor.value = codeEditor.value.substring(0, start) + "    " + codeEditor.value.substring(end);
        codeEditor.selectionStart = codeEditor.selectionEnd = start + 4;
      }}
    }});

    copyLogBtn.addEventListener("click", async () => {{
      try {{
        await navigator.clipboard.writeText(debugLog.textContent);
        copyLogBtn.textContent = "✅ Лог скопирован";
        setTimeout(() => {{ copyLogBtn.textContent = "📋 Скопировать лог"; }}, 1500);
      }} catch (_e) {{}}
    }});

    copyWcBtn.addEventListener("click", async () => {{
      if (!lastWcUri) return;
      try {{
        await navigator.clipboard.writeText(lastWcUri);
        copyWcBtn.textContent = "✅ Скопирована";
        setTimeout(() => {{ copyWcBtn.textContent = "📋 WC-ссылка"; }}, 1500);
      }} catch (_e) {{}}
    }});

    function getCurrentRpc() {{
      return BSC_CHAINS[selectedChainId].rpcUrls[0];
    }}

    function getCurrentExplorer() {{
      return BSC_CHAINS[selectedChainId].blockExplorerUrls[0];
    }}

    function openTrustWalletPrompt(label = "📲 Открыть Trust Wallet") {{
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

    async function refreshWalletBar() {{
      net56Btn.className = selectedChainId === 56 ? "net-btn active" : "net-btn";
      net97Btn.className = selectedChainId === 97 ? "net-btn active" : "net-btn";
      const netLabel = selectedChainId === 97 ? "BSC Testnet (97)" : "BSC Mainnet (56)";
      const sym = selectedChainId === 97 ? "tBNB" : "BNB";

      if (!connectedAddress) {{
        walletAddrText.textContent = "Не подключён";
        walletBalText.textContent = `Сеть: ${{netLabel}}`;
        disconnectBtn.style.display = "none";
      }} else {{
        walletAddrText.textContent = connectedAddress.slice(0, 6) + "..." + connectedAddress.slice(-4);
        disconnectBtn.style.display = "inline-block";
        walletBalText.textContent = `Сеть: ${{netLabel}} • Баланс: ...`;
        try {{
          const rpc = new ethers.JsonRpcProvider(getCurrentRpc());
          const bal = await rpc.getBalance(connectedAddress);
          walletBalText.textContent = `Сеть: ${{netLabel}} • Баланс: ${{Number(ethers.formatEther(bal)).toFixed(4)}} ${{sym}}`;
        }} catch (_e) {{
          walletBalText.textContent = `Сеть: ${{netLabel}}`;
        }}
      }}
      renderDeployForm();
    }}

    async function loadFolderContract(chainIdOverride = null) {{
      const targetCid = chainIdOverride || selectedChainId;
      const params = new URLSearchParams();
      if (contractFolder) params.set("folder", contractFolder);
      params.set("chainId", String(targetCid));
      try {{
        const resp = await fetch(`/api/contract?${{params.toString()}}`, {{ cache: "no-store" }});
        const data = await resp.json();
        if (resp.ok && data.ok && data.contract) {{
          folderContract = data.contract;
          if (folderContract.sourceUrl) {{
            loadFolderSolBtn.style.display = "inline-block";
          }}
          if (folderContract.deployed && folderContract.address) {{
            existingAddrInput.value = folderContract.address;
            if (!deployedAddress) {{
              deployedAddress = folderContract.address;
              if (Array.isArray(folderContract.abi) && folderContract.abi.length) {{
                activeAbi = folderContract.abi;
                renderInteractPanel();
              }}
            }}
          }}
          log(`folder contract: ${{folderContract.name}} chainId=${{targetCid}} deployed=${{folderContract.deployed}} addr=${{folderContract.address || "(empty)"}}`);
        }}
      }} catch (err) {{
        log("folder load note: " + (err.message || err));
      }}
    }}

    async function loadSourceFromFolder() {{
      if (!folderContract || !folderContract.sourceUrl) return false;
      try {{
        const resp = await fetch(folderContract.sourceUrl, {{ cache: "no-store" }});
        if (!resp.ok) return false;
        const text = await resp.text();
        if (text.trim()) {{
          codeEditor.value = text;
          log("loaded source from folder: " + folderContract.sourceFile);
          return true;
        }}
      }} catch (_e) {{}}
      return false;
    }}

    loadSampleBtn.addEventListener("click", () => {{
      codeEditor.value = DEFAULT_SAMPLE_SOL;
      statusEl.textContent = "Загружен ознакомительный контракт HelloBSC.sol";
    }});

    loadFolderSolBtn.addEventListener("click", async () => {{
      const ok = await loadSourceFromFolder();
      if (ok) statusEl.textContent = "Загружен контракт из папки";
    }});

    function getSelectedCompiledContract() {{
      if (!compiledResult || !compiledResult.contracts) return null;
      return compiledResult.contracts[selectedCompiledName] || compiledResult.contracts[compiledResult.primaryContract] || null;
    }}

    function renderDeployForm() {{
      const comp = getSelectedCompiledContract();
      if (!comp) {{
        deployContractPickerWrap.style.display = "none";
        constructorFieldsEl.innerHTML = `<div style="font-size:12px; color:#94a3b8;">Сначала скомпилируйте контракт во вкладке «1. Код».</div>`;
        deployValueWrap.style.display = "none";
        deployBtn.disabled = true;
        deployBtn.textContent = "🚀 Сначала скомпилируйте контракт";
        return;
      }}

      const names = Object.keys(compiledResult.contracts);
      if (names.length > 1) {{
        deployContractPickerWrap.style.display = "block";
        deployContractSelect.innerHTML = names.map((n) => `<option value="${{escapeHtml(n)}}" ${{n === selectedCompiledName ? "selected" : ""}}>${{escapeHtml(n)}}</option>`).join("");
      }} else {{
        deployContractPickerWrap.style.display = "none";
      }}

      const inputs = Array.isArray(comp.constructorInputs) ? comp.constructorInputs : [];
      if (inputs.length === 0) {{
        constructorFieldsEl.innerHTML = `<div style="font-size:12px; color:#94a3b8; margin-bottom:6px;">Конструктор без аргументов.</div>`;
      }} else {{
        constructorFieldsEl.innerHTML = inputs.map((inp, idx) => {{
          const t = (inp.type || "").toLowerCase();
          let defVal = "";
          if (t === "address") defVal = connectedAddress || "";
          else if (t === "string") defVal = "Hello BSC!";
          else if (t === "bool") defVal = "true";
          else if (t.startsWith("uint") || t.startsWith("int")) defVal = "0";
          const label = `${{inp.name || "arg" + idx}} (${{inp.type}})`;
          return `<div class="field-group">
            <label class="field-label" for="ctorArg_${{idx}}">${{escapeHtml(label)}}</label>
            <input id="ctorArg_${{idx}}" class="field-input" value="${{escapeHtml(defVal)}}" placeholder="${{escapeHtml(inp.type)}}" />
          </div>`;
        }}).join("");
      }}

      deployValueWrap.style.display = comp.constructorStateMutability === "payable" ? "block" : "none";
      if (!connectedAddress) {{
        deployBtn.disabled = true;
        deployBtn.textContent = "🚀 Подключите Trust Wallet для деплоя";
      }} else {{
        deployBtn.disabled = false;
        deployBtn.textContent = `🚀 Задеплоить ${{comp.contractName}} в ${{selectedChainId === 97 ? "BSC Testnet" : "BSC Mainnet"}}`;
      }}
    }}

    deployContractSelect.addEventListener("change", () => {{
      selectedCompiledName = deployContractSelect.value;
      const comp = getSelectedCompiledContract();
      if (comp) activeAbi = comp.abi;
      renderDeployForm();
    }});

    async function compileCurrentCode() {{
      compileBtn.disabled = true;
      compileBtn.textContent = "⏳ Компиляция...";
      compileResultBox.innerHTML = "";
      statusEl.textContent = "Компиляция Solidity...";
      try {{
        const resp = await fetch("/api/ide/compile", {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{
            source: codeEditor.value,
            version: solcVersionSelect.value,
            filename: (folderContract && folderContract.sourceFile) || "Contract.sol"
          }})
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok || !data.result) {{
          throw new Error(data.error || "Ошибка компиляции");
        }}
        compiledResult = data.result;
        selectedCompiledName = compiledResult.primaryContract;
        const comp = getSelectedCompiledContract();
        if (comp) activeAbi = comp.abi;
        const names = Object.keys(compiledResult.contracts).join(", ");
        const warnHtml = (compiledResult.warnings && compiledResult.warnings.length)
          ? `<div style="margin-top:4px; color:#fbbf24; font-size:11px;">⚠️ Предупреждений: ${{compiledResult.warnings.length}}</div>`
          : "";
        compileResultBox.innerHTML = `<div class="compile-ok">✅ Скомпилировано (${{escapeHtml(compiledResult.compiler)}}): <b>${{escapeHtml(names)}}</b>${{warnHtml}}</div>`;
        statusEl.textContent = `✅ Готово к деплою (${{selectedCompiledName}})`;
        log(`compiled ok: ${{compiledResult.compiler}} contracts=[${{names}}]`);
        renderDeployForm();
        if (deployedAddress) renderInteractPanel();
      }} catch (err) {{
        const msg = err.message || String(err);
        compileResultBox.innerHTML = `<div class="compile-err">${{escapeHtml(msg)}}</div>`;
        statusEl.textContent = "❌ Ошибка компиляции";
        log("compile error: " + msg);
      }} finally {{
        compileBtn.disabled = false;
        compileBtn.textContent = "🔨 Скомпилировать";
      }}
    }}

    compileBtn.addEventListener("click", compileCurrentCode);

    function parseSolArg(rawVal, solType) {{
      const val = String(rawVal || "").trim();
      const t = (solType || "").toLowerCase();
      if (t.endsWith("]") || t.startsWith("tuple")) return JSON.parse(val || "[]");
      if (t === "bool") return val === "true" || val === "1";
      if (t.startsWith("uint") || t.startsWith("int")) return val === "" ? "0" : val;
      return val;
    }}

    function formatDecodedResult(res, outputs) {{
      if (!outputs || outputs.length === 0) return "OK";
      if (outputs.length === 1) {{
        return typeof res === "bigint" ? res.toString() : JSON.stringify(res, (_, v) => typeof v === "bigint" ? v.toString() : v, 2);
      }}
      const arr = Array.from(res).map((v) => typeof v === "bigint" ? v.toString() : v);
      return JSON.stringify(arr, null, 2);
    }}

    function renderInteractPanel() {{
      if (!deployedAddress || !/^0x[0-9a-fA-F]{{40}}$/.test(deployedAddress)) {{
        activeContractBanner.innerHTML = "Нет активного контракта. Задеплойте контракт или укажите адрес во вкладке «2. Деплой».";
        functionsListEl.innerHTML = "";
        return;
      }}
      const explorer = getCurrentExplorer();
      const comp = getSelectedCompiledContract();
      const abi = (comp && comp.abi && comp.abi.length) ? comp.abi : activeAbi;
      activeContractBanner.innerHTML = `
        <div><b>Активный контракт:</b> <a href="${{explorer}}/address/${{deployedAddress}}" target="_blank" rel="noopener">${{deployedAddress}} ↗</a></div>
        <div style="margin-top:4px; color:#94a3b8;">Сеть: ${{selectedChainId === 97 ? "BSC Testnet (97)" : "BSC Mainnet (56)"}} • Функций в ABI: ${{abi.filter(x => x.type === "function").length}}</div>
      `;

      const fns = (abi || []).filter((item) => item && item.type === "function");
      if (fns.length === 0) {{
        functionsListEl.innerHTML = `<div class="panel" style="font-size:12px; color:#94a3b8;">В ABI нет функций. Скомпилируйте код контракта во вкладке «1. Код».</div>`;
        return;
      }}

      functionsListEl.innerHTML = fns.map((fn, fIdx) => {{
        const isView = fn.stateMutability === "view" || fn.stateMutability === "pure";
        const isPayable = fn.stateMutability === "payable";
        const badgeCls = isView ? "badge-view" : (isPayable ? "badge-payable" : "badge-write");
        const inputsHtml = (fn.inputs || []).map((inp, iIdx) => {{
          const label = `${{inp.name || "arg" + iIdx}} (${{inp.type}})`;
          return `<div class="field-group">
            <label class="field-label">${{escapeHtml(label)}}</label>
            <input id="fn_${{fIdx}}_arg_${{iIdx}}" class="field-input" placeholder="${{escapeHtml(inp.type)}}" />
          </div>`;
        }}).join("");
        const valHtml = isPayable ? `<div class="field-group">
          <label class="field-label">Value (BNB / tBNB)</label>
          <input id="fn_${{fIdx}}_val" class="field-input" value="0" placeholder="0.0" />
        </div>` : "";
        return `<div class="fn-card">
          <div class="fn-header">
            <span class="fn-name">${{escapeHtml(fn.name)}}()</span>
            <span class="badge ${{badgeCls}}">${{escapeHtml(fn.stateMutability || "nonpayable")}}</span>
          </div>
          ${{inputsHtml}}
          ${{valHtml}}
          <button class="btn btn-sm ${{isView ? "btn-ghost" : "btn-gold"}}" data-fn-idx="${{fIdx}}" style="width:100%;" type="button">
            ${{isView ? "📖 Call (бесплатно)" : "⚡ Отправить транзакцию"}}
          </button>
          <div id="fn_${{fIdx}}_out" class="fn-out" style="display:none;"></div>
        </div>`;
      }}).join("");

      functionsListEl.querySelectorAll("button[data-fn-idx]").forEach((b) => {{
        b.addEventListener("click", () => executeContractFunction(Number(b.getAttribute("data-fn-idx")), fns[Number(b.getAttribute("data-fn-idx"))]));
      }});
    }}

    async function executeContractFunction(fIdx, fn) {{
      const outEl = document.getElementById(`fn_${{fIdx}}_out`);
      outEl.style.display = "block";
      outEl.style.color = "#38bdf8";
      outEl.textContent = "Выполнение...";
      try {{
        const args = (fn.inputs || []).map((inp, iIdx) => {{
          const el = document.getElementById(`fn_${{fIdx}}_arg_${{iIdx}}`);
          return parseSolArg(el ? el.value : "", inp.type);
        }});
        const isView = fn.stateMutability === "view" || fn.stateMutability === "pure";
        if (isView) {{
          const rpc = new ethers.JsonRpcProvider(getCurrentRpc());
          const contract = new ethers.Contract(deployedAddress, [fn], rpc);
          const res = await contract[fn.name](...args);
          outEl.style.color = "#34d399";
          outEl.textContent = formatDecodedResult(res, fn.outputs);
          log(`call ${{fn.name}}() -> ok`);
        }} else {{
          if (!provider || !connectedAddress) {{
            throw new Error("Сначала подключите Trust Wallet");
          }}
          await ensureChainForTx(selectedChainId);
          const iface = new ethers.Interface([fn]);
          const data = iface.encodeFunctionData(fn.name, args);
          const txParams = {{ from: connectedAddress, to: deployedAddress, data }};
          if (fn.stateMutability === "payable") {{
            const valEl = document.getElementById(`fn_${{fIdx}}_val`);
            const rawVal = (valEl ? valEl.value : "0").trim() || "0";
            if (Number(rawVal) > 0) {{
              txParams.value = "0x" + ethers.parseEther(rawVal).toString(16);
            }}
          }}
          openTrustWalletPrompt(`📲 Подтвердите ${{fn.name}}() в Trust Wallet`);
          const txHash = await provider.request({{ method: "eth_sendTransaction", params: [txParams] }});
          log(`tx ${{fn.name}}() sent: ${{txHash}}`);
          outEl.textContent = `Tx отправлена: ${{txHash}}\\nОжидание подтверждения...`;
          const rpc = new ethers.JsonRpcProvider(getCurrentRpc());
          const receipt = await rpc.waitForTransaction(txHash, 1, 180000);
          outEl.style.color = "#34d399";
          outEl.innerHTML = `✅ Подтверждено (блок ${{receipt.blockNumber}}): <a href="${{getCurrentExplorer()}}/tx/${{txHash}}" target="_blank" rel="noopener">${{txHash.slice(0, 12)}}... ↗</a>`;
        }}
      }} catch (err) {{
        outEl.style.color = "#fca5a5";
        outEl.textContent = "❌ " + (err.message || err);
        log(`fn ${{fn.name}} error: ` + (err.message || err));
      }}
    }}

    attachAddrBtn.addEventListener("click", () => {{
      const addr = (existingAddrInput.value || "").trim();
      if (!/^0x[0-9a-fA-F]{{40}}$/.test(addr)) {{
        statusEl.textContent = "❌ Введите корректный 0x-адрес контракта";
        return;
      }}
      deployedAddress = addr;
      const comp = getSelectedCompiledContract();
      if (comp) activeAbi = comp.abi;
      renderInteractPanel();
      showTab("interact");
      statusEl.textContent = `🔗 Контракт ${{addr.slice(0, 8)}}... подключён`;
    }});

    async function ensureChainForTx(targetCid) {{
      const eipChain = "eip155:" + targetCid;
      const ns = provider && provider.session && provider.session.namespaces && provider.session.namespaces.eip155;
      const approvedChains = (ns && Array.isArray(ns.chains)) ? ns.chains : [];
      if (approvedChains.includes(eipChain) && typeof provider.setDefaultChain === "function") {{
        try {{ provider.setDefaultChain(eipChain); }} catch (_e) {{}}
        return;
      }}
      if (!approvedChains.includes(eipChain)) {{
        throw new Error(`Сеть ${{targetCid === 97 ? "BSC Testnet (97)" : "BSC Mainnet (56)"}} не активна в текущей сессии Trust Wallet. Переподключите кошелёк для этой сети.`);
      }}
    }}

    deployBtn.addEventListener("click", async () => {{
      const comp = getSelectedCompiledContract();
      if (!comp) return;
      if (!provider || !connectedAddress) {{
        statusEl.textContent = "❌ Сначала подключите Trust Wallet";
        return;
      }}
      deployBtn.disabled = true;
      deployBtn.textContent = "⏳ Подготовка транзакции...";
      try {{
        await ensureChainForTx(selectedChainId);
        const inputs = Array.isArray(comp.constructorInputs) ? comp.constructorInputs : [];
        const parsedArgs = inputs.map((inp, idx) => {{
          const el = document.getElementById(`ctorArg_${{idx}}`);
          return parseSolArg(el ? el.value : "", inp.type);
        }});

        const factory = new ethers.ContractFactory(comp.abi, comp.bytecode);
        const deployTx = await factory.getDeployTransaction(...parsedArgs);
        const txParams = {{ from: connectedAddress, data: deployTx.data }};
        if (comp.constructorStateMutability === "payable") {{
          const rawVal = (deployValueInput.value || "0").trim() || "0";
          if (Number(rawVal) > 0) {{
            txParams.value = "0x" + ethers.parseEther(rawVal).toString(16);
          }}
        }}

        deployBtn.textContent = "⏳ Подтвердите деплой в Trust Wallet...";
        statusEl.textContent = `Подтвердите деплой ${{comp.contractName}} в Trust Wallet...`;
        openTrustWalletPrompt("📲 Подтвердите деплой в Trust Wallet");
        const txHash = await provider.request({{ method: "eth_sendTransaction", params: [txParams] }});
        log("deploy txHash=" + txHash);

        deployBtn.textContent = "⏳ Ожидание блока BSC...";
        statusEl.textContent = "Транзакция отправлена! Ожидаем адрес контракта...";
        const rpc = new ethers.JsonRpcProvider(getCurrentRpc());
        const receipt = await rpc.waitForTransaction(txHash, 1, 180000);
        if (!receipt || !receipt.contractAddress) {{
          throw new Error("Не удалось получить адрес контракта из чека транзакции");
        }}
        deployedAddress = receipt.contractAddress;
        activeAbi = comp.abi;
        existingAddrInput.value = deployedAddress;
        log("deployed address=" + deployedAddress);

        try {{
          await fetch("/api/contract/deployed", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{
              initData: tg ? tg.initData : "",
              folder: contractFolder,
              chainId: selectedChainId,
              network: selectedChainId === 97 ? "bsc-testnet" : "bsc",
              contractName: comp.contractName,
              address: deployedAddress,
              txHash,
              deployerAddress: connectedAddress,
              constructorArgs: parsedArgs,
              abi: comp.abi
            }})
          }});
        }} catch (_e) {{}}

        renderInteractPanel();
        showTab("interact");
        statusEl.textContent = `✅ Задеплоен: ${{deployedAddress}}`;
      }} catch (err) {{
        log("deploy error: " + (err.stack || err.message || err));
        statusEl.textContent = "❌ Деплой: " + (err.message || err);
      }} finally {{
        renderDeployForm();
      }}
    }});

    async function switchNetworkUI(targetCid) {{
      if (selectedChainId === targetCid) return;
      selectedChainId = targetCid;
      deployedAddress = "";
      await loadFolderContract(targetCid);
      const ns = provider && provider.session && provider.session.namespaces && provider.session.namespaces.eip155;
      const approvedChains = (ns && Array.isArray(ns.chains)) ? ns.chains : [];
      const eipTarget = "eip155:" + targetCid;
      if (connectedAddress && approvedChains.includes(eipTarget)) {{
        if (typeof provider.setDefaultChain === "function") {{
          try {{ provider.setDefaultChain(eipTarget); }} catch (_e) {{}}
        }}
        await refreshWalletBar();
        renderInteractPanel();
        return;
      }}
      if (connectedAddress && !approvedChains.includes(eipTarget)) {{
        try {{ await provider.disconnect(); }} catch (_e) {{}}
        connectedAddress = "";
        statusEl.textContent = `Для сети ${{targetCid === 97 ? "BSC Testnet (97)" : "BSC Mainnet (56)"}} подключите Trust Wallet заново.`;
      }}
      await initProviderForChain(targetCid);
      await refreshWalletBar();
      renderInteractPanel();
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
      connectBtn.disabled = true;
      connectBtn.textContent = "Загрузка...";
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
            name: "BSC Solidity IDE",
            description: "BSC Solidity Compiler & WalletConnect IDE",
            url: window.location.origin,
            icons: ["https://avatars.githubusercontent.com/u/37784886"]
          }}
        }});
        provider.on("display_uri", (uri) => {{
          lastWcUri = uri || "";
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
          if (tg && tg.openLink) tg.openLink(bridgeUrl);
          else window.open(bridgeUrl, "_blank", "noopener");
        }});
        provider.on("disconnect", () => {{
          connectedAddress = "";
          refreshWalletBar();
        }});
        connectBtn.disabled = false;
        connectBtn.textContent = `🔐 Подключить (${{reqChain === 97 ? "Testnet" : "Mainnet"}})`;
        log("WalletConnect ready for chainId=" + reqChain);
      }} catch (err) {{
        log("init error: " + (err.message || err));
        statusEl.textContent = "Ошибка WalletConnect: " + (err.message || err);
      }}
    }}

    connectBtn.addEventListener("click", async () => {{
      if (!provider) return;
      const attemptId = ++connectAttemptId;
      connectInProgress = true;
      connectBtn.disabled = true;
      connectBtn.textContent = "⏳ Ожидание...";
      statusEl.textContent = "Подтвердите подключение в Trust Wallet...";
      try {{
        if (provider.session) {{
          try {{ await provider.disconnect(); }} catch (_e) {{}}
        }}
        await Promise.race([
          provider.connect(),
          new Promise((_, reject) => setTimeout(() => reject(new Error("Таймаут ожидания Trust Wallet (120с)")), 120000))
        ]);
        if (connectAttemptId !== attemptId) return;
        let address = provider.accounts && provider.accounts[0];
        if (!address && provider.session && provider.session.namespaces && provider.session.namespaces.eip155) {{
          const fullAcc = provider.session.namespaces.eip155.accounts && provider.session.namespaces.eip155.accounts[0];
          if (fullAcc) address = fullAcc.split(":").pop();
        }}
        if (!address) throw new Error("Кошелёк не вернул адрес");
        connectedAddress = address;
        connectInProgress = false;
        wcActions.style.display = "none";
        connectBtn.disabled = false;
        connectBtn.textContent = "🔄 Переподключить";
        statusEl.textContent = `✅ Кошелёк подключён: ${{address}}`;
        log("connected address=" + address);
        await refreshWalletBar();
      }} catch (err) {{
        if (connectAttemptId !== attemptId) return;
        connectInProgress = false;
        connectBtn.disabled = false;
        connectBtn.textContent = `🔐 Подключить (${{selectedChainId === 97 ? "Testnet" : "Mainnet"}})`;
        statusEl.textContent = "❌ " + (err.message || err);
        log("connect error: " + (err.message || err));
      }}
    }});

    disconnectBtn.addEventListener("click", async () => {{
      try {{ if (provider && provider.session) await provider.disconnect(); }} catch (_e) {{}}
      connectedAddress = "";
      connectBtn.textContent = `🔐 Подключить (${{selectedChainId === 97 ? "Testnet" : "Mainnet"}})`;
      statusEl.textContent = "Кошелёк отключён";
      await refreshWalletBar();
    }});

    async function init() {{
      log("IDE init origin=" + window.location.origin);
      await loadFolderContract(selectedChainId);
      const loadedFolder = await loadSourceFromFolder();
      if (!loadedFolder) {{
        codeEditor.value = DEFAULT_SAMPLE_SOL;
      }}
      await initProviderForChain(selectedChainId);
      await refreshWalletBar();
      await compileCurrentCode();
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
    app.router.add_get('/ide', handle_connect_wallet)
    app.router.add_get('/api/contract', handle_get_contract)
    app.router.add_get('/api/contract/source', handle_get_contract_source)
    app.router.add_get('/api/contract/artifact', handle_get_contract_artifact)
    app.router.add_post('/api/ide/compile', handle_ide_compile)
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
