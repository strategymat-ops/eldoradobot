from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, any_state
from aiogram.filters import StateFilter

from bot import database as db
from bot.config import ADMIN_IDS
from bot.keyboards import admin_ticket_kb
from bot.locales import get_text
from bot.utils import html_escape, format_display_id

router = Router()


class SupportStates(StatesGroup):
    waiting_message = State()


class AdminSupportStates(StatesGroup):
    waiting_reply = State()


@router.message(F.text.in_([get_text("ru", "btn_support"), get_text("en", "btn_support"), get_text("es", "btn_support")]), StateFilter(any_state))
async def cmd_support(message: Message, state: FSMContext):
    await state.clear()
    user = await db.get_user(message.from_user.id)
    lang = user.get("language", "ru") if user else "ru"

    await state.set_state(SupportStates.waiting_message)
    await state.update_data(lang=lang)

    await message.answer(
        get_text(lang, "support_intro"),
        parse_mode="HTML"
    )


@router.message(SupportStates.waiting_message, F.text)
async def process_user_ticket_text(message: Message, state: FSMContext):
    if message.text in {"/start", "/cancel"}:
        await state.clear()
        return

    data = await state.get_data()
    lang = data.get("lang", "ru")

    user = await db.get_user(message.from_user.id)
    if not user:
        await message.answer("Error")
        await state.clear()
        return

    ticket_text = message.text.strip()
    ticket = await db.create_support_ticket(user["id"], message.from_user.id, ticket_text)
    ticket_id = ticket["id"]
    display_ticket_id = format_display_id(ticket_id, 19350)

    await state.clear()

    await message.answer(
        get_text(lang, "ticket_sent", id=display_ticket_id),
        parse_mode="HTML"
    )

    # Notify admins
    for admin_id in ADMIN_IDS:
        try:
            admin_msg = (
                f"🎧 <b>Новое обращение в поддержку #{display_ticket_id}</b>\n\n"
                f"👤 <b>Пользователь:</b> {html_escape(message.from_user.full_name)} (@{html_escape(message.from_user.username or '—')})\n"
                f"🆔 <b>Telegram ID:</b> <code>{message.from_user.id}</code>\n\n"
                f"💬 <b>Сообщение:</b>\n{html_escape(ticket_text)}"
            )
            await message.bot.send_message(
                admin_id,
                admin_msg,
                reply_markup=admin_ticket_kb(ticket_id),
                parse_mode="HTML"
            )
        except Exception:
            pass


@router.callback_query(F.data.startswith("admin_reply_ticket:"))
async def admin_reply_ticket_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        return

    ticket_id = int(callback.data.split(":")[1])
    ticket = await db.get_support_ticket(ticket_id)

    if not ticket:
        await callback.answer("Тикет не найден", show_alert=True)
        return

    await state.set_state(AdminSupportStates.waiting_reply)
    await state.update_data(ticket_id=ticket_id, target_telegram_id=ticket["telegram_id"])

    await callback.message.answer(
        f"✍️ <b>Ответ на тикет #{ticket_id}</b>\n\n"
        f"Пользователь: {html_escape(ticket['user_name'])}\n"
        f"Введите ваш ответ. Для отмены отправьте /cancel",
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(AdminSupportStates.waiting_reply, F.text)
async def admin_reply_ticket_send(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Ответ отменен.")
        return

    data = await state.get_data()
    ticket_id = data.get("ticket_id")
    target_telegram_id = data.get("target_telegram_id")

    reply_text = message.text.strip()
    await db.add_ticket_message(ticket_id, "admin", message.from_user.id, reply_text)

    await state.clear()

    # Get target user language
    target_user = await db.get_user(target_telegram_id)
    user_lang = target_user.get("language", "ru") if target_user else "ru"

    header_map = {
        "ru": f"🎧 <b>Ответ службы поддержки El Dorado</b> (Обращение #{ticket_id})\n\n",
        "en": f"🎧 <b>El Dorado Customer Support Reply</b> (Ticket #{ticket_id})\n\n",
        "es": f"🎧 <b>Respuesta del Soporte El Dorado</b> (Solicitud #{ticket_id})\n\n",
    }
    user_msg = header_map.get(user_lang, header_map["ru"]) + html_escape(reply_text)

    delivered = False
    try:
        await message.bot.send_message(target_telegram_id, user_msg, parse_mode="HTML")
        delivered = True
    except Exception:
        pass

    status_str = "отправлен пользователю" if delivered else "сохранен (не удалось доставить сообщение)"
    await message.answer(f"✅ Ответ на тикет #{ticket_id} {status_str}.", parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_close_ticket:"))
async def admin_close_ticket(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    ticket_id = int(callback.data.split(":")[1])
    await db.close_support_ticket(ticket_id)

    try:
        await callback.message.edit_text(
            f"❌ Тикет #{ticket_id} — <b>ЗАКРЫТ</b>", parse_mode="HTML"
        )
    except Exception:
        pass

    await callback.answer("Тикет закрыт")
