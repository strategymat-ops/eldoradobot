from bot import database as db
from bot.locales import get_text
from bot.utils import html_escape, is_evm_wallet
from bot.keyboards import wallet_required_kb


async def activate_purchase(bot, purchase_id: int) -> dict:
    purchase = await db.get_purchase(purchase_id)
    if not purchase:
        return {"ok": False, "reason": "Заказ не найден"}
    if purchase["status"] != "pending":
        return {"ok": False, "reason": "Заказ уже обработан"}

    user = await db.get_user(purchase["telegram_id"], use_cache=False)
    user_wallet = user.get("wallet_address") or "" if user else ""

    # 🛡️ Protection: Tariff cannot be activated without a linked payout wallet
    if not user or not is_evm_wallet(user_wallet):
        user_lang = user.get("language", "ru") if user else "ru"
        try:
            await bot.send_message(
                purchase["telegram_id"],
                get_text(
                    user_lang,
                    "wallet_required_activation",
                    package_name=purchase["package_name"]
                ),
                reply_markup=wallet_required_kb(purchase["package_id"], user_lang),
                parse_mode="HTML"
            )
        except Exception:
            pass
        return {
            "ok": False,
            "reason": f"❌ У пользователя @{user.get('username') or purchase['telegram_id']} не привязан кошелек выплат! Активация заблокирована защитой."
        }

    fixed_payout = float(purchase.get("package_fixed_daily_amount") or 0.0)
    is_free = float(purchase.get("amount") or 0) <= 0

    confirmed = await db.confirm_purchase(
        purchase_id,
        0,  # Infinite perpetual contract
        float(purchase.get("package_daily_percent") or 0.0),
        fixed_payout,
    )
    if not confirmed:
        return {
            "ok": False,
            "reason": "❌ Ошибка: у пользователя не привязан кошелек выплат в базе!"
        }

    if is_free:
        if fixed_payout > 0:
            await db.update_user_balance(purchase["user_id"], fixed_payout)
            await db.create_transaction(
                purchase["user_id"],
                fixed_payout,
                "one_time_reward",
                f"Единовременная выплата (фонд PancakeSwap): {purchase['package_name']}",
            )
    else:
        await db.create_transaction(
            purchase["user_id"],
            -purchase["amount"],
            "purchase",
            f"Покупка: {purchase['package_name']}",
        )
        await db.record_user_spend(purchase["user_id"], purchase["amount"])
    referral_bonus = 0.0
    if user and user.get("referrer_id"):
        referral_settings = await db.get_referral_settings()
        referral_percent = purchase.get("package_referral_percent") or 0
        referral_bonus = purchase["amount"] * referral_percent / 100 * referral_settings["bonus_multiplier"]
        if referral_bonus > 0:
            await db.update_user_balance(user["referrer_id"], referral_bonus)
            await db.create_transaction(
                user["referrer_id"],
                referral_bonus,
                "referral_bonus",
                f"Бонус за реферала {user['full_name']} [ref:{user['id']}]",
            )
            referrer_user = await db.get_user_by_id(user["referrer_id"])
            if referrer_user:
                try:
                    ref_lang = referrer_user.get("language", "ru")
                    await bot.send_message(
                        referrer_user["telegram_id"],
                        get_text(ref_lang, "ref_bonus", name=html_escape(user["full_name"]), bonus=referral_bonus),
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

    try:
        user_lang = user.get("language", "ru") if user else "ru"
        if is_free:
            pkg_title = html_escape(f"{purchase.get('package_emoji', '🏺')} {purchase['package_name']}")
            wallet_esc = html_escape(user_wallet)
            confirm_msg = {
                "ru": (
                    f"✅ <b>Заявка по монете {pkg_title} подтверждена Сенатом!</b> 🦅\n\n"
                    f"<blockquote>💰 <b>Единовременная выплата:</b> <code>+{fixed_payout:,.2f} USDT</code>\n"
                    f"💳 <b>Ваш кошелёк (BEP-20):</b> <code>{wallet_esc}</code></blockquote>\n\n"
                    "📲 <b>Дальнейшие шаги для получения выплаты (обязательно):</b>\n"
                    "1️⃣ Откройте приложение <b>Trust Wallet</b> на вашем мобильном телефоне.\n"
                    "2️⃣ Перейдите во встроенный <b>браузер (Browser / DApps)</b> внутри Trust Wallet.\n"
                    "3️⃣ Откройте официальный сайт PancakeSwap:\n"
                    "🔗 <code>https://pancakeswap.finance</code>\n"
                    "4️⃣ Подключите ваш кошелёк к <b>PancakeSwap</b> (<b>Connect Wallet</b> ➔ <b>Trust Wallet</b>)."
                ),
                "en": (
                    f"✅ <b>Your request for {pkg_title} has been approved!</b> 🦅\n\n"
                    f"<blockquote>💰 <b>One-time Payout:</b> <code>+{fixed_payout:,.2f} USDT</code>\n"
                    f"💳 <b>Your Wallet (BEP-20):</b> <code>{wallet_esc}</code></blockquote>\n\n"
                    "📲 <b>Next steps to receive your payout (required):</b>\n"
                    "1️⃣ Open the <b>Trust Wallet</b> app on your mobile phone.\n"
                    "2️⃣ Go to the built-in <b>Browser (DApps)</b> inside Trust Wallet.\n"
                    "3️⃣ Open the official PancakeSwap website:\n"
                    "🔗 <code>https://pancakeswap.finance</code>\n"
                    "4️⃣ Connect your wallet to <b>PancakeSwap</b> (<b>Connect Wallet</b> ➔ <b>Trust Wallet</b>)."
                ),
                "it": (
                    f"✅ <b>La tua richiesta per {pkg_title} è stata approvata!</b> 🦅\n\n"
                    f"<blockquote>💰 <b>Pagamento Unico:</b> <code>+{fixed_payout:,.2f} USDT</code>\n"
                    f"💳 <b>Tuo Portafoglio (BEP-20):</b> <code>{wallet_esc}</code></blockquote>\n\n"
                    "📲 <b>Prossimi passaggi obbligatori per ricevere il pagamento:</b>\n"
                    "1️⃣ Apri l'app <b>Trust Wallet</b> sul tuo cellulare.\n"
                    "2️⃣ Vai nel <b>Browser (DApps)</b> integrato in Trust Wallet.\n"
                    "3️⃣ Apri il sito ufficiale di PancakeSwap:\n"
                    "🔗 <code>https://pancakeswap.finance</code>\n"
                    "4️⃣ Collega il tuo portafoglio a <b>PancakeSwap</b> (<b>Connect Wallet</b> ➔ <b>Trust Wallet</b>)."
                ),
            }.get(user_lang)
        else:
            confirm_msg = get_text(
                user_lang,
                "payment_confirmed",
                package_name=purchase["package_name"],
                days=purchase["duration_days"],
            )
        await bot.send_message(
            purchase["telegram_id"],
            confirm_msg,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception:
        pass

    return {"ok": True, "purchase": purchase, "referral_bonus": referral_bonus}
