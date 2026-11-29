import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, any_state
from aiogram.filters import Command, StateFilter

from bot import database as db
from bot.config import ADMIN_IDS
from bot.keyboards import (
    admin_ticket_kb,
    support_cancel_kb,
    user_ticket_status_kb,
    user_ticket_reply_kb,
    main_menu_kb,
    admin_menu_kb,
)
from bot.locales import get_text
from bot.utils import html_escape, format_display_id, is_menu_command_or_button, dispatch_menu_action

logger = logging.getLogger(__name__)
router = Router()


class SupportStates(StatesGroup):
    waiting_message = State()
    waiting_reply = State()


class AdminSupportStates(StatesGroup):
    waiting_reply = State()


@router.message(Command("support", "assistenza", "soporte"), StateFilter(any_state))
@router.message(
    F.text.in_([
        get_text("ru", "btn_support"), get_text("en", "btn_support"), get_text("it", "btn_support"),
        "💬 Служба поддержки", "💬 Customer Support", "💬 Assistenza Clienti", "💬 Supporto Clienti", "💬 Soporte al cliente",
        "💬 Поддержка", "💬 Support", "💬 Supporto", "💬 Assistenza", "🎧 Поддержка 24/7",
        "поддержка", "support", "assistenza", "soporte",
    ]),
    StateFilter(any_state)
)
@router.message(
    F.text.func(lambda t: bool(
        t and len(t.strip().split()) <= 4 and "\n" not in t and any(
            kw in t.lower()
            for kw in ["служба поддержки", "поддержка", "поддержк", "support", "soporte", "supporto", "assistenza", "написать в поддержку"]
        )
    )),
    StateFilter(any_state)
)
@router.callback_query(F.data.in_(["menu:support", "support", "open_support"]))
async def cmd_support(event: Message | CallbackQuery, state: FSMContext | None = None):
    telegram_id = event.from_user.id
    message = event if isinstance(event, Message) else event.message

    if state:
        await state.clear()
        await state.set_state(SupportStates.waiting_message)

    user = await db.get_user(telegram_id)
    lang = user.get("language", "ru") if user else "ru"
    if state:
        await state.update_data(lang=lang)

    text = get_text(lang, "support_intro")

    if isinstance(event, CallbackQuery):
        await event.message.answer(text, reply_markup=support_cancel_kb(lang), parse_mode="HTML")
        await event.answer()
    else:
        await message.answer(text, reply_markup=support_cancel_kb(lang), parse_mode="HTML")


@router.callback_query(F.data == "support_cancel")
async def cancel_support_cb(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    kb = admin_menu_kb(lang) if callback.from_user.id in ADMIN_IDS else main_menu_kb(lang)
    await callback.message.edit_text("❌ Обращение в поддержку отменено.", parse_mode="HTML")
    await callback.message.answer("Главное меню:", reply_markup=kb)
    await callback.answer("Отменено")


@router.message(SupportStates.waiting_message, F.photo | F.document | F.text)
async def process_user_ticket_message(message: Message, state: FSMContext):
    if message.text in {"/start", "/cancel", "❌ Отмена", "❌ Cancel"}:
        await state.clear()
        user = await db.get_user(message.from_user.id)
        lang = user.get("language", "ru") if user else "ru"
        kb = admin_menu_kb(lang) if message.from_user.id in ADMIN_IDS else main_menu_kb(lang)
        await message.answer("❌ Обращение в поддержку отменено.", reply_markup=kb)
        return

    # If user tapped a menu button while in support state, redirect
    if message.text and is_menu_command_or_button(message.text):
        if await dispatch_menu_action(message, state):
            return

    data = await state.get_data()
    lang = data.get("lang", "ru")

    user = await db.get_user(message.from_user.id)
    if not user:
        from bot.handlers.start import generate_ref_code
        ref_code = generate_ref_code(message.from_user.id)
        user = await db.create_user(
            telegram_id=message.from_user.id,
            username=message.from_user.username or "",
            full_name=message.from_user.full_name or "Пользователь",
            referral_code=ref_code
        )

    ticket_text = (message.text or message.caption or "").strip()
    has_photo = bool(message.photo)
    has_document = bool(message.document)
    file_id = message.photo[-1].file_id if has_photo else (message.document.file_id if has_document else None)

    if not ticket_text and not file_id:
        await message.answer("✍️ Пожалуйста, опишите ваш вопрос или отправьте скриншот с пояснением.")
        return

    saved_text = ticket_text or ("[Вложено фото без подписи]" if has_photo else "[Вложен документ]")
    ticket = await db.create_support_ticket(user["id"], message.from_user.id, saved_text)
    ticket_id = ticket["id"]
    display_ticket_id = format_display_id(ticket_id, 19350)

    await state.clear()

    await message.answer(
        get_text(lang, "ticket_sent", id=display_ticket_id),
        reply_markup=user_ticket_status_kb(ticket_id, lang),
        parse_mode="HTML"
    )

    # Notify admins
    for admin_id in ADMIN_IDS:
        try:
            admin_msg = (
                f"🎧 <b>Новое обращение в поддержку #{display_ticket_id}</b> (id: {ticket_id})\n\n"
                f"👤 <b>Пользователь:</b> {html_escape(message.from_user.full_name)} (@{html_escape(message.from_user.username or '—')})\n"
                f"🆔 <b>Telegram ID:</b> <code>{message.from_user.id}</code>\n"
                f"💰 <b>Баланс:</b> <code>{user.get('balance', 0):,.2f} USDT</code>\n\n"
                f"💬 <b>Сообщение:</b>\n{html_escape(saved_text)}"
            )
            if has_photo:
                await message.bot.send_photo(
                    admin_id,
                    photo=file_id,
                    caption=admin_msg,
                    reply_markup=admin_ticket_kb(ticket_id),
                    parse_mode="HTML"
                )
            elif has_document:
                await message.bot.send_document(
                    admin_id,
                    document=file_id,
                    caption=admin_msg,
                    reply_markup=admin_ticket_kb(ticket_id),
                    parse_mode="HTML"
                )
            else:
                await message.bot.send_message(
                    admin_id,
                    admin_msg,
                    reply_markup=admin_ticket_kb(ticket_id),
                    parse_mode="HTML"
                )
        except Exception as e:
            logger.error(f"Failed to notify admin {admin_id} about ticket {ticket_id}: {e}")


@router.callback_query(F.data.startswith("user_reply_ticket:"))
async def user_reply_ticket_start(callback: CallbackQuery, state: FSMContext):
    ticket_id = int(callback.data.split(":")[1])
    ticket = await db.get_support_ticket(ticket_id)
    if not ticket:
        await callback.answer("Обращение не найдено", show_alert=True)
        return

    if ticket["telegram_id"] != callback.from_user.id and callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Доступ запрещен", show_alert=True)
        return

    if ticket.get("status") == "closed":
        await callback.answer("Обращение уже закрыто", show_alert=True)
        return

    await state.set_state(SupportStates.waiting_reply)
    await state.update_data(ticket_id=ticket_id)

    display_id = format_display_id(ticket_id, 19350)
    await callback.message.answer(
        f"✍️ <b>Дополнение к обращению #{display_id}</b>\n\n"
        "Напишите текст ответа или отправьте скриншот. Специалист получит его моментально.",
        reply_markup=support_cancel_kb("ru"),
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(SupportStates.waiting_reply, F.photo | F.document | F.text)
async def user_reply_ticket_send(message: Message, state: FSMContext):
    if message.text in {"/start", "/cancel", "❌ Отмена"}:
        await state.clear()
        user = await db.get_user(message.from_user.id)
        lang = user.get("language", "ru") if user else "ru"
        kb = admin_menu_kb(lang) if message.from_user.id in ADMIN_IDS else main_menu_kb(lang)
        await message.answer("❌ Ответ отменен.", reply_markup=kb)
        return

    data = await state.get_data()
    ticket_id = data.get("ticket_id")
    if not ticket_id:
        await state.clear()
        return

    reply_text = (message.text or message.caption or "").strip()
    has_photo = bool(message.photo)
    has_document = bool(message.document)
    file_id = message.photo[-1].file_id if has_photo else (message.document.file_id if has_document else None)

    saved_text = reply_text or ("[Фото от пользователя]" if has_photo else "[Документ от пользователя]")
    await db.add_ticket_message(ticket_id, "user", message.from_user.id, saved_text)
    await state.clear()

    display_id = format_display_id(ticket_id, 19350)
    await message.answer(
        f"✅ <b>Сообщение по обращению #{display_id} отправлено в поддержку!</b>",
        reply_markup=user_ticket_status_kb(ticket_id),
        parse_mode="HTML"
    )

    # Notify admins
    for admin_id in ADMIN_IDS:
        try:
            admin_msg = (
                f"🎧 <b>Дополнительное сообщение по тикету #{display_id}</b> (id: {ticket_id})\n\n"
                f"👤 <b>От:</b> {html_escape(message.from_user.full_name)} (@{html_escape(message.from_user.username or '—')})\n\n"
                f"💬 <b>Текст:</b>\n{html_escape(saved_text)}"
            )
            if has_photo:
                await message.bot.send_photo(
                    admin_id,
                    photo=file_id,
                    caption=admin_msg,
                    reply_markup=admin_ticket_kb(ticket_id),
                    parse_mode="HTML"
                )
            elif has_document:
                await message.bot.send_document(
                    admin_id,
                    document=file_id,
                    caption=admin_msg,
                    reply_markup=admin_ticket_kb(ticket_id),
                    parse_mode="HTML"
                )
            else:
                await message.bot.send_message(
                    admin_id,
                    admin_msg,
                    reply_markup=admin_ticket_kb(ticket_id),
                    parse_mode="HTML"
                )
        except Exception:
            pass


@router.callback_query(F.data.startswith("user_close_ticket:"))
async def user_close_ticket_handler(callback: CallbackQuery):
    ticket_id = int(callback.data.split(":")[1])
    ticket = await db.get_support_ticket(ticket_id)
    if not ticket:
        await callback.answer("Обращение не найдено", show_alert=True)
        return
    if ticket["telegram_id"] != callback.from_user.id and callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Доступ запрещен", show_alert=True)
        return
    if ticket.get("status") == "closed":
        await callback.answer("Тикет уже закрыт", show_alert=True)
        return

    await db.close_support_ticket(ticket_id)
    display_id = format_display_id(ticket_id, 19350)
    try:
        await callback.message.edit_text(
            f"✅ <b>Обращение #{display_id} закрыто.</b>\nСпасибо за обращение в поддержку Imperium Romanum!",
            parse_mode="HTML"
        )
    except Exception:
        await callback.message.answer(
            f"✅ <b>Обращение #{display_id} закрыто.</b>\nСпасибо за обращение в поддержку Imperium Romanum!",
            parse_mode="HTML"
        )
    await callback.answer("Тикет закрыт")


@router.callback_query(F.data.startswith("admin_reply_ticket:"))
async def admin_reply_ticket_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Доступ только для администраторов", show_alert=True)
        return

    ticket_id = int(callback.data.split(":")[1])
    ticket = await db.get_support_ticket(ticket_id)

    if not ticket:
        await callback.answer("Тикет не найден в базе данных", show_alert=True)
        return

    await state.set_state(AdminSupportStates.waiting_reply)
    await state.update_data(ticket_id=ticket_id, target_telegram_id=ticket["telegram_id"])

    user_name = ticket.get("user_name") or ticket.get("username") or "Пользователь"
    await callback.message.answer(
        f"✍️ <b>Ответ на тикет #{ticket_id}</b>\n\n"
        f"👤 Пользователь: <b>{html_escape(user_name)}</b> (ID: <code>{ticket['telegram_id']}</code>)\n\n"
        "Введите текст ответа (или отправьте фото с описанием). Для отмены отправьте /cancel",
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(AdminSupportStates.waiting_reply, F.photo | F.text)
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

    reply_text = (message.text or message.caption or "").strip()
    if not reply_text and not message.photo:
        await message.answer("Введите текст ответа.")
        return

    saved_text = reply_text or "[Фото от службы поддержки]"
    await db.add_ticket_message(ticket_id, "admin", message.from_user.id, saved_text)
    await state.clear()

    # Get target user language
    target_user = await db.get_user(target_telegram_id)
    user_lang = target_user.get("language", "ru") if target_user else "ru"

    display_id = format_display_id(ticket_id, 19350)
    header_map = {
        "ru": f"🎧 <b>Ответ службы поддержки Imperium Romanum</b> (Обращение #{display_id})\n\n",
        "en": f"🎧 <b>Imperium Romanum Customer Support Reply</b> (Ticket #{display_id})\n\n",
        "it": f"🎧 <b>Risposta del Supporto Imperium Romanum</b> (Richiesta #{display_id})\n\n",
    }
    user_msg = header_map.get(user_lang, header_map["ru"]) + html_escape(saved_text)

    delivered = False
    try:
        if message.photo:
            await message.bot.send_photo(
                target_telegram_id,
                photo=message.photo[-1].file_id,
                caption=user_msg,
                reply_markup=user_ticket_reply_kb(ticket_id, user_lang),
                parse_mode="HTML"
            )
        else:
            await message.bot.send_message(
                target_telegram_id,
                user_msg,
                reply_markup=user_ticket_reply_kb(ticket_id, user_lang),
                parse_mode="HTML"
            )
        delivered = True
    except Exception as e:
        logger.error(f"Failed to send support reply to {target_telegram_id}: {e}")

    status_str = "успешно отправлен пользователю" if delivered else "сохранен в базе (не удалось доставить сообщение в Telegram)"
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
