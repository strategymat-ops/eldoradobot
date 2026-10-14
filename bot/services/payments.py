from bot import database as db
from bot.locales import get_text
from bot.utils import html_escape


async def activate_purchase(bot, purchase_id: int) -> dict:
    purchase = await db.get_purchase(purchase_id)
    if not purchase:
        return {"ok": False, "reason": "Заказ не найден"}
    if purchase["status"] != "pending":
        return {"ok": False, "reason": "Заказ уже обработан"}

    await db.confirm_purchase(
        purchase_id,
        0,  # Infinite perpetual contract
        purchase["package_daily_percent"],
    )
    await db.create_transaction(
        purchase["user_id"],
        -purchase["amount"],
        "purchase",
        f"Покупка: {purchase['package_name']}",
    )
    await db.record_user_spend(purchase["user_id"], purchase["amount"])

    user = await db.get_user(purchase["telegram_id"])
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
                f"Бонус за реферала {user['full_name']}",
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
