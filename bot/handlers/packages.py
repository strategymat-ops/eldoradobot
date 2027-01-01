from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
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

# Cached Telegram file_ids for QR images keyed by wallet address (avoids re-uploading bytes)
_QR_FILE_ID_CACHE: dict[str, str] = {}


async def _send_qr_photo(message: Message, address: str, caption: str, filename: str):
    """Send QR photo using cached Telegram file_id when available, falling back to PNG bytes."""
    cached_id = _QR_FILE_ID_CACHE.get(address)
    if cached_id:
        try:
            await message.answer_photo(cached_id, caption=caption, parse_mode="HTML")
            return
        except Exception:
            _QR_FILE_ID_CACHE.pop(address, None)

    qr_bytes = make_qr_png(address)
    sent_msg = await message.answer_photo(
        BufferedInputFile(qr_bytes, filename=filename),
        caption=caption,
        parse_mode="HTML",
    )
    if sent_msg.photo:
        _QR_FILE_ID_CACHE[address] = sent_msg.photo[-1].file_id


class PaymentStates(StatesGroup):
    waiting_proof = State()
    waiting_free_proof = State()


@router.message(Command("tariffs", "plans", "miners", "coins", "packages"), StateFilter(any_state))
@router.message(
    F.text.in_([
        get_text("ru", "btn_miners"), get_text("en", "btn_miners"), get_text("it", "btn_miners"),
        "🪙 Римские монеты", "🏛 Монеты Рима", "🖥 Тарифы", "монеты", "тарифы", "каталог",
        "🪙 Roman Coins", "🏛 Roman Coins", "🖥 Tariffs", "coins", "tariffs",
        "🪙 Monete Romane", "🏛 Monete di Roma", "🖥 Tariffe", "monete", "tariffe",
        "🖥 Planes", "planes", "🏛 Monedas Romanas",
    ]),
    StateFilter(any_state)
)
@router.message(
    F.text.func(lambda t: bool(
        t and len(t.strip().split()) <= 4 and "\n" not in t and any(
            kw in t.lower()
            for kw in ["монет", "monet", "coins", "тариф", "план", "plans", "tariffs", "tariffe", "miners"]
        )
    )),
    StateFilter(any_state)
)
async def show_packages(event: Message | CallbackQuery, state: FSMContext | None = None):
    if state:
        await state.clear()
    telegram_id = event.from_user.id
    target_msg = event.message if isinstance(event, CallbackQuery) else event
    user, packages = await asyncio.gather(db.get_user(telegram_id), db.get_packages())
    lang = user.get("language", "ru") if user else "ru"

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
            "it": "⚠️ <i>Non collegato (premi «💳 Portafoglio Payout»)</i>",
        }.get(lang, "⚠️ <i>Не привязан</i>")

    payout_label = {
        "ru": "Кошелек для ежедневных выплат",
        "en": "Daily Payout Wallet",
        "it": "Portafoglio Pagamenti Giornalieri",
    }.get(lang, "Кошелек выплат")

    text = f"{get_text(lang, 'miners_title')}\n\n💳 <b>{payout_label}:</b> {wallet_str}"
    await target_msg.answer(text, reply_markup=packages_list_kb(packages, lang), parse_mode="HTML")
    if isinstance(event, CallbackQuery):
        await event.answer()


@router.callback_query(F.data == "packages_list")
async def show_packages_callback(callback: CallbackQuery):
    user, packages = await asyncio.gather(db.get_user(callback.from_user.id), db.get_packages())
    lang = user.get("language", "ru") if user else "ru"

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
            "it": "⚠️ <i>Non collegato (premi «💳 Portafoglio Payout»)</i>",
        }.get(lang, "⚠️ <i>Не привязан</i>")

    payout_label = {
        "ru": "Кошелек для ежедневных выплат",
        "en": "Daily Payout Wallet",
        "it": "Portafoglio Pagamenti Giornalieri",
    }.get(lang, "Кошелек выплат")

    text = f"{get_text(lang, 'miners_title')}\n\n💳 <b>{payout_label}:</b> {wallet_str}"
    try:
        await callback.message.edit_text(text, reply_markup=packages_list_kb(packages, lang), parse_mode="HTML")
    except Exception:
        await callback.message.answer(text, reply_markup=packages_list_kb(packages, lang), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("pkg:"))
async def show_package_detail(callback: CallbackQuery):
    package_id = int(callback.data.split(":")[1])
    user, pkg = await asyncio.gather(db.get_user(callback.from_user.id), db.get_package(package_id))
    lang = user.get("language", "ru") if user else "ru"

    if not pkg:
        notice = {
            "ru": "🏛 Каталог монет был обновлен. Показываем актуальный список монет Рима:",
            "en": "🏛 Coin catalog has been updated. Showing current Roman coins:",
            "it": "🏛 Il catalogo delle monete è stato aggiornato. Ecco le monete attuali:",
        }.get(lang, "🏛 Каталог обновлен")
        await callback.answer(notice, show_alert=True)
        await show_packages_callback(callback)
        return

    # Split description by " / " for multi-language support
    desc_parts = pkg['description'].split(' / ')
    if lang == 'ru':
        desc = desc_parts[0] if len(desc_parts) > 0 else pkg['description']
    elif lang == 'en':
        desc = desc_parts[1] if len(desc_parts) > 1 else desc_parts[0]
    else:  # it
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
    pkg, user = await asyncio.gather(db.get_package(package_id), db.get_user(callback.from_user.id))
    lang = user.get("language", "ru") if user else "ru"

    if not pkg:
        await callback.answer("Тариф не найден", show_alert=True)
        return

    price = float(pkg.get("price") or 0)
    daily_percent = float(pkg.get("daily_percent") or 0)
    fixed_daily = float(pkg.get("fixed_daily_amount") or 0)
    referral_percent = float(pkg.get("referral_percent") or 0)

    if price <= 0 and fixed_daily > 0:
        calc_headers = {
            "ru": (
                f"🧮 <b>РАСЧЁТ ДОХОДНОСТИ — {html_escape(pkg.get('emoji', '🏺'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
                f"<blockquote>💵 <b>Стоимость:</b> <code>Бесплатно (0 USDT, фонд PancakeSwap)</code>\n"
                f"💰 <b>Единовременная выплата:</b> <code>+{fixed_daily:,.2f} USDT</code>\n"
                f"👤 <b>Лимит:</b> <code>1 раз на человека</code></blockquote>\n\n"
                "🛡 <b>Условие получения:</b>\n"
                "Наличие <b>от 500 USDT (BEP-20)</b> на вашем кошельке (подтверждается скриншотом), "
                "после чего — подключение к официальному сайту <b>PancakeSwap</b> через браузер <b>Trust Wallet</b>."
            ),
            "en": (
                f"🧮 <b>PAYOUT BREAKDOWN — {html_escape(pkg.get('emoji', '🏺'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
                f"<blockquote>💵 <b>Price:</b> <code>Free (0 USDT, PancakeSwap fund)</code>\n"
                f"💰 <b>One-time Payout:</b> <code>+{fixed_daily:,.2f} USDT</code>\n"
                f"👤 <b>Limit:</b> <code>1 time per user</code></blockquote>\n\n"
                "🛡 <b>Requirement:</b>\n"
                "Hold at least <b>500 USDT (BEP-20)</b> in your wallet (verified by screenshot), "
                "then connect to the official <b>PancakeSwap</b> site via the <b>Trust Wallet</b> browser."
            ),
            "it": (
                f"🧮 <b>RIEPILOGO PAGAMENTO — {html_escape(pkg.get('emoji', '🏺'))} {html_escape(pkg['name'])}</b> 🏛\n\n"
                f"<blockquote>💵 <b>Prezzo:</b> <code>Gratis (0 USDT, fondo PancakeSwap)</code>\n"
                f"💰 <b>Pagamento Unico:</b> <code>+{fixed_daily:,.2f} USDT</code>\n"
                f"👤 <b>Limite:</b> <code>1 volta per utente</code></blockquote>\n\n"
                "🛡 <b>Requisito:</b>\n"
                "Saldo di almeno <b>500 USDT (BEP-20)</b> nel tuo portafoglio (verificato con screenshot), "
                "poi connessione al sito ufficiale <b>PancakeSwap</b> tramite il browser di <b>Trust Wallet</b>."
            ),
        }
        text = calc_headers.get(lang, calc_headers["ru"])
        await callback.message.edit_text(text, reply_markup=calculator_back_kb(package_id, lang), parse_mode="HTML")
        await callback.answer()
        return

    daily_profit = price * daily_percent / 100
    apy_percent = daily_percent * 365
    progress = format_progress_bar(min(100.0, apy_percent / 3.65), 10)
    rate_line_ru = f"📈 <b>Дневная ставка:</b> <code>{daily_percent:.2f}%</code>\n"
    rate_line_en = f"📈 <b>Daily Yield Rate:</b> <code>{daily_percent:.2f}%</code>\n"
    rate_line_it = f"📈 <b>Rendimento Giornaliero:</b> <code>{daily_percent:.2f}%</code>\n"
    apy_block_ru = f"📈 <b>Годовая доходность (APY):</b>\n<code>{progress}</code> (+{apy_percent:.1f}% в год)\n\n"
    apy_block_en = f"📈 <b>Annual Percentage Yield (APY):</b>\n<code>{progress}</code> (+{apy_percent:.1f}% APY)\n\n"
    apy_block_it = f"📈 <b>Rendimento Annuo Percentuale (APY):</b>\n<code>{progress}</code> (+{apy_percent:.1f}% all'anno)\n\n"
    price_label_ru = f"{price:,.2f} USDT"
    price_label_en = f"{price:,.2f} USDT"
    price_label_it = f"{price:,.2f} USDT"

    weekly_profit = daily_profit * 7
    monthly_profit = daily_profit * 30
    annual_profit = daily_profit * 365

    calc_headers = {
        "ru": (
            f"🧮 <b>КАЛЬКУЛЯТОР ДОХОДНОСТИ — {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
            f"<blockquote>💵 <b>Сумма контракта:</b> <code>{price_label_ru}</code>\n"
            f"⏱ <b>Срок действия:</b> <code>♾ Бессрочно (пожизненный доход)</code>\n"
            f"{rate_line_ru}"
            f"🎁 <b>Реферальный бонус:</b> <code>{referral_percent:.0f}%</code></blockquote>\n\n"
            f"📊 <b>Прогноз начислений капитала:</b>\n"
            f"├─ 💰 За 1 день: <b>+{daily_profit:,.2f} USDT</b>\n"
            f"├─ 🗓 За 7 дней (выплаты ежедневно): <b>+{weekly_profit:,.2f} USDT</b>\n"
            f"├─ 📅 За 30 дней: <b>+{monthly_profit:,.2f} USDT</b>\n"
            f"└─ 🏆 <b>За 1 год (365 дн.):</b> <b>+{annual_profit:,.2f} USDT</b>\n\n"
            f"{apy_block_ru}"
            "<i>Все контракты бессрочны. Начисления производятся каждый день, выплаты осуществляются автоматически ежедневно в течение суток.</i>"
        ),
        "en": (
            f"🧮 <b>PROFIT CALCULATOR — {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}</b> ⚜️\n\n"
            f"<blockquote>💵 <b>Investment Amount:</b> <code>{price_label_en}</code>\n"
            f"⏱ <b>Contract Term:</b> <code>♾ Lifetime (perpetual yield)</code>\n"
            f"{rate_line_en}"
            f"🎁 <b>Referral Bonus:</b> <code>{referral_percent:.0f}%</code></blockquote>\n\n"
            f"📊 <b>Projected Returns:</b>\n"
            f"├─ 💰 Daily Profit: <b>+{daily_profit:,.2f} USDT</b>\n"
            f"├─ 🗓 7-Day Profit (Daily Payouts): <b>+{weekly_profit:,.2f} USDT</b>\n"
            f"├─ 📅 30-Day Total: <b>+{monthly_profit:,.2f} USDT</b>\n"
            f"└─ 🏆 <b>Annual Revenue (365 days):</b> <b>+{annual_profit:,.2f} USDT</b>\n\n"
            f"{apy_block_en}"
            "<i>All contracts are perpetual. Accruals and automated payouts occur daily throughout 24 hours.</i>"
        ),
        "it": (
            f"🧮 <b>CALCOLATORE DI PROFITTO — {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}</b> 🏛\n\n"
            f"<blockquote>💵 <b>Importo Investimento:</b> <code>{price_label_it}</code>\n"
            f"⏱ <b>Durata:</b> <code>♾ Illimitato (a vita)</code>\n"
            f"{rate_line_it}"
            f"🎁 <b>Bonus Referral:</b> <code>{referral_percent:.0f}%</code></blockquote>\n\n"
            f"📊 <b>Rendimento Stimato:</b>\n"
            f"├─ 💰 In 1 giorno: <b>+{daily_profit:,.2f} USDT</b>\n"
            f"├─ 🗓 In 7 giorni (pagamenti giornalieri): <b>+{weekly_profit:,.2f} USDT</b>\n"
            f"├─ 📅 In 30 giorni: <b>+{monthly_profit:,.2f} USDT</b>\n"
            f"└─ 🏆 <b>Entrate Annuali (365 giorni):</b> <b>+{annual_profit:,.2f} USDT</b>\n\n"
            f"{apy_block_it}"
            "<i>Tutti i contratti sono perpetui. Maturazione e pagamenti automatici avvengono quotidianamente entro 24 ore.</i>"
        ),
    }
    text = calc_headers.get(lang, calc_headers["ru"])
    await callback.message.edit_text(text, reply_markup=calculator_back_kb(package_id, lang), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("buy:"))
async def buy_package(callback: CallbackQuery, state: FSMContext):
    package_id = int(callback.data.split(":")[1])
    pkg, user, wallets = await asyncio.gather(
        db.get_package(package_id),
        db.get_user(callback.from_user.id),
        db.get_payment_wallets(active_only=True),
    )
    lang = user.get("language", "ru") if user else "ru"

    if not pkg or not user:
        notice = {
            "ru": "🏛 Этот контракт был обновлен. Показываем актуальные монеты Рима:",
            "en": "🏛 This contract was updated. Showing current Roman coins:",
            "it": "🏛 Questo contratto è stato aggiornato. Ecco le monete attuali:",
        }.get(lang, "🏛 Каталог обновлен")
        await callback.answer(notice, show_alert=True)
        await show_packages_callback(callback)
        return

    user_wallet = user.get("wallet_address") or ""
    if not is_evm_wallet(user_wallet):
        await callback.message.edit_text(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(package_id, lang),
            parse_mode="HTML"
        )
        await callback.answer("Сначала кошелек выплат", show_alert=True)
        return

    price = float(pkg.get("price") or 0)
    if price <= 0:
        # Temporarily disabled for testing; keep 1-time limit text unchanged.
        # if await db.has_used_free_package(user["id"], package_id):
        #     already_msg = {
        #         "ru": "⚠️ Бесплатный стартовый тариф можно активировать только 1 раз на аккаунт.",
        #         "en": "⚠️ The free starter plan can only be activated once per account.",
        #         "it": "⚠️ Il piano gratuito iniziale può essere attivato solo una volta per account.",
        #     }.get(lang, "⚠️ Бесплатный тариф доступен 1 раз.")
        #     await callback.answer(already_msg, show_alert=True)
        #     return

        purchase_id = await db.create_purchase(user["id"], package_id, 0.0)
        if not purchase_id:
            await callback.answer("Сначала привяжите кошелек выплат!", show_alert=True)
            return

        await state.set_state(PaymentStates.waiting_free_proof)
        await state.update_data(purchase_id=purchase_id, lang=lang)

        display_order_id = format_display_id(purchase_id, 28430)
        fixed_daily = float(pkg.get("fixed_daily_amount") or 0.0)
        cancel_btn = {
            "ru": "❌ Отменить",
            "en": "❌ Cancel",
            "it": "❌ Annulla",
        }.get(lang, "❌ Отменить")
        cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=cancel_btn, callback_data=f"cancel_purchase:{purchase_id}")]
        ])

        free_prompt_msg = {
            "ru": (
                f"🎁 <b>БЕСПЛАТНЫЙ ТАРИФ #{display_order_id} — ФОНД PANCAKESWAP</b> ⚜️\n\n"
                f"<blockquote>📌 <b>Монета:</b> {html_escape(pkg.get('emoji', '🏺'))} {html_escape(pkg['name'])}\n"
                f"💵 <b>Стоимость:</b> <code>0 USDT (из фонда PancakeSwap)</code>\n"
                f"💰 <b>Единовременная выплата:</b> <code>+{fixed_daily:,.2f} USDT (1 раз)</code>\n"
                f"💳 <b>Ваш кошелек выплат:</b> <code>{html_escape(user_wallet)}</code></blockquote>\n\n"
                "🛡 <b>Проверка анти-бот (обязательно):</b>\n"
                "Чтобы убедиться, что вы реальный пользователь, а не бот, на вашем привязанном кошельке "
                "должна быть сумма <b>от 500 USDT (BEP-20)</b>.\n\n"
                "📸 <b>Отправьте в этот чат скриншот вашего кошелька</b>, где видно баланс <b>500+ USDT (BEP-20)</b>.\n"
                "После проверки администратором тариф будет активирован!"
            ),
            "en": (
                f"🎁 <b>FREE STARTER PLAN #{display_order_id} — PANCAKESWAP FUND</b> ⚜️\n\n"
                f"<blockquote>📌 <b>Coin:</b> {html_escape(pkg.get('emoji', '🏺'))} {html_escape(pkg['name'])}\n"
                f"💵 <b>Price:</b> <code>0 USDT (from PancakeSwap fund)</code>\n"
                f"💰 <b>One-time Payout:</b> <code>+{fixed_daily:,.2f} USDT (1 time)</code>\n"
                f"💳 <b>Payout Wallet:</b> <code>{html_escape(user_wallet)}</code></blockquote>\n\n"
                "🛡 <b>Anti-Bot Verification (Required):</b>\n"
                "To verify that you are a real user and not a bot, your linked wallet must hold at least "
                "<b>500 USDT (BEP-20)</b>.\n\n"
                "📸 <b>Send a screenshot of your wallet</b> here showing at least <b>500 USDT (BEP-20)</b>.\n"
                "Once approved by an administrator, your coin will be activated!"
            ),
            "it": (
                f"🎁 <b>PIANO GRATUITO #{display_order_id} — FONDO PANCAKESWAP</b> 🏛\n\n"
                f"<blockquote>📌 <b>Moneta:</b> {html_escape(pkg.get('emoji', '🏺'))} {html_escape(pkg['name'])}\n"
                f"💵 <b>Prezzo:</b> <code>0 USDT (dal fondo PancakeSwap)</code>\n"
                f"💰 <b>Pagamento Unico:</b> <code>+{fixed_daily:,.2f} USDT (1 volta)</code>\n"
                f"💳 <b>Portafoglio Payout:</b> <code>{html_escape(user_wallet)}</code></blockquote>\n\n"
                "🛡 <b>Verifica Anti-Bot (Obbligatoria):</b>\n"
                "Per confermare che sei un utente reale e non un bot, il tuo portafoglio deve avere un saldo di almeno "
                "<b>500 USDT (BEP-20)</b>.\n\n"
                "📸 <b>Invia qui lo screenshot del tuo portafoglio</b> con il saldo di <b>500+ USDT (BEP-20)</b>.\n"
                "Dopo la verifica dell'amministratore, il piano verrà attivato!"
            ),
        }.get(lang)
        await callback.message.edit_text(free_prompt_msg, reply_markup=cancel_kb, parse_mode="HTML")
        await callback.answer()
        return

    bep20_wallets = [w for w in wallets if "BEP-20" in w.get("network", "") or "BSC" in w.get("network", "")]
    if not bep20_wallets and wallets:
        bep20_wallets = wallets
    if not bep20_wallets:
        await callback.answer("Кошелек оплаты пока не настроен", show_alert=True)
        await callback.message.answer(
            "⚠️ <b>Оплата временно недоступна</b>\n\n"
            "Администратор еще не настроил кошелек для приема оплаты в сети BNB Chain (BEP-20). Попробуйте чуть позже.",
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
    for w in bep20_wallets:
        wallets_text += f"\n🔸 <b>Реквизиты для перевода (USDT BEP-20):</b>\n<code>{html_escape(w['address'])}</code>\n"

    display_order_id = format_display_id(purchase_id, 28430)
    text = (
        f"🏰 <b>ИМПЕРАТОРСКИЙ СЧЕТ НА ОПЛАТУ #{display_order_id}</b> ⚜️\n\n"
        f"<blockquote>📌 <b>Тариф:</b> {html_escape(pkg.get('emoji', '📦'))} {html_escape(pkg['name'])}\n"
        f"💵 <b>Сумма к оплате:</b> <code>{price:,.2f} USDT</code>\n"
        f"🌐 <b>Сеть перевода:</b> 🟡 <b>BNB Chain (BEP-20)</b>\n"
        f"💳 <b>Ваш кошелек дивидендов:</b> <code>{html_escape(user_wallet)}</code></blockquote>\n\n"
        "⚡ <b>Адрес для перевода точной суммы:</b>\n"
        f"{wallets_text}\n"
        "✅ После отправки перевода нажмите кнопку «📸 Отправить подтверждение оплаты» ниже."
    )
    await callback.message.edit_text(text, reply_markup=payment_confirm_kb(purchase_id, bep20_wallets), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("copy_wallet:"))
async def show_wallet_address(callback: CallbackQuery):
    """Send the wallet address as a separate copyable message and QR code."""
    parts = callback.data.split(":")
    wallet_id = int(parts[1])
    purchase_id = int(parts[2]) if len(parts) > 2 else 0
    if purchase_id:
        wallet, purchase = await asyncio.gather(db.get_payment_wallet(wallet_id), db.get_purchase(purchase_id))
    else:
        wallet, purchase = await db.get_payment_wallet(wallet_id), None
    if not wallet:
        await callback.answer("Кошелёк не найден", show_alert=True)
        return

    await callback.answer("Адрес и QR-код отправляются...")
    amount_str = f"💵 <b>Сумма к оплате:</b> <code>{purchase['amount']:,.2f} USDT</code>\n" if purchase else ""

    label = "🟡 USDT (BNB Chain BEP-20)"
    await callback.message.answer(
        f"📋 <b>Адрес для перевода {html_escape(label)}</b>:\n\n"
        f"<code>{html_escape(wallet['address'])}</code>\n\n"
        f"{amount_str}"
        "<i>Нажмите на адрес выше, чтобы моментально скопировать его в буфер обмена.</i>",
        parse_mode="HTML"
    )

    try:
        caption = (
            f"🏮 <b>QR-код для оплаты: {html_escape(label)}</b>\n\n"
            f"{amount_str}"
            f"<code>{html_escape(wallet['address'])}</code>\n\n"
            "💡 <i>Отсканируйте камерой вашего криптокошелька.</i>"
        )
        await _send_qr_photo(callback.message, wallet["address"], caption, f"payment_wallet_{wallet_id}.png")
    except Exception:
        pass


@router.callback_query(F.data.startswith("show_qr:"))
async def show_wallet_qr(callback: CallbackQuery):
    """Send direct QR code photo with payment details."""
    parts = callback.data.split(":")
    wallet_id = int(parts[1])
    purchase_id = int(parts[2]) if len(parts) > 2 else 0
    if purchase_id:
        wallet, purchase = await asyncio.gather(db.get_payment_wallet(wallet_id), db.get_purchase(purchase_id))
    else:
        wallet, purchase = await db.get_payment_wallet(wallet_id), None
    if not wallet:
        await callback.answer("Кошелёк не найден", show_alert=True)
        return

    amount_str = f"💵 <b>Сумма к оплате:</b> <code>{purchase['amount']:,.2f} USDT</code>\n" if purchase else ""
    label = "USDT (BNB Chain BEP-20)"

    try:
        caption = (
            f"🏮 <b>QR-КОД ДЛЯ ОПЛАТЫ — {html_escape(label)}</b> ⚜️\n\n"
            f"🌐 <b>Сеть перевода:</b> <code>BNB Chain (BEP-20)</code>\n"
            f"{amount_str}"
            f"📋 <b>Адрес:</b>\n<code>{html_escape(wallet['address'])}</code>\n\n"
            "💡 <i>Отсканируйте камерой Binance, Bybit, OKX, Trust Wallet или MetaMask для моментального перевода точной суммы.</i>"
        )
        await callback.answer("QR-код сформирован")
        await _send_qr_photo(callback.message, wallet["address"], caption, f"qr_{wallet_id}.png")
    except Exception as e:
        await callback.answer(f"Не удалось сгенерировать QR-код: {e}", show_alert=True)


@router.callback_query(F.data.startswith("payment_address:"))
async def show_payment_address(callback: CallbackQuery):
    wallet_id_part = callback.data.split(":")[1] if ":" in callback.data else ""
    address = BEP20_USDT_WALLET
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
    purchase_id = int(callback.data.split(":")[1])
    user, purchase = await asyncio.gather(db.get_user(callback.from_user.id), db.get_purchase(purchase_id))
    lang = user.get("language", "ru") if user else "ru"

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
                f"🌐 Сеть: <b>🟡 BNB Chain (BEP-20)</b>\n"
                f"🔎 <b>Проверка в блокчейне:</b>\n"
                f"• <a href='{bep20_url}'>BscScan (BEP-20)</a>"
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


async def _handle_free_proof(message: Message, state: FSMContext, file_id: str, is_photo: bool):
    """Validate and forward the 500+ USDT BEP-20 wallet screenshot for free PancakeSwap-funded plan."""
    data = await state.get_data()
    purchase_id = data.get("purchase_id")
    lang = data.get("lang", "ru")

    if not purchase_id:
        await message.answer("Error")
        await state.clear()
        return

    purchase, user = await asyncio.gather(
        db.get_purchase(purchase_id),
        db.get_user(message.from_user.id),
    )
    if not purchase or purchase["telegram_id"] != message.from_user.id:
        await message.answer("Error")
        await state.clear()
        return

    if purchase["status"] != "pending":
        await message.answer("⚠️ Эта заявка уже была обработана.")
        await state.clear()
        return

    user_wallet = user.get("wallet_address") or "" if user else ""
    if not is_evm_wallet(user_wallet):
        pkg_id = purchase.get("package_id") or 1
        await message.answer(
            get_text(lang, "wallet_required"),
            reply_markup=wallet_required_kb(pkg_id, lang),
            parse_mode="HTML"
        )
        return

    await db.update_purchase_proof(purchase_id, file_id)
    display_id = format_display_id(purchase_id, 28430)
    fixed_daily = float(purchase.get("package_fixed_daily_amount") or 0.0)

    sent_msg = {
        "ru": (
            f"✅ <b>Скриншот принят на проверку (#{display_id})</b>\n\n"
            "Администратор проверит наличие <b>500+ USDT (BEP-20)</b> на вашем кошельке. "
            "После подтверждения бесплатный тариф из фонда PancakeSwap будет активирован!"
        ),
        "en": (
            f"✅ <b>Screenshot submitted for review (#{display_id})</b>\n\n"
            "An administrator will verify your <b>500+ USDT (BEP-20)</b> wallet balance. "
            "Once approved, your free plan from our PancakeSwap fund will be activated!"
        ),
        "it": (
            f"✅ <b>Screenshot inviato per la verifica (#{display_id})</b>\n\n"
            "L'amministratore verificherà il saldo di <b>500+ USDT (BEP-20)</b> sul tuo portafoglio. "
            "Dopo la conferma, il piano gratuito dal fondo PancakeSwap verrà attivato!"
        ),
    }.get(lang)
    await message.answer(sent_msg, parse_mode="HTML")

    admin_caption = (
        f"🎁 <b>ЗАЯВКА НА БЕСПЛАТНЫЙ ТАРИФ #{display_id}</b> (Фонд PancakeSwap)\n\n"
        f"👤 Пользователь: {html_escape(purchase['user_name'])} (@{html_escape(purchase['username'] or '—')})\n"
        f"🆔 TG ID: <code>{message.from_user.id}</code>\n"
        f"💻 Монета: {html_escape(purchase['package_emoji'])} {html_escape(purchase['package_name'])}\n"
        f"💵 Стоимость: <b>0 USDT</b> (единовременная выплата: <b>+{fixed_daily:,.2f} USDT</b>)\n"
        f"💳 Кошелек выплат: <code>{html_escape(user_wallet)}</code> ✅\n\n"
        "🛡 <i>Проверьте на скриншоте баланс от 500 USDT (BEP-20):</i>"
    )
    for admin_id in ADMIN_IDS:
        try:
            if is_photo:
                await message.bot.send_photo(
                    admin_id,
                    photo=file_id,
                    caption=admin_caption,
                    reply_markup=admin_purchase_kb(purchase_id, has_wallet=True),
                    parse_mode="HTML"
                )
            else:
                await message.bot.send_document(
                    admin_id,
                    document=file_id,
                    caption=admin_caption,
                    reply_markup=admin_purchase_kb(purchase_id, has_wallet=True),
                    parse_mode="HTML"
                )
        except Exception:
            pass

    await state.clear()


@router.message(PaymentStates.waiting_free_proof, F.photo)
async def receive_free_proof_photo(message: Message, state: FSMContext):
    await _handle_free_proof(message, state, message.photo[-1].file_id, is_photo=True)


@router.message(PaymentStates.waiting_free_proof, F.document)
async def receive_free_proof_doc(message: Message, state: FSMContext):
    await _handle_free_proof(message, state, message.document.file_id, is_photo=False)


@router.message(PaymentStates.waiting_free_proof)
async def invalid_free_proof(message: Message, state: FSMContext):
    if message.text and is_menu_command_or_button(message.text):
        if await dispatch_menu_action(message, state):
            return
    data = await state.get_data()
    lang = data.get("lang", "ru")
    msg = {
        "ru": "📸 Пожалуйста, отправьте <b>скриншот вашего кошелька</b>, где видно баланс от <b>500 USDT (BEP-20)</b>.",
        "en": "📸 Please send a <b>screenshot of your wallet</b> showing at least <b>500 USDT (BEP-20)</b>.",
        "it": "📸 Invia uno <b>screenshot del tuo portafoglio</b> con almeno <b>500 USDT (BEP-20)</b>.",
    }.get(lang)
    await message.answer(msg, parse_mode="HTML")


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
