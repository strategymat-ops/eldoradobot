from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, any_state
from aiogram.filters import StateFilter, Command
from bot import database as db
from bot.keyboards import referral_kb
from bot.locales import get_text
from bot.utils import format_dt, html_escape, format_display_id, is_menu_command_or_button, dispatch_menu_action

router = Router()


# ─── FSM for referral calculator ───────────────────────────────────────────

class CalcStates(StatesGroup):
    waiting_amount = State()


# ─── Main referral page ─────────────────────────────────────────────────────

@router.message(Command("referral", "ref", "invite"), StateFilter(any_state))
@router.message(
    F.text.in_([
        get_text("ru", "btn_referral"), get_text("en", "btn_referral"), get_text("it", "btn_referral"),
        "🤝 Пригласить патрициев", "🤝 Invite Patricians", "🤝 Invita Patrizi",
        "🔗 Партнёрская программа", "🔗 Партнерская программа", "🔗 Affiliate Program", "🔗 Programma di Affiliazione",
        "🤝 Пригласить и заработать", "🤝 Invite & Earn", "🤝 Invita e Guadagna", "🤝 Invitar y ganar",
        "рефералы", "партнерка", "партнёрка", "патриции", "referral", "invite",
    ]),
    StateFilter(any_state)
)
@router.message(
    F.text.func(lambda t: bool(
        t and len(t.strip().split()) <= 4 and "\n" not in t and any(
            kw in t.lower()
            for kw in ["пригласить", "патрици", "patrician", "patrizi", "партнёр", "партнер", "referral", "affiliate", "afiliados", "invitar", "invita", "affiliazione"]
        )
    )),
    StateFilter(any_state)
)
@router.callback_query(F.data.in_(["menu:referral", "referral", "ref_main", "open_referral"]))
async def show_referral_program(event: Message | CallbackQuery, state: FSMContext | None = None):
    if state:
        await state.clear()

    is_cb = isinstance(event, CallbackQuery)
    user_id = event.from_user.id
    message = event.message if is_cb else event

    user = await db.get_user(user_id)
    if not user:
        if is_cb:
            await event.answer("❌ Профиль не найден. Нажмите /start", show_alert=True)
        else:
            await message.answer("❌ Профиль не найден. Нажмите /start")
        return

    bot_info = await event.bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{user['referral_code']}"
    settings = await db.get_referral_settings()
    stats = await db.get_referral_stats(user["id"])

    lang = user.get("language", "ru")

    total_invested = float(stats.get("total_referral_invested") or 0)
    total_bonus = float(stats.get("total_bonus_earned") or 0)
    ref_count = int(stats.get("referral_count") or 0)
    wallet_raw = user.get("wallet_address") or ""
    wallet_str = f"<code>{html_escape(wallet_raw)}</code> ✅" if wallet_raw else {
        "ru": "⚠️ <i>Не привязан (раздел «💳 Кошелек выплат»)</i>",
        "en": "⚠️ <i>Not linked (see «💳 Payout Wallet»)</i>",
        "it": "⚠️ <i>Non collegato (vedi «💳 Portafoglio Payout»)</i>",
    }.get(lang, "⚠️ <i>Не привязан</i>")

    # Build rich referral text with stats
    if lang == "en":
        headline = settings.get("headline_en") or settings.get("headline_ru", "🔗 <b>AFFILIATE PROGRAM IMPERIUM ROMANUM</b> 🏛")
        text = (
            f"{headline}\n\n"
            f"<blockquote>"
            f"💡 <b>How it works:</b>\n"
            f"You invite a friend → they buy any contract → <b>you receive 10% of their purchase amount</b>. "
            f"The invited partner still receives their full 15% daily yield — the bonus comes from the platform.\n"
            f"</blockquote>\n\n"
            f"📊 <b>Your Referral Stats:</b>\n"
            f"├─ 👥 Partners invited: <b>{ref_count}</b>\n"
            f"├─ 💰 Total invested by partners: <b>{total_invested:.2f} USDT</b>\n"
            f"├─ 🎁 Your referral bonuses earned: <b>{total_bonus:.2f} USDT</b>\n"
            f"├─ 💳 <b>Payout Wallet:</b> {wallet_str}\n"
            f"└─ 🎟 Your code: <code>{user['referral_code']}</code>\n\n"
            f"🔗 <b>Your referral link:</b>\n<code>{ref_link}</code>\n\n"
            f"<i>💡 Use the calculator below to estimate your income from referrals.</i>"
        )
    elif lang == "it":
        headline = settings.get("headline_it") or settings.get("headline_ru", "🔗 <b>PROGRAMMA DI AFFILIAZIONE IMPERIUM ROMANUM</b> 🏛")
        text = (
            f"{headline}\n\n"
            f"<blockquote>"
            f"💡 <b>Come funziona?</b>\n"
            f"Inviti un amico → acquista qualsiasi moneta/contratto → <b>ricevi il 10% del suo importo</b>. "
            f"Il partner invitato continua a ricevere il suo 15% giornaliero completo — il bonus è pagato dalla piattaforma.\n"
            f"</blockquote>\n\n"
            f"📊 <b>Le Tue Statistiche Referral:</b>\n"
            f"├─ 👥 Partner invitati: <b>{ref_count}</b>\n"
            f"├─ 💰 Totale investito dai partner: <b>{total_invested:.2f} USDT</b>\n"
            f"├─ 🎁 Bonus referral guadagnati: <b>{total_bonus:.2f} USDT</b>\n"
            f"├─ 💳 <b>Portafoglio Payout:</b> {wallet_str}\n"
            f"└─ 🎟 Tuo codice: <code>{user['referral_code']}</code>\n\n"
            f"🔗 <b>Tuo link personale:</b>\n<code>{ref_link}</code>\n\n"
            f"<i>💡 Usa il calcolatore qui sotto per stimare i tuoi guadagni dai referral.</i>"
        )
    else:  # ru
        headline = settings.get("headline_ru", "🔗 <b>ПАРТНЕРСКАЯ ПРОГРАММА IMPERIUM ROMANUM</b> 🏛")
        text = (
            f"{headline}\n\n"
            f"<blockquote>"
            f"💡 <b>Как это работает:</b>\n"
            f"Вы приглашаете друга → он покупает любой контракт → <b>вы получаете 10% от суммы его покупки</b>. "
            f"Приглашенный партнёр получает свои 15% ежедневно в полном объёме — бонус выплачивает платформа.\n"
            f"</blockquote>\n\n"
            f"📊 <b>Ваша партнёрская статистика:</b>\n"
            f"├─ 👥 Приглашено партнёров: <b>{ref_count}</b>\n"
            f"├─ 💰 Сумма инвестиций партнёров: <b>{total_invested:.2f} USDT</b>\n"
            f"├─ 🎁 Заработано реферальных бонусов: <b>{total_bonus:.2f} USDT</b>\n"
            f"├─ 💳 <b>Кошелёк автовыплат:</b> {wallet_str}\n"
            f"└─ 🎟 Ваш код: <code>{user['referral_code']}</code>\n\n"
            f"🔗 <b>Ваша реферальная ссылка:</b>\n<code>{ref_link}</code>\n\n"
            f"<i>💡 Воспользуйтесь калькулятором, чтобы рассчитать доход от рефералов.</i>"
        )

    if is_cb:
        await message.edit_text(
            text,
            reply_markup=referral_kb(bot_info.username, user["referral_code"], lang),
            parse_mode="HTML"
        )
        await event.answer()
    else:
        await message.answer(
            text,
            reply_markup=referral_kb(bot_info.username, user["referral_code"], lang),
            parse_mode="HTML"
        )


# ─── My referrals list ───────────────────────────────────────────────────────

@router.callback_query(F.data == "my_referrals")
async def show_my_referrals(callback: CallbackQuery):
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("Профиль не найден", show_alert=True)
        return

    referrals = await db.get_referrals(user["id"])
    lang = user.get("language", "ru")

    if not referrals:
        if lang == "en":
            text = "👥 <b>My Referrals</b>\n\nYou have no invited partners yet."
        elif lang == "it":
            text = "👥 <b>I Miei Referral</b>\n\nNon hai ancora partner invitati."
        else:
            text = "👥 <b>Мои рефералы</b>\n\nУ вас пока нет приглашённых партнёров."
    else:
        total_invested = sum(float(r.get("total_invested") or 0) for r in referrals)
        total_bonus = sum(float(r.get("bonus_earned") or 0) for r in referrals)

        if lang == "en":
            text = f"👥 <b>My Referrals ({len(referrals)})</b>\n\n"
        elif lang == "it":
            text = f"👥 <b>I Miei Referral ({len(referrals)})</b>\n\n"
        else:
            text = f"👥 <b>Мои рефералы ({len(referrals)})</b>\n\n"

        for i, ref in enumerate(referrals[:20], 1):  # cap at 20 for message length
            un = f"@{html_escape(ref['username'])}" if ref.get("username") else "—"
            ref_id = format_display_id(ref['id'], 14250)
            invested = float(ref.get("total_invested") or 0)
            bonus = float(ref.get("bonus_earned") or 0)
            text += (
                f"{i}. <b>{html_escape(ref['full_name'])}</b> ({un})\n"
                f"   🆔 <code>#{ref_id}</code> | 📅 {format_dt(ref.get('created_at'))}\n"
                f"   💰 Инвестировал: <code>{invested:.2f} USDT</code> | 🎁 Вам: <code>{bonus:.2f} USDT</code>\n\n"
            )

        if lang == "en":
            text += f"\n📊 <b>Total:</b> Invested by partners: <code>{total_invested:.2f} USDT</code> | Your bonuses: <code>{total_bonus:.2f} USDT</code>"
        elif lang == "it":
            text += f"\n📊 <b>Totale:</b> Investito dai partner: <code>{total_invested:.2f} USDT</code> | Tuoi bonus: <code>{total_bonus:.2f} USDT</code>"
        else:
            text += f"\n📊 <b>Итого:</b> Инвестиций партнёров: <code>{total_invested:.2f} USDT</code> | Ваши бонусы: <code>{total_bonus:.2f} USDT</code>"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_referral")],
    ])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


# ─── Calculator: trigger ────────────────────────────────────────────────────

@router.callback_query(F.data == "ref_calculator")
async def ref_calculator_prompt(callback: CallbackQuery, state: FSMContext):
    user = await db.get_user(callback.from_user.id)
    lang = user.get("language", "ru") if user else "ru"

    if lang == "en":
        text = (
            "🧮 <b>REFERRAL INCOME CALCULATOR</b>\n\n"
            "Enter the <b>contract amount (in USDT)</b> that your invited partner will purchase.\n\n"
            "<i>Example: 100</i>\n\n"
            "You will see how much you earn as a referral bonus (10%) "
            "without affecting their 15% daily yield."
        )
    elif lang == "it":
        text = (
            "🧮 <b>CALCOLATORE GUADAGNO REFERRAL</b>\n\n"
            "Inserisci l'<b>importo del contratto (in USDT)</b> che il partner invitato acquisterà.\n\n"
            "<i>Esempio: 100</i>\n\n"
            "Vedrai quanto guadagni come bonus referral (10%) "
            "senza ridurre il rendimento giornaliero del 15% del partner."
        )
    else:
        text = (
            "🧮 <b>КАЛЬКУЛЯТОР РЕФЕРАЛЬНОГО ДОХОДА</b>\n\n"
            "Введите <b>сумму контракта (в USDT)</b>, который планирует купить ваш приглашённый партнёр.\n\n"
            "<i>Пример: 100</i>\n\n"
            "Вы увидите, сколько получите в виде реферального бонуса (10%) "
            "— не затрагивая ежедневные 15% партнёра."
        )

    await state.set_state(CalcStates.waiting_amount)
    await state.update_data(lang=lang)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="back_to_referral")],
    ])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


# ─── Calculator: compute ────────────────────────────────────────────────────

@router.message(CalcStates.waiting_amount)
async def ref_calculator_result(message: Message, state: FSMContext):
    if message.text and is_menu_command_or_button(message.text):
        if await dispatch_menu_action(message, state):
            return

    data = await state.get_data()
    lang = data.get("lang", "ru")

    try:
        amount = float(message.text.replace(",", ".").strip())
        if amount <= 0:
            raise ValueError
    except (ValueError, TypeError):
        await message.answer("❌ Введите корректную сумму числом. Пример: <code>100</code>", parse_mode="HTML")
        return

    await state.clear()

    bonus_10 = amount * 0.10          # 10% — partner's one-time purchase bonus
    partner_daily = amount * 0.15     # partner's daily 15% yield (not affected)
    partner_monthly = partner_daily * 30

    # Calculate for multiple partners
    lines_5 = bonus_10 * 5
    lines_10 = bonus_10 * 10
    lines_20 = bonus_10 * 20

    user = await db.get_user(message.from_user.id)
    bot_info = await message.bot.get_me()
    ref_code = user["referral_code"] if user else "—"
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{ref_code}"

    if lang == "en":
        text = (
            f"🧮 <b>REFERRAL CALCULATOR RESULT</b>\n\n"
            f"<blockquote>"
            f"📦 Contract amount: <b>{amount:.2f} USDT</b>\n"
            f"📈 Partner's daily yield: <b>{partner_daily:.2f} USDT/day</b> (15%) — unchanged\n"
            f"🎁 <b>Your referral bonus: {bonus_10:.2f} USDT</b> (10% one-time)\n"
            f"</blockquote>\n\n"
            f"📊 <b>Scale of referral income:</b>\n"
            f"├─ 1 partner with {amount:.0f} USDT → 🎁 <b>{bonus_10:.2f} USDT</b>\n"
            f"├─ 5 partners → 🎁 <b>{lines_5:.2f} USDT</b>\n"
            f"├─ 10 partners → 🎁 <b>{lines_10:.2f} USDT</b>\n"
            f"└─ 20 partners → 🎁 <b>{lines_20:.2f} USDT</b>\n\n"
            f"<i>💡 Your partner also earns {partner_daily:.2f} USDT/day ({partner_monthly:.2f} USDT/month) — "
            f"the bonus doesn't reduce their yield.</i>\n\n"
            f"🔗 Your link: <code>{ref_link}</code>"
        )
    elif lang == "it":
        text = (
            f"🧮 <b>RISULTATO DEL CALCOLATORE</b>\n\n"
            f"<blockquote>"
            f"📦 Importo del contratto: <b>{amount:.2f} USDT</b>\n"
            f"📈 Rendimento giornaliero del partner: <b>{partner_daily:.2f} USDT/giorno</b> (15%) — inalterato\n"
            f"🎁 <b>Tuo bonus referral: {bonus_10:.2f} USDT</b> (10% una tantum)\n"
            f"</blockquote>\n\n"
            f"📊 <b>Scala dei guadagni referral:</b>\n"
            f"├─ 1 partner con {amount:.0f} USDT → 🎁 <b>{bonus_10:.2f} USDT</b>\n"
            f"├─ 5 partner → 🎁 <b>{lines_5:.2f} USDT</b>\n"
            f"├─ 10 partner → 🎁 <b>{lines_10:.2f} USDT</b>\n"
            f"└─ 20 partner → 🎁 <b>{lines_20:.2f} USDT</b>\n\n"
            f"<i>💡 Il tuo partner riceve {partner_daily:.2f} USDT/giorno ({partner_monthly:.2f} USDT/mese) — "
            f"il bonus non riduce il suo rendimento.</i>\n\n"
            f"🔗 Tuo link: <code>{ref_link}</code>"
        )
    else:
        text = (
            f"🧮 <b>РЕЗУЛЬТАТ КАЛЬКУЛЯТОРА</b>\n\n"
            f"<blockquote>"
            f"📦 Сумма контракта партнёра: <b>{amount:.2f} USDT</b>\n"
            f"📈 Доход партнёра: <b>{partner_daily:.2f} USDT/день</b> (15%) — не затрагивается\n"
            f"🎁 <b>Ваш реферальный бонус: {bonus_10:.2f} USDT</b> (10% разово)\n"
            f"</blockquote>\n\n"
            f"📊 <b>Масштаб реферального дохода:</b>\n"
            f"├─ 1 партнёр с {amount:.0f} USDT → 🎁 <b>{bonus_10:.2f} USDT</b>\n"
            f"├─ 5 партнёров → 🎁 <b>{lines_5:.2f} USDT</b>\n"
            f"├─ 10 партнёров → 🎁 <b>{lines_10:.2f} USDT</b>\n"
            f"└─ 20 партнёров → 🎁 <b>{lines_20:.2f} USDT</b>\n\n"
            f"<i>💡 Партнёр получает свои {partner_daily:.2f} USDT/день ({partner_monthly:.2f} USDT/мес) "
            f"в полном объёме — ваш бонус платит платформа, не партнёр.</i>\n\n"
            f"🔗 Ваша ссылка: <code>{ref_link}</code>"
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧮 Ещё раз рассчитать", callback_data="ref_calculator")],
        [InlineKeyboardButton(text="◀️ Назад к программе", callback_data="back_to_referral")],
    ])
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


# ─── Back to referral page ───────────────────────────────────────────────────

@router.callback_query(F.data == "back_to_referral")
async def back_to_referral(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("Профиль не найден", show_alert=True)
        return

    bot_info = await callback.bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{user['referral_code']}"
    settings = await db.get_referral_settings()
    stats = await db.get_referral_stats(user["id"])

    lang = user.get("language", "ru")
    total_invested = float(stats.get("total_referral_invested") or 0)
    total_bonus = float(stats.get("total_bonus_earned") or 0)
    ref_count = int(stats.get("referral_count") or 0)

    headline = settings.get("headline_ru", "🔗 <b>ПАРТНЕРСКАЯ ПРОГРАММА IMPERIUM ROMANUM</b> 🏛")
    text = (
        f"{headline}\n\n"
        f"<blockquote>"
        f"💡 <b>Как это работает:</b>\n"
        f"Вы приглашаете друга → он покупает любой контракт → <b>вы получаете 10% от суммы его покупки</b>. "
        f"Приглашенный партнёр получает свои 15% ежедневно в полном объёме.\n"
        f"</blockquote>\n\n"
        f"📊 <b>Ваша партнёрская статистика:</b>\n"
        f"├─ 👥 Приглашено: <b>{ref_count}</b>\n"
        f"├─ 💰 Инвестиций партнёров: <b>{total_invested:.2f} USDT</b>\n"
        f"├─ 🎁 Ваши бонусы: <b>{total_bonus:.2f} USDT</b>\n"
        f"└─ 🎟 Код: <code>{user['referral_code']}</code>\n\n"
        f"🔗 <b>Ваша ссылка:</b>\n<code>{ref_link}</code>"
    )

    await callback.message.edit_text(
        text,
        reply_markup=referral_kb(bot_info.username, user["referral_code"], lang),
        parse_mode="HTML"
    )
    await callback.answer()
