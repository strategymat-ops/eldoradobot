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


def format_display_id(raw_id: int | None, offset: int | str = 14250) -> int | str:
    """Ensure displayed ID looks multi-thousand for social proof even if database ID was created before sequence bump."""
    if raw_id is None:
        return offset
    if isinstance(offset, str):
        if offset.isdigit():
            offset = int(offset)
        else:
            return f"{offset}-{int(raw_id)}"
    if int(raw_id) < 10000:
        return int(raw_id) + offset
    return int(raw_id)


_EXACT_MENU_BUTTONS = {
    # Russian (current and legacy)
    "🪙 римские монеты", "🏛 монеты рима", "🖥 тарифы", "💳 кошелек выплат", "💳 кошелёк выплат",
    "👤 кабинет", "👤 профиль", "🤝 пригласить патрициев", "🤝 пригласить и заработать",
    "📊 активные контракты", "💵 баланс (usdt)", "💵 баланс", "ℹ️ справка и faq", "💬 служба поддержки",
    "⚙️ управление", "🌐 язык / language", "🔄 перезапуск", "отмена", "cancel",
    "монеты", "тарифы", "кошелек", "кошелёк", "кабинет", "профиль", "рефералы", "партнерка",
    "партнёрка", "патриции", "поддержка", "справка", "баланс", "контракты",
    # English (current and legacy)
    "🪙 roman coins", "🏛 roman coins", "🖥 tariffs", "💳 payout wallet", "👤 dashboard", "👤 profile",
    "🤝 invite patricians", "🤝 invite & earn", "📊 active contracts", "💵 balance (usdt)", "💵 balance",
    "ℹ️ help & faq", "💬 customer support", "⚙️ management", "🌐 language", "🔄 restart",
    "coins", "tariffs", "wallet", "dashboard", "invite", "contracts", "help", "support",
    # Italian (current and legacy)
    "🪙 monete romane", "🏛 monete di roma", "🖥 tariffe", "💳 portafoglio prelievi", "💳 portafoglio payout",
    "👤 profilo", "👤 mio profilo", "🤝 invita patrizi", "🤝 invita e guadagna",
    "📊 contratti attivi", "💵 saldo (usdt)", "💵 saldo", "ℹ️ guida & faq", "💬 assistenza clienti", "💬 supporto clienti",
    "⚙️ gestione", "🌐 lingua / language", "🔄 riavvia", "annulla",
    "monete", "portafoglio", "profilo", "guida", "assistenza", "supporto", "contratti", "saldo", "prelievi",
    # Spanish (legacy)
    "🖥 planes", "💳 billetera de cobro", "👤 mi panel", "🤝 invitar y ganar",
    "📊 contratos activos", "💵 saldo (usdt)", "ℹ️ ayuda & faq", "💬 soporte al cliente",
    "⚙️ gestión", "🌐 idioma / language", "🔄 reiniciar",
    "planes", "billetera", "panel", "contratos", "ayuda", "soporte",
}


def is_menu_command_or_button(text: str) -> bool:
    """Detect if incoming text is a menu button click or command, so FSM states don't swallow it.
    Strictly ignores multi-line texts or long messages to prevent intercepting user input or broadcasts.
    """
    if not text:
        return False
    t = text.strip()
    if t.startswith("/"):
        return True
    if "\n" in t or len(t.split()) > 5:
        return False
    return t.lower() in _EXACT_MENU_BUTTONS


async def dispatch_menu_action(message, state=None) -> bool:
    """If user clicked a menu button while inside an FSM state, clear state and dispatch to handler."""
    if not message.text or not is_menu_command_or_button(message.text):
        return False
    if state:
        await state.clear()
    t = message.text.strip().lower()

    if any(k in t for k in ["пригласить", "заработать", "патрици", "patrician", "patrizi", "invite", "earn", "invitar", "ganar", "invita", "guadagna", "партнер", "партнёр", "реферал", "referral", "afiliado", "affiliazione"]):
        from bot.handlers.referral import show_referral_program
        await show_referral_program(message, state)
        return True
    elif any(k in t for k in ["монет", "monet", "coins", "тариф", "план", "plans", "tariffs", "tariffe", "miners"]):
        from bot.handlers.packages import show_packages
        await show_packages(message, state)
        return True
    elif any(k in t for k in ["профиль", "кабинет", "profile", "dashboard", "mio profilo"]):
        from bot.handlers.profile import show_profile
        await show_profile(message, state)
        return True
    elif any(k in t for k in ["контракт", "contracts", "contratos", "contratti"]):
        from bot.handlers.profile import show_purchases
        await show_purchases(message, state)
        return True
    elif any(k in t for k in ["баланс", "balance", "saldo"]):
        from bot.handlers.profile import show_balance
        await show_balance(message, state)
        return True
    elif any(k in t for k in ["кошелек", "кошелёк", "wallet", "billetera", "portafoglio", "preliev"]):
        from bot.handlers.profile import set_wallet_message
        await set_wallet_message(message, state)
        return True
    elif any(k in t for k in ["поддержк", "support", "soporte", "supporto", "assistenza"]):
        from bot.handlers.support import cmd_support
        await cmd_support(message, state)
        return True
    elif any(k in t for k in ["справка", "faq", "help", "ayuda", "guida"]):
        from bot.handlers.start import cmd_help
        await cmd_help(message, state)
        return True
    elif any(k in t for k in ["язык", "language", "idioma", "lingua"]):
        from bot.handlers.start import cmd_lang
        await cmd_lang(message, state)
        return True
    elif any(k in t for k in ["/start", "перезапуск", "restart", "riavvia", "reiniciar"]):
        from bot.handlers.start import cmd_start
        await cmd_start(message, state)
        return True
    return False

