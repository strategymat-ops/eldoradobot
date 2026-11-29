from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import any_state
from aiogram.filters import StateFilter

from bot import database as db
from bot.config import ADMIN_IDS
from bot.keyboards import main_menu_kb, admin_menu_kb
from bot.locales import get_text
from bot.utils import html_escape
from bot.handlers.profile import _wallet_label

router = Router()


@router.message(StateFilter(any_state))
async def fallback_message_handler(message: Message, state: FSMContext | None = None):
    """Seamless fallback: if user sent an old button, random text, or got stuck in a legacy state,
    instantly restore their main menu and refresh their sticky keyboard without needing to delete chat.
    """
    if state:
        await state.clear()

    telegram_id = message.from_user.id
    user = await db.get_user(telegram_id)
    if not user:
        # Auto-register if new or missing
        try:
            import hashlib, time
            ref_code = hashlib.md5(f"{telegram_id}:{time.time()}".encode()).hexdigest()[:8].upper()
            await db.create_user(
                telegram_id=telegram_id,
                username=message.from_user.username or "",
                full_name=message.from_user.full_name or "Legionary",
                language="ru",
                referral_code=ref_code
            )
            user = await db.get_user(telegram_id)
        except Exception:
            user = None

    lang = user.get("language", "ru") if user else "ru"
    if lang == "es":
        lang = "it"

    kb = admin_menu_kb(lang) if telegram_id in ADMIN_IDS else main_menu_kb(lang)
    wallet_str = _wallet_label(user, lang) if user else ""
    full_name = message.from_user.full_name or "Legionary"

    # Send menu with new sticky keyboard to refresh user's Telegram client cache
    await message.answer(
        get_text(lang, "welcome_back", name=html_escape(full_name), wallet=wallet_str),
        reply_markup=kb,
        parse_mode="HTML"
    )


@router.callback_query()
async def fallback_callback_handler(callback: CallbackQuery, state: FSMContext | None = None):
    """Graceful callback fallback for obsolete or unknown inline buttons."""
    if state:
        await state.clear()
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    if lang == "es":
        lang = "it"

    notice = {
        "ru": "🏛 Меню обновлено до актуальной версии.",
        "en": "🏛 Menu updated to the latest version.",
        "it": "🏛 Menu aggiornato all'ultima versione.",
    }.get(lang, "🏛 Меню обновлено")

    await callback.answer(notice, show_alert=True)
    kb = admin_menu_kb(lang) if callback.from_user.id in ADMIN_IDS else main_menu_kb(lang)
    try:
        await callback.message.answer(
            get_text(lang, "choose_lang" if not user else "welcome_back",
                     name=html_escape(callback.from_user.full_name),
                     wallet=_wallet_label(user, lang) if user else ""),
            reply_markup=kb,
            parse_mode="HTML"
        )
    except Exception:
        pass
