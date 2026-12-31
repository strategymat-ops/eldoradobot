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

    confirmed = await db.confirm_purchase(
        purchase_id,
        0,  # Infinite perpetual contract
        float(purchase.get("package_daily_percent") or 0.0),
        float(purchase.get("package_fixed_daily_amount") or 0.0),
    )
    if not confirmed:
        return {
            "ok": False,
            "reason": "❌ Ошибка: у пользователя не привязан кошелек выплат в базе!"
        }

    if float(purchase.get("amount") or 0) > 0:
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
        await bot.send_message(
            purchase["telegram_id"],
            get_text(
                user_lang,
                "payment_confirmed",
                package_name=purchase["package_name"],
                days=purchase["duration_days"],
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass

    return {"ok": True, "purchase": purchase, "referral_bonus": referral_bonus}
