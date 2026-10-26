from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, any_state
from aiogram.filters import StateFilter, Command

from bot import database as db
from bot.config import ADMIN_IDS
from bot.locales import get_text
from bot.keyboards import profile_kb, wallet_saved_next_kb, admin_purchase_kb, balance_kb, contracts_kb
from bot.utils import format_dt, html_escape, is_erc20_wallet, is_evm_wallet, format_display_id, is_menu_command_or_button, dispatch_menu_action

router = Router()


class ProfileStates(StatesGroup):
    waiting_wallet = State()


def _wallet_label(user: dict, lang: str) -> str:
    wallet = user.get("wallet_address")
    if wallet:
        return f"✅ <code>{html_escape(wallet)}</code>\n    └─ <i>Сети: 🟡 BEP-20 / 🔷 ERC-20</i>"
    return {
        "ru": "⚠️ Не привязан (нажмите кнопку ниже)",
        "en": "⚠️ Not linked (click button below)",
        "es": "⚠️ No vinculado (presiona el botón abajo)",
    }.get(lang, "⚠️ Не привязан")


def _active_packages_text(active_packages: list[dict], lang: str) -> str:
    if not active_packages:
        return {
            "ru": "  <i>Нет активных контрактов. Откройте «🖥 Тарифы» для покупки.</i>\n",
            "en": "  <i>No active contracts. Open «🖥 Tariffs» to purchase.</i>\n",
            "es": "  <i>Sin contratos activos. Visita «🖥 Planes» para comprar.</i>\n",
        }.get(lang, "  <i>Нет активных контрактов</i>\n")

    text = ""
    for item in active_packages:
        daily_percent = item.get("daily_percent") or item.get("package_daily_percent") or 0
        accrued = item.get("total_accrued") or 0
        duration_label = {
            "ru": "⏱ Срок: <b>♾ Бессрочно (пожизненный доход)</b>",
            "en": "⏱ Term: <b>♾ Lifetime (perpetual yield)</b>",
            "es": "⏱ Duración: <b>♾ Ilimitado (de por vida)</b>",
        }.get(lang, "⏱ Срок: <b>♾ Бессрочно</b>")
        text += (
            f"  {item['package_emoji']} <b>{item['package_name']}</b>\n"
            f"  ├─ 📈 Ставка: <code>+{daily_percent:.2f}%/день</code>\n"
            f"  ├─ 💰 Начислено: <code>{accrued:,.2f} USDT</code>\n"
            f"  └─ {duration_label}\n\n"
        )
    return text



@router.message(Command("profile", "dashboard", "cabinet"), StateFilter(any_state))
@router.message(F.text.in_([get_text("ru", "btn_profile"), get_text("en", "btn_profile"), get_text("es", "btn_profile")]), StateFilter(any_state))
async def show_profile(event: Message | CallbackQuery, state: FSMContext | None = None):
    if state:
        await state.clear()
    telegram_id = event.from_user.id
    target_msg = event.message if isinstance(event, CallbackQuery) else event

    user = await db.get_user(telegram_id)
    if not user:
        if isinstance(event, CallbackQuery):
            await event.answer("❌ Профиль не найден. Нажмите /start", show_alert=True)
        else:
            await target_msg.answer("❌ Профиль не найден. Нажмите /start")
        return

    lang = user.get("language", "ru")
    active_packages = await db.get_user_active_packages(user["id"])
    spent = float(user.get("total_spent") or 0)

    if spent >= 250000:
        tier = "👑 Gran Rey de El Dorado"
    elif spent >= 100000:
        tier = "🥇 Conquistador Imperial"
    elif spent >= 50000:
        tier = "🥈 Caballero de Oro"
    else:
        tier = "🥉 Hidalgo Inversor"

    user_name_with_tier = f"{html_escape(user['full_name'])} [{tier}]"

    text = get_text(
        lang, "profile_text",
        name=user_name_with_tier,
        user_id=format_display_id(user["id"], 14250),
        balance=user["balance"],
        earned=user["total_earned"],
        spent=user["total_spent"],
        refs=user["referral_count"],
        code=user["referral_code"],
        wallet=_wallet_label(user, lang),
        packages=_active_packages_text(active_packages, lang),
    )
    await target_msg.answer(text, reply_markup=profile_kb(lang), parse_mode="HTML")
    if isinstance(event, CallbackQuery):
        await event.answer()


@router.message(Command("wallet"), StateFilter(any_state))
@router.message(F.text.in_([get_text("ru", "btn_wallet"), get_text("en", "btn_wallet"), get_text("es", "btn_wallet")]), StateFilter(any_state))
async def set_wallet_message(message: Message, state: FSMContext):
    await state.clear()
    user = await db.get_user(message.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    await state.set_state(ProfileStates.waiting_wallet)
    await state.update_data(return_package_id=None, lang=lang)
    await message.answer(get_text(lang, "wallet_prompt"), parse_mode="HTML")


@router.callback_query(F.data.startswith("profile:set_wallet"))
async def set_wallet_callback(callback: CallbackQuery, state: FSMContext):
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    parts = callback.data.split(":")
    return_package_id = int(parts[3]) if len(parts) == 4 and parts[2] == "buy" else None

    await state.set_state(ProfileStates.waiting_wallet)
    await state.update_data(return_package_id=return_package_id, lang=lang)
    await callback.message.answer(get_text(lang, "wallet_prompt"), parse_mode="HTML")
    await callback.answer()


@router.message(ProfileStates.waiting_wallet, F.text)
async def receive_wallet(message: Message, state: FSMContext):
    # If user tapped a menu button while in wallet state, redirect
    if is_menu_command_or_button(message.text):
        if await dispatch_menu_action(message, state):
            return

    user = await db.get_user(message.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    wallet = message.text.strip()

    if not is_evm_wallet(wallet):
        invalid_msg = {
            "ru": "❌ Неверный формат адреса. Отправьте адрес сетей 🟡 BEP-20 (BSC) или 🔷 ERC-20 (Ethereum) в формате <code>0x...</code> (42 символа).",
            "en": "❌ Invalid wallet format. Send a USDT address for 🟡 BEP-20 (BSC) or 🔷 ERC-20 in <code>0x...</code> format (42 characters).",
            "es": "❌ Formato de dirección no válido. Envía una dirección USDT de 🟡 BEP-20 (BSC) o 🔷 ERC-20 en formato <code>0x...</code> (42 caracteres).",
        }.get(lang, "Invalid wallet format")
        await message.answer(invalid_msg, parse_mode="HTML")
        return

    data = await state.get_data()
    return_package_id = data.get("return_package_id")
    await db.update_user_wallet(message.from_user.id, wallet)
    await state.clear()
    await message.answer(
        get_text(lang, "wallet_saved", wallet=html_escape(wallet)),
        reply_markup=wallet_saved_next_kb(return_package_id, lang),
        parse_mode="HTML",
    )

    # If user has pending orders that were waiting for wallet, notify admins that it is now ready
    if user:
        pending_purchases = await db.get_user_pending_purchases(user["id"])
        for p in pending_purchases:
            p_display = format_display_id(p["id"], 28430)
            for admin_id in ADMIN_IDS:
                try:
                    admin_notice = (
                        f"🔔 <b>Инвестор привязал кошелек выплат!</b>\n\n"
                        f"👤 {html_escape(user['full_name'])} (@{html_escape(user.get('username') or '—')})\n"
                        f"📦 Заказ #{p_display} ({html_escape(p.get('package_emoji', '📦'))} {html_escape(p.get('package_name', ''))})\n"
                        f"💳 Кошелек выплат: <code>{html_escape(wallet)}</code> ✅\n\n"
                        "Теперь заказ можно подтвердить:"
                    )
                    await message.bot.send_message(
                        admin_id,
                        admin_notice,
                        reply_markup=admin_purchase_kb(p["id"], has_wallet=True),
                        parse_mode="HTML"
                    )
                except Exception:
                    pass


@router.message(Command("balance"), StateFilter(any_state))
@router.message(F.text.in_([get_text("ru", "btn_balance"), get_text("en", "btn_balance"), get_text("es", "btn_balance")]), StateFilter(any_state))
async def show_balance(event: Message | CallbackQuery, state: FSMContext | None = None):
    if state:
        await state.clear()
    telegram_id = event.from_user.id
    target_msg = event.message if isinstance(event, CallbackQuery) else event

    user = await db.get_user(telegram_id)
    if not user:
        if isinstance(event, CallbackQuery):
            await event.answer("❌ Профиль не найден. Нажмите /start", show_alert=True)
        else:
            await target_msg.answer("❌ Профиль не найден. Нажмите /start")
        return

    lang = user.get("language", "ru")
    wallet = user.get("wallet_address")
    wallet_str = _wallet_label(user, lang)
    transactions = await db.get_user_transactions(user["id"], limit=10)
    text = get_text(
        lang, "balance_text",
        balance=user["balance"],
        earned=user["total_earned"],
        spent=user["total_spent"],
        wallet=wallet_str,
    )

    if transactions:
        for tx in transactions:
            sign = "+" if tx["amount"] > 0 else ""
            marker = "🟢" if tx["amount"] > 0 else "🔴"
            text += f"{marker} {sign}{tx['amount']:.2f} USDT — {html_escape(tx['description'])}\n"
            text += f"   <i>{format_dt(tx.get('created_at'), '%Y-%m-%d %H:%M')}</i>\n\n"
    else:
        text += get_text(lang, "no_transactions")

    await target_msg.answer(text, reply_markup=balance_kb(lang), parse_mode="HTML")
    if isinstance(event, CallbackQuery):
        await event.answer()


@router.message(Command("contracts"), StateFilter(any_state))
@router.message(F.text.in_([get_text("ru", "btn_contracts"), get_text("en", "btn_contracts"), get_text("es", "btn_contracts")]), StateFilter(any_state))
async def show_purchases(event: Message | CallbackQuery, state: FSMContext | None = None):
    if state:
        await state.clear()
    telegram_id = event.from_user.id
    target_msg = event.message if isinstance(event, CallbackQuery) else event

    user = await db.get_user(telegram_id)
    if not user:
        if isinstance(event, CallbackQuery):
            await event.answer("❌ Профиль не найден. Нажмите /start", show_alert=True)
        else:
            await target_msg.answer("❌ Профиль не найден. Нажмите /start")
        return

    lang = user.get("language", "ru")
    wallet_str = _wallet_label(user, lang)
    purchases = await db.get_user_purchases(user["id"])

    if not purchases:
        await target_msg.answer(
            get_text(lang, "contracts_empty", wallet=wallet_str),
            reply_markup=contracts_kb(lang),
            parse_mode="HTML"
        )
        if isinstance(event, CallbackQuery):
            await event.answer()
        return

    status_map = {
        "ru": {"pending": "⏳ Ожидает проверки", "confirmed": "✅ Активен", "rejected": "❌ Отклонен", "expired": "⏰ Истек"},
        "en": {"pending": "⏳ Pending", "confirmed": "✅ Active", "rejected": "❌ Rejected", "expired": "⏰ Expired"},
        "es": {"pending": "⏳ En verificación", "confirmed": "✅ Activo", "rejected": "❌ Rechazado", "expired": "⏰ Expirado"},
    }
    text = get_text(lang, "contracts_title", wallet=wallet_str)

    for purchase in purchases:
        status = status_map.get(lang, status_map["ru"]).get(purchase["status"], purchase["status"])
        daily_percent = purchase.get("daily_percent") or 0
        accrued = purchase.get("total_accrued") or 0
        text += (
            "────────────────────\n"
            f"{purchase['package_emoji']} <b>{purchase['package_name']}</b>\n"
            f"💵 {purchase['amount']:.0f} USDT | {status}\n"
            f"🏰 Daily reward: {daily_percent:.2f}% | Начислено: {accrued:.2f} USDT\n"
            f"📅 {format_dt(purchase.get('created_at'))}\n"
        )
        if purchase["status"] == "confirmed":
            text += "⏱ Срок: ♾ Бессрочно\n"
        text += "\n"

    await target_msg.answer(text, reply_markup=contracts_kb(lang), parse_mode="HTML")
    if isinstance(event, CallbackQuery):
        await event.answer()
