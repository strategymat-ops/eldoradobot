from datetime import date, datetime
from html import escape


def format_dt(value, fmt: str = "%Y-%m-%d") -> str:
    """Format asyncpg datetime/date values and tolerate legacy string values."""
    if value is None:
        return "?"
    if isinstance(value, (datetime, date)):
        return value.strftime(fmt)
    text = str(value)
    if fmt == "%Y-%m-%d":
        return text[:10]
    if fmt == "%Y-%m-%d %H:%M":
        return text[:16]
    return text


def html_escape(value) -> str:
    return escape("" if value is None else str(value), quote=False)


def is_plausible_wallet(value: str) -> bool:
    wallet = (value or "").strip()
    if len(wallet) < 24 or len(wallet) > 120:
        return False
    if any(ch.isspace() for ch in wallet):
        return False
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-:.")
    return all(ch in allowed for ch in wallet)


def is_erc20_wallet(value: str) -> bool:
    wallet = (value or "").strip()
    if len(wallet) != 42:
        return False
    if not wallet.startswith("0x"):
        return False
    return all(ch in "0123456789abcdefABCDEF" for ch in wallet[2:])


# BEP-20 (Binance Smart Chain) uses the identical EVM address format as ERC-20
is_bep20_wallet = is_erc20_wallet
is_evm_wallet = is_erc20_wallet


def is_valid_txid(value: str) -> bool:
    """Check if value is a 64-char or 66-char hex transaction hash."""
    txid = (value or "").strip()
    if txid.startswith("0x"):
        txid = txid[2:]
    if len(txid) != 64:
        return False
    return all(ch in "0123456789abcdefABCDEF" for ch in txid)


def get_explorer_tx_url(txid: str, network: str = "BEP-20") -> str:
    """Return link to blockchain explorer based on network."""
    clean_txid = (txid or "").strip()
    if not clean_txid.startswith("0x"):
        clean_txid = f"0x{clean_txid}"
    net_upper = (network or "").upper()
    if "BEP" in net_upper or "BSC" in net_upper or "BINANCE" in net_upper:
        return f"https://bscscan.com/tx/{clean_txid}"
    elif "ERC" in net_upper or "ETH" in net_upper:
        return f"https://etherscan.com/tx/{clean_txid}"
    elif "TRC" in net_upper or "TRON" in net_upper:
        return f"https://tronscan.org/#/transaction/{clean_txid.lstrip('0x')}"
    return f"https://bscscan.com/tx/{clean_txid}"


def format_progress_bar(percent: float, length: int = 10) -> str:
    """Generate visual progress bar like ▓▓▓▓▓░░░░░ 50%"""
    clamped = max(0.0, min(100.0, percent))
    filled = int(round((clamped / 100.0) * length))
    empty = length - filled
    bar = "▓" * filled + "░" * empty
    return f"[{bar}] {clamped:.0f}%"


def format_display_id(raw_id: int | None, offset: int = 14250) -> int:
    """Ensure displayed ID looks multi-thousand for social proof even if database ID was created before sequence bump."""
    if raw_id is None:
        return offset
    if int(raw_id) < 10000:
        return int(raw_id) + offset
    return int(raw_id)

