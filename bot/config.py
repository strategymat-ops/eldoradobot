import os
import urllib.parse
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = [int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
ERC20_USDT_WALLET = os.getenv("ERC20_USDT_WALLET", "0x67D77acC6B3eD3790B4B72c4C01A748719e6141e").strip()
BEP20_USDT_WALLET = os.getenv("BEP20_USDT_WALLET", ERC20_USDT_WALLET).strip()
CRYPTO_WALLET = os.getenv("CRYPTO_WALLET", BEP20_USDT_WALLET).strip()

def _sanitize_db_url(url: str) -> str:
    if not url:
        return ""
    url = url.strip()
    try:
        parsed = urllib.parse.urlparse(url)
        if not parsed.query:
            return url
        q = urllib.parse.parse_qs(parsed.query)
        # asyncpg does not support channel_binding
        q.pop('channel_binding', None)
        new_query = urllib.parse.urlencode({k: v[0] for k, v in q.items()})
        return parsed._replace(query=new_query).geturl()
    except Exception:
        return url

DATABASE_URL = _sanitize_db_url(os.getenv("DATABASE_URL", ""))
