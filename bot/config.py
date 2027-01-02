import os
import urllib.parse
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = [int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
ERC20_USDT_WALLET = os.getenv("ERC20_USDT_WALLET", "").strip()
BEP20_USDT_WALLET = os.getenv("BEP20_USDT_WALLET", ERC20_USDT_WALLET).strip()
CRYPTO_WALLET = os.getenv("CRYPTO_WALLET", BEP20_USDT_WALLET).strip()
WALLETCONNECT_PROJECT_ID = os.getenv("WALLETCONNECT_PROJECT_ID", "").strip()
CONTRACTS_DIR = os.getenv("CONTRACTS_DIR", "contracts").strip() or "contracts"
CONTRACT_FOLDER = os.getenv("CONTRACT_FOLDER", "default").strip() or "default"

import ssl

RAW_DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

def _sanitize_db_url(url: str) -> str:
    if not url:
        return ""
    url = url.strip()
    try:
        parsed = urllib.parse.urlparse(url)
        # Strip query parameters (like ?sslmode=require&channel_binding=require)
        # so asyncpg does not conflict when explicit SSL context is passed
        return parsed._replace(query="").geturl()
    except Exception:
        return url

DATABASE_URL = _sanitize_db_url(RAW_DATABASE_URL)

def get_db_ssl_context(url: str = None):
    """Return configured SSLContext for Neon or remote cloud PostgreSQL."""
    target = (url or RAW_DATABASE_URL or DATABASE_URL).lower()
    if not target:
        return None
    if any(k in target for k in ["neon.tech", "supabase", "aws", "render.com", "sslmode", "require"]):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if "localhost" not in target and "127.0.0.1" not in target and "." in target:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return None
