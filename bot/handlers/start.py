import hashlib
import time

from aiogram import Router, F
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.state import any_state
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext

from bot import database as db
from bot.config import ADMIN_IDS
from bot.keyboards import main_menu_kb, admin_menu_kb, lang_kb, packages_list_kb
from bot.locales import get_text
from bot.utils import html_escape, format_display_id
from bot.handlers.profile import _wallet_label

router = Router()


def generate_ref_code(telegram_id: int) -> str:
    """Generate a unique referral code from telegram_id."""
    raw = f"{telegram_id}:{time.time()}"
    return hashlib.md5(raw.encode()).hexdigest()[:8].upper()


@router.message(CommandStart(), StateFilter(any_state))
@router.message(Command("start", "restart", "menu", "help_me"), StateFilter(any_state))
@router.message(
    F.text.in_([
        get_text("ru", "btn_restart"), get_text("en", "btn_restart"), get_text("it", "btn_restart"),
        "🔄 Перезапуск", "🔄 Restart", "🔄 Riavvia", "🔄 Reiniciar",
        "перезапуск", "restart", "riavvia", "reiniciar",
        "меню", "menu", "главное меню", "main menu", "menu principale",
    ]),
    StateFilter(any_state)
)
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    telegram_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name or "Пользователь"

    # Check if user already exists
    user = await db.get_user(telegram_id)

    if user:
        if user.get("is_blocked"):
            try:
                await db.block_user(telegram_id, False)
            except Exception as e:
                pass
        lang = user.get("language", "ru")
        wallet_str = _wallet_label(user, lang)
        kb = admin_menu_kb(lang) if telegram_id in ADMIN_IDS else main_menu_kb(lang)
        await message.answer(
            get_text(lang, "welcome_back", name=html_escape(full_name), wallet=wallet_str),
            reply_markup=kb,
            parse_mode="HTML"
        )
        return

    # Handle referral
    referrer = None
    referrer_db = None
    args = message.text.split()
    if len(args) > 1 and args[1].startswith("ref_"):
        ref_code = args[1][4:]
        referrer_db = await db.get_user_by_referral_code(ref_code)
        if referrer_db and referrer_db["telegram_id"] != telegram_id:
            referrer = referrer_db

    # Create new user
    ref_code = generate_ref_code(telegram_id)
    user = await db.create_user(
        telegram_id=telegram_id,
        username=username,
        full_name=full_name,
        referral_code=ref_code,
        referrer_id=referrer["id"] if referrer else None
    )

    # Notify referrer and extend packages
    if referrer:
        try:
            referral_settings = await db.get_referral_settings()
            extension_days = referral_settings["join_extension_days"]
            await db.extend_user_packages(referrer["id"], extension_days)
            await message.bot.send_message(
                referrer["telegram_id"],
                f"🎉 <b>Новый реферал!</b>\n\n"
                f"Пользователь <b>{html_escape(full_name)}</b> присоединился по вашей ссылке!\n"
                f"🎁 <b>Бонус:</b> Срок действия всех ваших активных контрактов продлен на <b>{extension_days} дней</b>!",
                parse_mode="HTML"
            )
        except Exception:
            pass

    lang = "ru"
    kb = admin_menu_kb(lang) if telegram_id in ADMIN_IDS else main_menu_kb(lang)

    welcome_text = get_text(lang, "welcome", name=html_escape(full_name), user_id=format_display_id(user["id"], 14250)) + "\n\n"

    if referrer:
        welcome_text += get_text(lang, "ref_invited", name=html_escape(referrer['full_name']))

    await message.answer(welcome_text, reply_markup=kb, parse_mode="HTML")
    await message.answer(get_text(lang, "choose_lang"), reply_markup=lang_kb())


@router.callback_query(F.data.startswith("menu:"))
async def menu_navigation(callback: CallbackQuery):
    """Handle inline main menu button presses."""
    action = callback.data.split(":", 1)[1]
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"

    if action == "miners":
        # Show packages (miners)
        from bot.handlers.packages import show_packages
        await show_packages(callback, None)
    elif action == "profile":
        from bot.handlers.profile import show_profile as profile_handler
        await profile_handler(callback)
    elif action == "referral":
        from bot.handlers.referral import show_referral_program
        await show_referral_program(callback)
    elif action == "contracts":
        from bot.handlers.profile import show_purchases as contracts_handler
        await contracts_handler(callback)
    elif action == "balance":
        from bot.handlers.profile import show_balance as balance_handler
        await balance_handler(callback)
    elif action == "help":
        await callback.message.answer(get_text(lang, "help_text"), parse_mode="HTML")
    elif action == "lang":
        await callback.message.answer(get_text(lang, "choose_lang"), reply_markup=lang_kb())
    elif action == "admin":
        from bot.handlers.admin import admin_panel_cb
        await admin_panel_cb(callback)
    elif action == "support":
        from bot.handlers.support import cmd_support
        await cmd_support(callback, None)
    else:
        await callback.message.answer("❓ Неизвестная команда.")
    await callback.answer()


@router.message(Command("lang", "language", "lingua", "idioma"), StateFilter(any_state))
@router.message(
    F.text.in_([
        get_text("ru", "btn_lang"), get_text("en", "btn_lang"), get_text("it", "btn_lang"),
        "🌐 Язык / Language", "🌐 Language", "🌐 Lingua / Language", "🌐 Idioma / Language",
        "язык", "language", "lingua", "idioma",
    ]),
    StateFilter(any_state)
)
async def cmd_lang(message: Message, state: FSMContext):
    await state.clear()
    user = await db.get_user(message.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    await message.answer(get_text(lang, "choose_lang"), reply_markup=lang_kb())


@router.callback_query(F.data.startswith("lang:"))
async def change_language(callback: CallbackQuery):
    lang = callback.data.split(":", 1)[1]
    if lang == "es":
        lang = "it"
    if lang not in {"ru", "en", "it"}:
        await callback.answer("Unknown language", show_alert=True)
        return

    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("Please start the bot first", show_alert=True)
        return

    await db.update_user_language(callback.from_user.id, lang)
    kb = admin_menu_kb(lang) if callback.from_user.id in ADMIN_IDS else main_menu_kb(lang)
    await callback.message.answer(
        get_text(lang, "lang_changed"),
        reply_markup=kb,
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(Command("help", "faq", "guida", "ayuda"), StateFilter(any_state))
@router.message(
    F.text.in_([
        get_text("ru", "btn_help"), get_text("en", "btn_help"), get_text("it", "btn_help"),
        "ℹ️ Справка и FAQ", "ℹ️ Help & FAQ", "ℹ️ Guida & FAQ", "ℹ️ Ayuda & FAQ",
        "справка", "faq", "help", "guida", "ayuda",
    ]),
    StateFilter(any_state)
)
async def cmd_help(message: Message, state: FSMContext):
    await state.clear()
    user = await db.get_user(message.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    await message.answer(get_text(lang, "help_text"), parse_mode="HTML")

@router.callback_query(F.data == "main_menu")
async def back_to_main_menu(callback: CallbackQuery):
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    wallet_str = _wallet_label(user, lang) if user else ""
    kb = admin_menu_kb(lang) if callback.from_user.id in ADMIN_IDS else main_menu_kb(lang)
    await callback.message.answer(
        get_text(lang, "welcome_back", name=html_escape(callback.from_user.full_name), wallet=wallet_str),
        reply_markup=kb,
        parse_mode="HTML"
    )
    await callback.answer()
