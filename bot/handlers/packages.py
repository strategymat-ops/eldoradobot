from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.types.input_file import BufferedInputFile
import asyncio
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, any_state
from aiogram.filters import StateFilter, Command

from bot import database as db
from bot.config import ADMIN_IDS, ERC20_USDT_WALLET, BEP20_USDT_WALLET
from bot.keyboards import (
    packages_list_kb,
    package_detail_kb,
    calculator_back_kb,
    payment_confirm_kb,
    admin_purchase_kb,
    wallet_required_kb,
)
from bot.locales import get_text
from bot.services.qrcode_tools import make_qr_png
from bot.utils import html_escape, is_erc20_wallet, is_evm_wallet, get_explorer_tx_url, format_progress_bar, format_display_id, is_menu_command_or_button, dispatch_menu_action

router = Router()


class PaymentStates(StatesGroup):
    waiting_proof = State()


@router.message(Command("tariffs", "plans", "miners"), StateFilter(any_state))
@router.message(F.text.in_([get_text("ru", "btn_miners"), get_text("en", "btn_miners"), get_text("es", "btn_miners")]), StateFilter(any_state))
async def show_packages(event: Message | CallbackQuery, state: FSMContext | None = None):
    if state:
        await state.clear()
    telegram_id = event.from_user.id
    target_msg = event.message if isinstance(event, CallbackQuery) else event
    user = await db.get_user(telegram_id)
    lang = user.get("language", "ru") if user else "ru"
    
    packages = await db.get_packages()
    if not packages:
        await target_msg.answer("😔")
        if isinstance(event, CallbackQuery):
            await event.answer()
        return

    wallet = user.get("wallet_address") if user else None
    if wallet:
        wallet_str = f"<code>{wallet}</code> ✅"
    else:
        wallet_str = {
            "ru": "⚠️ <i>Не привязан (нажмите «💳 Кошелек выплат» для привязки)</i>",
            "en": "⚠️ <i>Not linked (click «💳 Payout Wallet» to link)</i>",
            "es": "⚠️ <i>No vinculada (haz clic en «💳 Billetera de Cobro»)</i>",
        }.get(lang, "⚠️ <i>Не привязан</i>")

    payout_label = {
        "ru": "Кошелек для ежедневных выплат",
        "en": "Daily Payout Wallet",
        "es": "Billetera de Cobro Diario",
    }.get(lang, "Кошелек выплат")

    text = f"{get_text(lang, 'miners_title')}\n\n💳 <b>{payout_label}:</b> {wallet_str}"
    await target_msg.answer(text, reply_markup=packages_list_kb(packages, lang), parse_mode="HTML")
    if isinstance(event, CallbackQuery):
        await event.answer()


@router.callback_query(F.data == "packages_list")
async def show_packages_callback(callback: CallbackQuery):
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    
    packages = await db.get_packages()
    if not packages:
        await callback.answer("😔", show_alert=True)
        return

    wallet = user.get("wallet_address") if user else None
    if wallet:
        wallet_str = f"<code>{wallet}</code> ✅"
    else:
        wallet_str = {
            "ru": "⚠️ <i>Не привязан (нажмите «💳 Кошелек выплат» для привязки)</i>",
            "en": "⚠️ <i>Not linked (click «💳 Payout Wallet» to link)</i>",
            "es": "⚠️ <i>No vinculada (haz clic en «💳 Billetera de Cobro»)</i>",
        }.get(lang, "⚠️ <i>Не привязан</i>")

    payout_label = {
        "ru": "Кошелек для ежедневных выплат",
        "en": "Daily Payout Wallet",
        "es": "Billetera de Cobro Diario",
    }.get(lang, "Кошелек выплат")

    text = f"{get_text(lang, 'miners_title')}\n\n💳 <b>{payout_label}:</b> {wallet_str}"
    try:
        await callback.message.edit_text(text, reply_markup=packages_list_kb(packages, lang), parse_mode="HTML")
    except Exception:
        await callback.message.answer(text, reply_markup=packages_list_kb(packages, lang), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("pkg:"))
async def show_package_detail(callback: CallbackQuery):
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    
    package_id = int(callback.data.split(":")[1])
    pkg = await db.get_package(package_id)

    if not pkg:
        await callback.answer("Error", show_alert=True)
        return

    # Split description by " / " for multi-language support
    desc_parts = pkg['description'].split(' / ')
    if lang == 'ru':
        desc = desc_parts[0] if len(desc_parts) > 0 else pkg['description']
    elif lang == 'en':
        desc = desc_parts[1] if len(desc_parts) > 1 else desc_parts[0]
    else:  # es
        desc = desc_parts[2] if len(desc_parts) > 2 else desc_parts[-1]

    text = get_text(
        lang, "miner_detail",
        name=f"{pkg['emoji']} {pkg['name']}",
        desc=desc,
        features=pkg['features'],
        days=pkg['duration_days'],
        price=pkg['price']
    )

    user_wallet = user.get("wallet_address") or "" if user else ""
    has_wallet = is_evm_wallet(user_wallet)
    if has_wallet:
        text += get_text(lang, "wallet_status_bound", wallet=html_escape(user_wallet))
    else:
        text += get_text(lang, "wallet_status_unbound")

    await callback.message.edit_text(
        text,
        reply_markup=package_detail_kb(package_id, lang, has_wallet=has_wallet),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("calc:"))
async def calculate_roi(callback: CallbackQuery):
    package_id = int(callback.data.split(":")[1])
    pkg = await db.get_package(package_id)
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"

    if not pkg:
        await callback.answer("Тариф не найден", show_alert=True)
        return

    price = float(pkg.get("price") or 0)
    daily_percent = float(pkg.get("daily_percent") or 0)
    referral_percent = float(pkg.get("referral_percent") or 0)

    daily_profit = price * daily_percent / 100
    weekly_profit = daily_profit * 7
    monthly_profit = daily_profit * 30
    annual_profit = daily_profit * 365
    apy_percent = daily_percent * 365

    progress = format_progress_bar(min(100.0, apy_percent / 3.65), 10)

    calc_headers = {
        "ru": (
            f"🧮 <b>КАЛЬКУЛЯТОР ДОХОДНОСТИ — {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
            f"<blockquote>💵 <b>Сумма контракта:</b> <code>{price:,.2f} USDT</code>\n"
            f"⏱ <b>Срок действия:</b> <code>♾ Бессрочно (пожизненный доход)</code>\n"
            f"📈 <b>Дневная ставка:</b> <code>{daily_percent:.2f}%</code>\n"
            f"🎁 <b>Реферальный бонус:</b> <code>{referral_percent:.0f}%</code></blockquote>\n\n"
            f"📊 <b>Прогноз начислений капитала:</b>\n"
            f"├─ 💰 За 1 день: <b>+{daily_profit:,.2f} USDT</b>\n"
            f"├─ 🗓 За 7 дней (выплаты ежедневно): <b>+{weekly_profit:,.2f} USDT</b>\n"
            f"├─ 📅 За 30 дней: <b>+{monthly_profit:,.2f} USDT</b>\n"
            f"└─ 🏆 <b>За 1 год (365 дн.):</b> <b>+{annual_profit:,.2f} USDT</b>\n\n"
            f"📈 <b>Годовая доходность (APY):</b>\n"
            f"<code>{progress}</code> (+{apy_percent:.1f}% в год)\n\n"
            "<i>Все контракты бессрочны. Начисления производятся каждый день, выплаты осуществляются автоматически ежедневно в течение суток.</i>"
        ),
        "en": (
            f"🧮 <b>PROFIT CALCULATOR — {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
            f"<blockquote>💵 <b>Investment Amount:</b> <code>{price:,.2f} USDT</code>\n"
            f"⏱ <b>Contract Term:</b> <code>♾ Lifetime (perpetual yield)</code>\n"
            f"📈 <b>Daily Yield Rate:</b> <code>{daily_percent:.2f}%</code>\n"
            f"🎁 <b>Referral Bonus:</b> <code>{referral_percent:.0f}%</code></blockquote>\n\n"
            f"📊 <b>Projected Returns:</b>\n"
            f"├─ 💰 Daily Profit: <b>+{daily_profit:,.2f} USDT</b>\n"
            f"├─ 🗓 7-Day Profit (Daily Payouts): <b>+{weekly_profit:,.2f} USDT</b>\n"
            f"├─ 📅 30-Day Total: <b>+{monthly_profit:,.2f} USDT</b>\n"
            f"└─ 🏆 <b>Annual Revenue (365 days):</b> <b>+{annual_profit:,.2f} USDT</b>\n\n"
            f"📈 <b>Annual Percentage Yield (APY):</b>\n"
            f"<code>{progress}</code> (+{apy_percent:.1f}% APY)\n\n"
            "<i>All contracts are perpetual. Accruals and automated payouts occur daily throughout 24 hours.</i>"
        ),
        "es": (
            f"🧮 <b>CALCULADORA DE GANANCIAS — {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
            f"<blockquote>💵 <b>Monto de Inversión:</b> <code>{price:,.2f} USDT</code>\n"
            f"⏱ <b>Duración:</b> <code>♾ Ilimitado (de por vida)</code>\n"
            f"📈 <b>Rendimiento Diario:</b> <code>{daily_percent:.2f}%</code>\n"
            f"🎁 <b>Bono de Afiliado:</b> <code>{referral_percent:.0f}%</code></blockquote>\n\n"
            f"📊 <b>Proyección de Rendimientos:</b>\n"
            f"├─ 💰 Por 1 día: <b>+{daily_profit:,.2f} USDT</b>\n"
            f"├─ 🗓 En 7 días (pagos diarios): <b>+{weekly_profit:,.2f} USDT</b>\n"
            f"├─ 📅 Por 30 días: <b>+{monthly_profit:,.2f} USDT</b>\n"
            f"└─ 🏆 <b>Ingreso Anual (365 días):</b> <b>+{annual_profit:,.2f} USDT</b>\n\n"
            f"📈 <b>Rendimiento Anual (APY):</b>\n"
            f"<code>{progress}</code> (+{apy_percent:.1f}% al año)\n\n"
            "<i>Contratos perpetuos. Rendimiento diario y pagos automáticos todos los días durante las 24 horas.</i>"
        ),
    }
    text = calc_headers.get(lang, calc_headers["ru"])
    await callback.message.edit_text(text, reply_markup=calculator_back_kb(package_id, lang), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("buy:"))
async def buy_package(callback: CallbackQuery, state: FSMContext):
    package_id = int(callback.data.split(":")[1])
    pkg = await db.get_package(package_id)
    user = await db.get_user(callback.from_user.id)

    if not pkg or not user:
        await callback.answer("Error", show_alert=True)
        return

    lang = user.get("language", "ru")
    user_wallet = user.get("wallet_address") or ""
    if not is_evm_wallet(user_wallet):
        await callback.message.edit_text(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(package_id, lang),
            parse_mode="HTML"
        )
        await callback.answer("Сначала кошелек выплат", show_alert=True)
        return

    # Load active payment wallets from DB
    wallets = await db.get_payment_wallets(active_only=True)
    if not wallets:
        await callback.answer("Кошелек оплаты пока не настроен", show_alert=True)
        await callback.message.answer(
            "⚠️ <b>Оплата временно недоступна</b>\n\n"
            "Администратор еще не настроил кошельки для приема оплаты. Попробуйте чуть позже.",
            parse_mode="HTML"
        )
        return

    # Create purchase record (requires linked wallet)
    purchase_id = await db.create_purchase(user["id"], package_id, pkg["price"])
    if not purchase_id:
        await callback.message.edit_text(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(package_id, lang),
            parse_mode="HTML"
        )
        await callback.answer("Сначала привяжите кошелек выплат!", show_alert=True)
        return

    price = pkg["price"]

    # Build wallet list for message
    wallets_text = ""
    for w in wallets:
        label = w.get("label") or w.get("network", "")
        net = w.get("network", "")
        wallets_text += f"\n🔸 <b>{html_escape(label)}</b> ({html_escape(net)}):\n<code>{html_escape(w['address'])}</code>\n"

    display_order_id = format_display_id(purchase_id, 28430)
    text = (
        f"🏰 <b>ИМПЕРАТОРСКИЙ СЧЕТ НА ОПЛАТУ #{display_order_id}</b> ⚜️\n\n"
        f"<blockquote>📌 <b>Тариф:</b> {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}\n"
        f"💵 <b>Сумма к оплате:</b> <code>{price:,.2f} USDT</code>\n"
        f"💳 <b>Ваш кошелек дивидендов:</b> <code>{html_escape(user_wallet)}</code></blockquote>\n\n"
        "⚡ <b>Выберите сеть для перевода точной суммы:</b>\n"
        f"{wallets_text}\n"
        "💡 <i>Рекомендуем использовать 🟡 <b>BEP-20 (BNB Smart Chain)</b> — минимальная комиссия сети (~$0.15).</i>\n\n"
        "✅ После отправки перевода нажмите кнопку «📸 Отправить подтверждение оплаты» ниже."
    )
    await callback.message.edit_text(text, reply_markup=payment_confirm_kb(purchase_id, wallets), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("copy_wallet:"))
async def show_wallet_address(callback: CallbackQuery):
    """Send the wallet address as a separate copyable message and QR code."""
    parts = callback.data.split(":")
    wallet_id = int(parts[1])
    purchase_id = int(parts[2]) if len(parts) > 2 else 0
    wallet = await db.get_payment_wallet(wallet_id)
    if not wallet:
        await callback.answer("Кошелёк не найден", show_alert=True)
        return

    purchase = await db.get_purchase(purchase_id) if purchase_id else None
    amount_str = f"💵 <b>Сумма к оплате:</b> <code>{purchase['amount']:,.2f} USDT</code>\n" if purchase else ""

    label = wallet.get("label") or wallet.get("network", "")
    net = wallet.get("network", "")
    await callback.message.answer(
        f"📋 <b>Адрес для перевода {html_escape(label)}</b> ({html_escape(net)}):\n\n"
        f"<code>{html_escape(wallet['address'])}</code>\n\n"
        f"{amount_str}"
        "<i>Нажмите на адрес выше, чтобы моментально скопировать его в буфер обмена.</i>",
        parse_mode="HTML"
    )

    try:
        qr_bytes = make_qr_png(wallet["address"])
        caption = (
            f"🏮 <b>QR-код для оплаты: {html_escape(label)} ({html_escape(net)})</b>\n\n"
            f"{amount_str}"
            f"<code>{html_escape(wallet['address'])}</code>\n\n"
            "💡 <i>Отсканируйте камерой вашего криптокошелька.</i>"
        )
        await callback.message.answer_photo(
            BufferedInputFile(qr_bytes, filename=f"payment_wallet_{wallet_id}.png"),
            caption=caption,
            parse_mode="HTML",
        )
    except Exception:
        pass
    await callback.answer("Адрес и QR-код отправлены")


@router.callback_query(F.data.startswith("show_qr:"))
async def show_wallet_qr(callback: CallbackQuery):
    """Send direct QR code photo with payment details."""
    parts = callback.data.split(":")
    wallet_id = int(parts[1])
    purchase_id = int(parts[2]) if len(parts) > 2 else 0
    wallet = await db.get_payment_wallet(wallet_id)
    if not wallet:
        await callback.answer("Кошелёк не найден", show_alert=True)
        return

    purchase = await db.get_purchase(purchase_id) if purchase_id else None
    amount_str = f"💵 <b>Сумма к оплате:</b> <code>{purchase['amount']:,.2f} USDT</code>\n" if purchase else ""

    label = wallet.get("label") or wallet.get("network", "")
    net = wallet.get("network", "")

    try:
        qr_bytes = make_qr_png(wallet["address"])
        caption = (
            f"🏮 <b>QR-КОД ДЛЯ ОПЛАТЫ — {html_escape(label)}</b> ⚜️\n\n"
            f"🌐 <b>Сеть перевода:</b> <code>{html_escape(net)}</code>\n"
            f"{amount_str}"
            f"📋 <b>Адрес:</b>\n<code>{html_escape(wallet['address'])}</code>\n\n"
            "💡 <i>Отсканируйте камерой Binance, Bybit, OKX, Trust Wallet или MetaMask для моментального перевода точной суммы.</i>"
        )
        await callback.message.answer_photo(
            BufferedInputFile(qr_bytes, filename=f"qr_{wallet_id}.png"),
            caption=caption,
            parse_mode="HTML",
        )
        await callback.answer("QR-код сформирован")
    except Exception as e:
        logger.error("QR generation error: %s", e)
        await callback.answer("Не удалось сгенерировать QR-код. Скопируйте адрес вручную.", show_alert=True)


@router.callback_query(F.data.startswith("payment_address:"))
async def show_payment_address(callback: CallbackQuery):
    wallet_id_part = callback.data.split(":")[1] if ":" in callback.data else ""
    address = ERC20_USDT_WALLET
    if wallet_id_part and wallet_id_part.isdigit():
        w = await db.get_payment_wallet(int(wallet_id_part))
        if w and w.get("address"):
            address = w["address"]
    if not address:
        active_wallets = await db.get_payment_wallets(active_only=True)
        if active_wallets:
            address = active_wallets[0]["address"]

    await callback.message.answer(
        "📋 <b>USDT address</b>\n\n"
        f"<code>{html_escape(address)}</code>",
        parse_mode="HTML",
    )
    await callback.answer("Адрес отправлен отдельным сообщением")


@router.callback_query(F.data.startswith("send_proof:"))
async def request_payment_proof(callback: CallbackQuery, state: FSMContext):
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    purchase_id = int(callback.data.split(":")[1])
    purchase = await db.get_purchase(purchase_id)

    if not purchase:
        await callback.answer("Заказ не найден", show_alert=True)
        return
    if purchase["telegram_id"] != callback.from_user.id:
        await callback.answer("Доступ запрещен", show_alert=True)
        return
    if purchase["status"] != "pending":
        await callback.answer("Этот заказ уже обработан", show_alert=True)
        return

    user_wallet = user.get("wallet_address") or "" if user else ""
    if not is_evm_wallet(user_wallet):
        pkg_id = purchase.get("package_id") if purchase else 1
        await callback.message.edit_text(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(pkg_id, lang),
            parse_mode="HTML"
        )
        await callback.answer("Сначала привяжите кошелек выплат!", show_alert=True)
        return

    await state.set_state(PaymentStates.waiting_proof)
    await state.update_data(purchase_id=purchase_id, lang=lang)

    await callback.message.answer(
        get_text(lang, "send_proof"),
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(PaymentStates.waiting_proof, F.photo)
async def receive_payment_proof_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    purchase_id = data.get("purchase_id")
    lang = data.get("lang", "ru")

    if not purchase_id:
        await message.answer("Error")
        await state.clear()
        return

    purchase = await db.get_purchase(purchase_id)
    if not purchase or purchase["telegram_id"] != message.from_user.id:
        await message.answer("Error")
        await state.clear()
        return

    if purchase["status"] != "pending":
        await message.answer("⚠️ Этот заказ уже был обработан.")
        await state.clear()
        return

    user = await db.get_user(message.from_user.id)
    user_wallet = user.get("wallet_address") or "" if user else ""
    if not is_evm_wallet(user_wallet):
        pkg_id = purchase.get("package_id") if purchase else 1
        await message.answer(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(pkg_id, lang),
            parse_mode="HTML"
        )
        return

    file_id = message.photo[-1].file_id
    await db.update_purchase_proof(purchase_id, file_id)
    display_id = format_display_id(purchase_id, 28430)

    await message.answer(
        get_text(lang, "proof_received", id=display_id),
        parse_mode="HTML"
    )

    # Notify admins
    for admin_id in ADMIN_IDS:
        try:
            admin_text = get_text(
                "ru", "admin_notify",
                user_name=html_escape(purchase['user_name']),
                username=html_escape(purchase['username'] or '—'),
                package_name=f"{purchase['package_emoji']} {purchase['package_name']}",
                amount=purchase['amount'],
                id=display_id
            )
            admin_text += f"\n💳 <b>Кошелек выплат:</b> <code>{html_escape(user_wallet)}</code> ✅"
            await message.bot.send_photo(
                admin_id,
                photo=file_id,
                caption=admin_text,
                reply_markup=admin_purchase_kb(purchase_id, has_wallet=True),
                parse_mode="HTML"
            )
        except Exception:
            pass

    await state.clear()


@router.message(PaymentStates.waiting_proof, F.document)
async def receive_payment_proof_doc(message: Message, state: FSMContext):
    data = await state.get_data()
    purchase_id = data.get("purchase_id")
    lang = data.get("lang", "ru")

    if not purchase_id:
        await message.answer("Error")
        await state.clear()
        return

    purchase = await db.get_purchase(purchase_id)
    if not purchase or purchase["telegram_id"] != message.from_user.id:
        await message.answer("Error")
        await state.clear()
        return

    if purchase["status"] != "pending":
        await message.answer("⚠️ Этот заказ уже был обработан.")
        await state.clear()
        return

    user = await db.get_user(message.from_user.id)
    user_wallet = user.get("wallet_address") or "" if user else ""
    if not is_evm_wallet(user_wallet):
        pkg_id = purchase.get("package_id") if purchase else 1
        await message.answer(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(pkg_id, lang),
            parse_mode="HTML"
        )
        return

    file_id = message.document.file_id
    await db.update_purchase_proof(purchase_id, file_id)
    display_id = format_display_id(purchase_id, 28430)

    await message.answer(
        get_text(lang, "proof_received", id=display_id),
        parse_mode="HTML"
    )

    for admin_id in ADMIN_IDS:
        try:
            admin_text = get_text(
                "ru", "admin_notify",
                user_name=html_escape(purchase['user_name']),
                username=html_escape(purchase['username'] or '—'),
                package_name=f"{purchase['package_emoji']} {purchase['package_name']}",
                amount=purchase['amount'],
                id=display_id
            )
            admin_text += f"\n💳 <b>Кошелек выплат:</b> <code>{html_escape(user_wallet)}</code> ✅"
            await message.bot.send_document(
                admin_id,
                document=file_id,
                caption=admin_text,
                reply_markup=admin_purchase_kb(purchase_id, has_wallet=True),
                parse_mode="HTML"
            )
        except Exception:
            pass

    await state.clear()


@router.message(PaymentStates.waiting_proof, F.text)
async def receive_payment_proof_text(message: Message, state: FSMContext):
    # If user tapped a menu button while in payment proof state, redirect
    if is_menu_command_or_button(message.text):
        if await dispatch_menu_action(message, state):
            return

    data = await state.get_data()
    purchase_id = data.get("purchase_id")
    lang = data.get("lang", "ru")

    if not purchase_id:
        await message.answer("Error")
        await state.clear()
        return

    purchase = await db.get_purchase(purchase_id)
    if not purchase or purchase["telegram_id"] != message.from_user.id:
        await message.answer("Error")
        await state.clear()
        return

    if purchase["status"] != "pending":
        await message.answer("⚠️ Этот заказ уже был обработан.")
        await state.clear()
        return

    user = await db.get_user(message.from_user.id)
    user_wallet = user.get("wallet_address") or "" if user else ""
    if not is_evm_wallet(user_wallet):
        pkg_id = purchase.get("package_id") if purchase else 1
        await message.answer(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(pkg_id, lang),
            parse_mode="HTML"
        )
        return

    txid = message.text.strip()
    required_amount = float(purchase["amount"])

    # Check if user accidentally typed an amount instead of TxID
    try:
        entered_amount = float(txid.replace(",", ".").replace(" ", ""))
        if entered_amount < required_amount * 0.99:  # allow 1% tolerance for fees
            await message.answer(
                f"⚠️ <b>Недостаточная сумма!</b>\n\n"
                f"Требуется: <code>{required_amount:,.2f} USDT</code>\n"
                f"Указано: <code>{entered_amount:,.2f} USDT</code>\n\n"
                f"Пожалуйста, переведите <b>ровно {required_amount:,.2f} USDT</b> и отправьте TxID или скриншот.",
                parse_mode="HTML"
            )
            return  # don't clear state, wait for correct submission
    except ValueError:
        pass  # It's a real TxID string, not a number

    await db.update_purchase_proof(purchase_id, f"txid:{txid}")
    display_id = format_display_id(purchase_id, 28430)

    await message.answer(
        get_text(lang, "proof_received", id=display_id),
        parse_mode="HTML"
    )

    for admin_id in ADMIN_IDS:
        try:
            bep20_url = get_explorer_tx_url(txid, "BEP-20")
            erc20_url = get_explorer_tx_url(txid, "ERC-20")
            admin_text = get_text(
                "ru", "admin_notify",
                user_name=html_escape(purchase['user_name']),
                username=html_escape(purchase['username'] or '—'),
                package_name=f"{purchase['package_emoji']} {purchase['package_name']}",
                amount=purchase['amount'],
                id=display_id
            )
            admin_text += f"\n💳 <b>Кошелек выплат:</b> <code>{html_escape(user_wallet)}</code> ✅"
            msg = (
                f"{admin_text}\n\n"
                f"🔗 TxID: <code>{html_escape(txid)}</code>\n"
                f"🔎 <b>Проверка в блокчейне:</b>\n"
                f"• <a href='{bep20_url}'>BscScan (BEP-20)</a>\n"
                f"• <a href='{erc20_url}'>Etherscan (ERC-20)</a>"
            )
            await message.bot.send_message(
                admin_id,
                msg,
                reply_markup=admin_purchase_kb(purchase_id, has_wallet=True),
                parse_mode="HTML"
            )
        except Exception:
            pass

    await state.clear()


@router.message(PaymentStates.waiting_proof)
async def invalid_proof(message: Message, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang", "ru")
    await message.answer(
        get_text(lang, "invalid_proof"),
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("cancel_purchase:"))
async def cancel_purchase(callback: CallbackQuery, state: FSMContext):
    purchase_id = int(callback.data.split(":")[1])
    purchase = await db.get_purchase(purchase_id)
    if not purchase:
        await callback.answer("Заказ не найден", show_alert=True)
        return
    if purchase["telegram_id"] != callback.from_user.id:
        await callback.answer("Доступ запрещен", show_alert=True)
        return
    if purchase["status"] != "pending":
        await callback.answer("Этот заказ уже обработан", show_alert=True)
        return

    await db.reject_purchase(purchase_id, "Отменено пользователем")
    await state.clear()

    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"
    display_id = format_display_id(purchase_id, 28430)

    try:
        await callback.message.edit_text(
            get_text(lang, "purchase_cancelled", id=display_id),
            parse_mode="HTML"
        )
    except Exception:
        await callback.message.answer(
            get_text(lang, "purchase_cancelled", id=display_id),
            parse_mode="HTML"
        )
    await callback.answer("Заказ отменён")
