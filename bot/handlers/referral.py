from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from bot import database as db
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import any_state
from aiogram.filters import StateFilter
from bot.keyboards import referral_kb
from bot.locales import get_text
from bot.utils import format_dt, html_escape, format_display_id

router = Router()


@router.message(F.text.in_([get_text("ru", "btn_referral"), get_text("en", "btn_referral"), get_text("es", "btn_referral")]), StateFilter(any_state))
async def show_referral_program(message: Message, state: FSMContext | None = None):
    if state:
        await state.clear()
    user = await db.get_user(message.from_user.id)
    if not user:
        await message.answer("❌ Профиль не найден. Нажмите /start")
        return

    bot_info = await message.bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{user['referral_code']}"
    settings = await db.get_referral_settings()

    lang = user.get("language", "ru")
    text = get_text(
        lang, "referral_text",
        refs=user['referral_count'],
        earned=user['total_earned'],
        code=user['referral_code'],
        link=ref_link,
        multiplier=settings["bonus_multiplier"],
        extension_days=settings["join_extension_days"],
        headline=settings["headline_ru"],
    )

    await message.answer(text, reply_markup=referral_kb(bot_info.username, user["referral_code"]), parse_mode="HTML")


@router.callback_query(F.data == "my_referrals")
async def show_my_referrals(callback: CallbackQuery):
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("Профиль не найден", show_alert=True)
        return

    referrals = await db.get_referrals(user["id"])
    if not referrals:
        text = "👥 <b>Мои рефералы</b>\n\nУ вас пока нет приглашённых."
    else:
        text = f"👥 <b>Мои рефералы ({len(referrals)})</b>\n\n"
        for i, ref in enumerate(referrals, 1):
            un = f"@{html_escape(ref['username'])}" if ref["username"] else "—"
            ref_id = format_display_id(ref['id'], 14250)
            text += f"{i}. <b>{html_escape(ref['full_name'])}</b> ({un}) | ID <code>#{ref_id}</code>\n   📅 {format_dt(ref.get('created_at'))}\n\n"

    await callback.message.edit_text(text, parse_mode="HTML")
    await callback.answer()
