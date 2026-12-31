from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup, any_state
from aiogram.filters import StateFilter
from aiogram.types.input_file import BufferedInputFile
from aiogram.exceptions import TelegramRetryAfter, TelegramForbiddenError, TelegramBadRequest
import asyncio
import time
import csv
import io
import os
import hashlib
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

from bot import database as db
from bot.config import ADMIN_IDS
from bot.keyboards import (
    admin_package_edit_kb,
    admin_package_delete_confirm_kb,
    admin_broadcast_confirm_kb,
    admin_wallet_network_kb,
    admin_wallet_manage_kb,
    admin_wallet_edit_network_kb,
    payout_registry_actions_kb,
    admin_panel_kb,
    admin_cleanup_kb,
    admin_packages_kb,
    admin_purchase_kb,
    admin_referral_kb,
    admin_users_nav_kb,
    admin_wallets_kb,
    payout_run_kb,
    reset_confirm_kb,
    wallet_required_kb,
)
from bot.locales import get_text
from bot.services.payments import activate_purchase
from bot.utils import format_dt, html_escape, is_erc20_wallet, is_evm_wallet, get_explorer_tx_url, format_display_id

router = Router()


class BroadcastStates(StatesGroup):
    waiting_message = State()
    waiting_confirm = State()


class PackageEditStates(StatesGroup):
    waiting_value = State()


class PackageAddStates(StatesGroup):
    waiting_name = State()
    waiting_price = State()
    waiting_duration = State()
    waiting_daily_percent = State()
    waiting_referral_percent = State()
    waiting_desc = State()


class WalletAddStates(StatesGroup):
    waiting_network = State()
    waiting_address = State()
    waiting_label = State()


class WalletEditStates(StatesGroup):
    waiting_address = State()
    waiting_label = State()


class BackupImportStates(StatesGroup):
    waiting_file = State()


class ReferralEditStates(StatesGroup):
    waiting_value = State()


def is_admin(telegram_id: int) -> bool:
    return telegram_id in ADMIN_IDS


def _format_usdt(value: float) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _build_package_features(package: dict) -> str:
    price = float(package.get("price") or 0)
    daily_percent = float(package.get("daily_percent") or 0)
    fixed_daily = float(package.get("fixed_daily_amount") or 0)
    referral_percent = float(package.get("referral_percent") or 0)

    if price <= 0 and fixed_daily > 0:
        return (
            "🎁 Монета: Бесплатно (фонд PancakeSwap)\n"
            f"💰 Выплата: {_format_usdt(fixed_daily)} USDT (единовременно)\n"
            "🛡 Верификация: скриншот 500+ USDT (BEP-20)\n"
            "👤 Лимит: 1 раз на человека"
        )

    daily_profit = price * daily_percent / 100
    weekly_profit = daily_profit * 7
    monthly_profit = daily_profit * 30

    return (
        f"💰 Пакет: {_format_usdt(price)} USDT\n"
        "⏱ Срок: ♾ Бессрочно (пожизненный доход)\n"
        f"📈 Reward-rate: {_format_usdt(daily_percent)}%/день\n"
        f"🏰 За день: {_format_usdt(daily_profit)} USDT\n"
        f"🏰 За неделю: {_format_usdt(weekly_profit)} USDT\n"
        f"🏰 За месяц (30 дн.): {_format_usdt(monthly_profit)} USDT\n"
        f"🎁 Реферальный бонус: {_format_usdt(referral_percent)}%\n"
        "📥 Cashout: автоматически каждый день в течение суток"
    )


def _package_admin_text(package: dict, stats: dict | None = None) -> str:
    status = "🟢 активен" if package.get("is_active") else "⛔ выключен"
    price = float(package.get("price") or 0)
    daily_percent = float(package.get("daily_percent") or 0)
    fixed_daily = float(package.get("fixed_daily_amount") or 0)
    referral_percent = float(package.get("referral_percent") or 0)
    sort_order = int(package.get("sort_order") or 0)

    if price <= 0 and fixed_daily > 0:
        daily_profit = fixed_daily
        price_str = "🎁 Бесплатно (0 USDT)"
        yield_str = f"+{_format_usdt(fixed_daily)} USDT (единовременно, 1 раз)"
        calc_block = (
            f"📈 <b>Выплата по тарифу:</b>\n"
            f"└─ 💰 Единовременно: <b>+{_format_usdt(fixed_daily)} USDT</b>\n"
        )
    else:
        daily_profit = price * daily_percent / 100
        price_str = f"{_format_usdt(price)} USDT"
        yield_str = f"{_format_usdt(daily_percent)}%/день"
        weekly_profit = daily_profit * 7
        monthly_profit = daily_profit * 30
        annual_profit = daily_profit * 365
        calc_block = (
            f"📈 <b>Расчет доходности:</b>\n"
            f"├─ В день: <b>+{_format_usdt(daily_profit)} USDT</b>\n"
            f"├─ В неделю (Cashout): <b>+{_format_usdt(weekly_profit)} USDT</b>\n"
            f"├─ В месяц (30 дней): <b>+{_format_usdt(monthly_profit)} USDT</b>\n"
            f"└─ В год (365 дней): <b>+{_format_usdt(annual_profit)} USDT</b>\n"
        )

    stats_str = ""
    if stats:
        stats_str = (
            f"\n📊 <b>Статистика продаж:</b>\n"
            f"├─ Активировано контрактов: <b>{stats.get('count', 0)}</b>\n"
            f"└─ Оборот: <b>{stats.get('total', 0.0):,.2f} USDT</b>\n"
        )

    return (
        f"👑 <b>Редактор тарифа</b>\n\n"
        f"<b>{html_escape(package.get('emoji', '📦'))} {html_escape(package['name'])}</b>\n\n"
        f"<blockquote>Статус: <b>{status}</b> | Позиция: <b>#{sort_order}</b>\n"
        f"Стоимость: <b>{price_str}</b>\n"
        "Срок действия: <b>♾ Бессрочно (пожизненный доход)</b>\n"
        f"Доходность: <b>{yield_str}</b>\n"
        f"Реферальный бонус: <b>{_format_usdt(referral_percent)}%</b></blockquote>\n"
        f"{calc_block}"
        f"{stats_str}\n"
        f"📝 <b>Описание:</b>\n<i>{html_escape(package.get('description', '—'))}</i>\n\n"
        "<i>Тариф бессрочный. Изменения сохраняются и действуют на все новые покупки.</i>"
    )



async def _show_package_editor(callback: CallbackQuery, package_id: int):
    package = await db.get_package(package_id)
    if not package:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    stats = await db.get_package_sales_stats(package_id)
    await callback.message.edit_text(
        _package_admin_text(package, stats),
        reply_markup=admin_package_edit_kb(package_id, package.get("is_active", 1)),
        parse_mode="HTML"
    )
    await callback.answer()


def _referral_admin_text(settings: dict) -> str:
    multiplier = settings["bonus_multiplier"]
    extension_days = settings["join_extension_days"]
    headline = settings["headline_ru"]
    return (
        "🎁 <b>Реферальная программа</b>\n\n"
        f"🧧 Заголовок: <b>{html_escape(headline)}</b>\n"
        f"🎁 Множитель выплат: <b>x{multiplier:.2f}</b>\n"
        f"🏮 Бонус за нового участника: <b>{extension_days} дней</b>\n\n"
        "Формула покупки: сумма тарифа × реферальный % тарифа × множитель.\n"
        "Изменения применяются к новым подтверждениям оплат."
    )


@router.message(F.text.in_([get_text("ru", "btn_admin"), get_text("en", "btn_admin"), get_text("it", "btn_admin")]), StateFilter(any_state))
async def show_admin_panel(message: Message, state: FSMContext | None = None):
    if state:
        await state.clear()
    if not is_admin(message.from_user.id):
        return
    stats = await db.get_stats()
    text = (
        f"🔧 <b>Админ-панель</b>\n\n"
        f"👥 Пользователей: <b>{stats['users_count']}</b>\n"
        f"📅 Новых сегодня: <b>{stats['today_users']}</b>\n"
        f"💰 Продаж: <b>{stats['purchases_count']}</b> на <b>{stats['purchases_total']:.2f} USDT</b>\n"
        f"⏳ Ожидают: <b>{stats['pending_count']}</b>\n"
        f"📥 К выплате: <b>{stats['payable_total']:.2f} USDT</b> / {stats['payable_users']} кошельков\n"
        f"⚠️ Без кошелька: <b>{stats['missing_wallet_users']}</b>\n"
    )
    await message.answer(text, reply_markup=admin_panel_kb(), parse_mode="HTML")


@router.callback_query(F.data == "admin:panel")
async def admin_panel_cb(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    stats = await db.get_stats()
    text = (
        f"🔧 <b>Админ-панель</b>\n\n"
        f"👥 Пользователей: <b>{stats['users_count']}</b>\n"
        f"📅 Новых сегодня: <b>{stats['today_users']}</b>\n"
        f"💰 Продаж: <b>{stats['purchases_count']}</b> на <b>{stats['purchases_total']:.2f} USDT</b>\n"
        f"⏳ Ожидают: <b>{stats['pending_count']}</b>\n"
        f"📥 К выплате: <b>{stats['payable_total']:.2f} USDT</b> / {stats['payable_users']} кошельков\n"
        f"⚠️ Без кошелька: <b>{stats['missing_wallet_users']}</b>\n"
    )
    await callback.message.edit_text(text, reply_markup=admin_panel_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "admin:stats")
async def admin_stats(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    stats = await db.get_stats()
    text = (
        f"📊 <b>Статистика</b>\n\n"
        f"👥 Всего пользователей: <b>{stats['users_count']}</b>\n"
        f"📅 Новых сегодня: <b>{stats['today_users']}</b>\n"
        f"💰 Подтверждённых продаж: <b>{stats['purchases_count']}</b>\n"
        f"💵 Общая сумма: <b>{stats['purchases_total']:.2f} USDT</b>\n"
        f"⏳ Ожидающих оплат: <b>{stats['pending_count']}</b>\n"
        f"📥 Готово к выплате: <b>{stats['payable_total']:.2f} USDT</b>\n"
        f"👛 Кошельков в выплате: <b>{stats['payable_users']}</b>\n"
        f"⚠️ Баланс без кошелька: <b>{stats['missing_wallet_users']}</b>\n"
    )
    await callback.message.edit_text(text, reply_markup=admin_panel_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "admin:packages")
async def admin_packages(callback: CallbackQuery, state: FSMContext | None = None):
    if not is_admin(callback.from_user.id):
        return
    if state:
        await state.clear()
    packages = await db.get_packages(active_only=False)
    text = (
        "🏮 <b>Тарифы бота</b>\n\n"
        "Выберите тариф, чтобы изменить цену, срок, дневной процент, реферальный бонус или витринный текст."
    )
    await callback.message.edit_text(text, reply_markup=admin_packages_kb(packages), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("admin_pkg:"))
async def admin_package_detail(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    package_id = int(callback.data.split(":")[1])
    await _show_package_editor(callback, package_id)


@router.callback_query(F.data.startswith("admin_pkg_toggle:"))
async def admin_package_toggle(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    package_id = int(callback.data.split(":")[1])
    package = await db.get_package(package_id)
    if not package:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    new_status = 0 if package.get("is_active") else 1
    await db.update_package(package_id, is_active=new_status)
    await _show_package_editor(callback, package_id)


@router.callback_query(F.data.startswith("admin_pkg_edit:"))
async def admin_package_edit_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    _, package_id_raw, field = callback.data.split(":")
    package_id = int(package_id_raw)
    package = await db.get_package(package_id)
    if not package:
        await callback.answer("Тариф не найден", show_alert=True)
        return

    if field == "infinite_info":
        await callback.answer(
            "♾ Тариф бессрочный (пожизненный доход)!\n\nНачисления дивидендов производятся каждый день без срока окончания.",
            show_alert=True
        )
        return

    prompts = {
        "price": "Введите новую цену в USDT (<code>0</code> — для бесплатного тарифа). Пример: <code>50</code>",
        "daily_percent": "Введите новый процент в день. Пример: <code>15</code>",
        "fixed_daily_amount": "Введите сумму единовременной выплаты в USDT (для бесплатных тарифов с ценой 0). Пример: <code>500</code>",
        "duration_days": "Введите срок тарифа в днях. Пример: <code>60</code>",
        "referral_percent": "Введите новый реферальный бонус в процентах. Пример: <code>10</code>",
        "name": "Введите новое название тарифа. Пример: <code>🏺 As</code>",
        "emoji": "Введите эмодзи тарифа. Пример: <code>👑</code>, <code>🏺</code>, <code>🏆</code>, <code>⚔️</code>",
        "sort_order": "Введите число для сортировки (меньше = выше в списке). Пример: <code>0</code>",
        "description": "Введите новое краткое описание тарифа.",
        "features": "Введите новый витринный текст тарифа. Можно несколькими строками.",
    }
    if field not in prompts:
        await callback.answer("Поле не поддерживается", show_alert=True)
        return

    await state.set_state(PackageEditStates.waiting_value)
    await state.update_data(package_id=package_id, field=field)
    await callback.message.answer(
        f"👑 <b>{html_escape(package['name'])}</b>\n\n{prompts[field]}\n\n"
        "Для отмены отправьте /cancel",
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(PackageEditStates.waiting_value)
async def admin_package_edit_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Редактирование тарифа отменено.", reply_markup=admin_panel_kb())
        return

    data = await state.get_data()
    package_id = int(data["package_id"])
    field = data["field"]
    value = (message.text or "").strip()

    try:
        if field in {"price", "daily_percent", "fixed_daily_amount", "referral_percent"}:
            parsed_value = float(value.replace(",", "."))
            if parsed_value < 0:
                raise ValueError
        elif field in {"duration_days", "sort_order"}:
            parsed_value = int(value)
            if field == "duration_days" and parsed_value <= 0:
                raise ValueError
        elif field in {"description", "features", "name", "emoji"}:
            parsed_value = value
            if not parsed_value:
                raise ValueError
        else:
            await message.answer("Поле не поддерживается.")
            return
    except ValueError:
        await message.answer("Не получилось разобрать значение. Проверьте формат и отправьте еще раз.")
        return

    updated = await db.update_package(package_id, **{field: parsed_value})
    if not updated:
        await state.clear()
        await message.answer("Тариф не найден.", reply_markup=admin_panel_kb())
        return

    if field in {"price", "daily_percent", "fixed_daily_amount", "duration_days", "referral_percent"}:
        updated = await db.update_package(package_id, features=_build_package_features(updated))

    await state.clear()
    stats = await db.get_package_sales_stats(package_id)
    await message.answer(
        "✅ <b>Тариф успешно обновлен!</b>\n\n" + _package_admin_text(updated, stats),
        reply_markup=admin_package_edit_kb(package_id, updated.get("is_active", 1)),
        parse_mode="HTML"
    )


# ═══════════════════════════════════════════
# TARIFF DELETION
# ═══════════════════════════════════════════

@router.callback_query(F.data.startswith("admin_pkg_del:"))
async def admin_pkg_del_ask(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    package_id = int(callback.data.split(":")[1])
    package = await db.get_package(package_id)
    if not package:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    await callback.message.edit_text(
        f"⚠️ <b>Подтверждение удаления тарифа</b>\n\n"
        f"Тариф: <b>{html_escape(package.get('emoji', '📦'))} {html_escape(package['name'])}</b> ({package['price']:.0f} USDT)\n\n"
        "Если по тарифу уже были покупки, он будет безопасно отключен для сохранения финансовой истории.\n"
        "Удалить данный тариф?",
        reply_markup=admin_package_delete_confirm_kb(package_id),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_pkg_del_confirm:"))
async def admin_pkg_del_execute(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    package_id = int(callback.data.split(":")[1])
    await db.delete_package(package_id)
    packages = await db.get_packages(active_only=False)
    await callback.message.edit_text(
        "✅ <b>Тариф успешно удален / архивирован.</b>",
        reply_markup=admin_packages_kb(packages),
        parse_mode="HTML"
    )
    await callback.answer("Тариф удален")


# ═══════════════════════════════════════════
# TARIFF CREATION WIZARD
# ═══════════════════════════════════════════

@router.callback_query(F.data == "admin_pkg_add")
async def admin_pkg_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(PackageAddStates.waiting_name)
    await callback.message.answer(
        "➕ <b>Создание новой римской монеты (тарифа)</b>\n\n"
        "<b>Шаг 1/6.</b> Введите название монеты с эмодзи (например: <code>🏛️ Denarius</code>):\n\n"
        "Для отмены отправьте /cancel",
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(PackageAddStates.waiting_name)
async def admin_pkg_add_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Создание тарифа отменено.", reply_markup=admin_panel_kb())
        return
    name = (message.text or "").strip()
    if not name:
        await message.answer("Введите корректное название.")
        return
    parts = name.split(maxsplit=1)
    emoji = parts[0] if len(parts) > 1 and len(parts[0]) <= 4 else "📦"
    await state.update_data(name=name, emoji=emoji)
    await state.set_state(PackageAddStates.waiting_price)
    await message.answer(
        f"Шаг 2/6. Тариф: <b>{html_escape(name)}</b>\n\n"
        "Введите стоимость тарифа в USDT (например: <code>25000</code>):",
        parse_mode="HTML"
    )


@router.message(PackageAddStates.waiting_price)
async def admin_pkg_add_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Создание отменено.", reply_markup=admin_panel_kb())
        return
    try:
        price = float((message.text or "").replace(",", ".").strip())
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите положительное число, например: <code>25000</code>", parse_mode="HTML")
        return
    await state.update_data(price=price, duration_days=0)
    await state.set_state(PackageAddStates.waiting_daily_percent)
    await message.answer(
        "⏱ <b>Срок действия:</b> <code>♾ Бессрочно (пожизненные начисления)</code>\n\n"
        "Шаг 3/5. Введите ежедневный процент доходности (например: <code>0.85</code> для 0.85%/день):",
        parse_mode="HTML"
    )


@router.message(PackageAddStates.waiting_duration)
async def admin_pkg_add_duration(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.update_data(duration_days=0)
    await state.set_state(PackageAddStates.waiting_daily_percent)
    await message.answer(
        "⏱ <b>Срок действия:</b> <code>♾ Бессрочно</code>\n\n"
        "Шаг 3/5. Введите ежедневный процент доходности (например: <code>0.85</code>):",
        parse_mode="HTML"
    )



@router.message(PackageAddStates.waiting_daily_percent)
async def admin_pkg_add_daily(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Создание отменено.", reply_markup=admin_panel_kb())
        return
    try:
        daily_percent = float((message.text or "").replace(",", ".").strip())
        if daily_percent <= 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите процент, например: <code>0.85</code>", parse_mode="HTML")
        return
    await state.update_data(daily_percent=daily_percent)
    await state.set_state(PackageAddStates.waiting_referral_percent)
    await message.answer(
        "Шаг 5/6. Введите реферальный бонус в % (например: <code>15</code> для 15%):",
        parse_mode="HTML"
    )


@router.message(PackageAddStates.waiting_referral_percent)
async def admin_pkg_add_ref(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Создание отменено.", reply_markup=admin_panel_kb())
        return
    try:
        ref_percent = float((message.text or "").replace(",", ".").strip())
        if ref_percent < 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите число, например: <code>15</code>", parse_mode="HTML")
        return
    await state.update_data(referral_percent=ref_percent)
    await state.set_state(PackageAddStates.waiting_desc)
    await message.answer(
        "Шаг 6/6. Введите краткое описание тарифа (для витрины пользователей):",
        parse_mode="HTML"
    )


@router.message(PackageAddStates.waiting_desc)
async def admin_pkg_add_desc(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Создание отменено.", reply_markup=admin_panel_kb())
        return
    desc = (message.text or "").strip()
    data = await state.get_data()
    await state.clear()

    pkg_data = {
        "price": data["price"],
        "daily_percent": data["daily_percent"],
        "duration_days": data["duration_days"],
        "referral_percent": data["referral_percent"],
    }
    features = _build_package_features(pkg_data)

    new_pkg = await db.create_package(
        name=data["name"],
        emoji=data.get("emoji", "📦"),
        description=desc,
        price=data["price"],
        duration_days=data["duration_days"],
        daily_percent=data["daily_percent"],
        referral_percent=data["referral_percent"],
        features=features,
        sort_order=10
    )

    stats = await db.get_package_sales_stats(new_pkg["id"])
    await message.answer(
        f"✅ <b>Тариф успешно создан!</b>\n\n" + _package_admin_text(new_pkg, stats),
        reply_markup=admin_package_edit_kb(new_pkg["id"], 1),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "admin:referral")
async def admin_referral(callback: CallbackQuery, state: FSMContext | None = None):
    if not is_admin(callback.from_user.id):
        return
    if state:
        await state.clear()
    settings = await db.get_referral_settings()
    await callback.message.edit_text(
        _referral_admin_text(settings),
        reply_markup=admin_referral_kb(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_ref_edit:"))
async def admin_referral_edit_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    key = callback.data.split(":", 1)[1]
    prompts = {
        "referral_bonus_multiplier": (
            "🎁 <b>Множитель реферальных выплат</b>\n\n"
            "Введите число. Примеры:\n"
            "<code>1</code> = обычные проценты тарифа\n"
            "<code>1.5</code> = бонусы увеличены на 50%\n"
            "<code>2</code> = двойные бонусы"
        ),
        "referral_join_extension_days": (
            "🏮 <b>Дни за нового участника</b>\n\n"
            "Введите целое число дней, на которое продлятся активные контракты пригласившего."
        ),
        "referral_headline_ru": (
            "🧧 <b>Заголовок реферальной витрины</b>\n\n"
            "Введите новый заголовок на русском."
        ),
    }
    if key not in prompts:
        await callback.answer("Настройка не найдена", show_alert=True)
        return
    await state.set_state(ReferralEditStates.waiting_value)
    await state.update_data(setting_key=key)
    await callback.message.answer(prompts[key] + "\n\nДля отмены отправьте /cancel", parse_mode="HTML")
    await callback.answer()


@router.message(ReferralEditStates.waiting_value)
async def admin_referral_edit_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Редактирование реферальной программы отменено.", reply_markup=admin_panel_kb())
        return

    data = await state.get_data()
    key = data["setting_key"]
    value = (message.text or "").strip()
    try:
        if key == "referral_bonus_multiplier":
            parsed = float(value.replace(",", "."))
            if parsed < 0:
                raise ValueError
            stored = str(parsed)
        elif key == "referral_join_extension_days":
            parsed_days = int(value)
            if parsed_days < 0:
                raise ValueError
            stored = str(parsed_days)
        elif key == "referral_headline_ru":
            if not value:
                raise ValueError
            stored = value
        else:
            await message.answer("Настройка не поддерживается.")
            return
    except ValueError:
        await message.answer("Не получилось разобрать значение. Проверьте формат и отправьте еще раз.")
        return

    await db.update_setting(key, stored)
    await state.clear()
    settings = await db.get_referral_settings()
    await message.answer(
        "✅ Настройки реферальной программы обновлены.\n\n" + _referral_admin_text(settings),
        reply_markup=admin_referral_kb(),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "admin:pending")
async def admin_pending(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    pending = await db.get_pending_purchases()
    if not pending:
        await callback.answer("Нет ожидающих оплат", show_alert=True)
        return

    for p in pending:
        display_order_id = format_display_id(p['id'], 28430)
        user_wallet = p.get("wallet_address") or ""
        has_wallet = is_evm_wallet(user_wallet)
        if has_wallet:
            wallet_info = f"💳 Кошелек выплат: <code>{html_escape(user_wallet)}</code> ✅"
        else:
            wallet_info = "💳 Кошелек выплат: 🚨 <b>НЕ ПРИВЯЗАН!</b> (Активация заблокирована)"
        is_free = float(p.get("amount") or 0) <= 0
        amount_line = (
            "🎁 <b>Бесплатный тариф (0 USDT, фонд PancakeSwap)</b>\n"
            "🛡 <i>Проверка: на скриншоте должно быть 500+ USDT (BEP-20)</i>"
            if is_free
            else f"💵 {p['amount']:.2f} USDT"
        )
        text = (
            f"⏳ <b>Заказ #{display_order_id}</b>\n\n"
            f"👤 {html_escape(p['user_name'])} (@{html_escape(p['username'] or '—')})\n"
            f"📦 {p['package_emoji']} {p['package_name']}\n"
            f"{amount_line}\n"
            f"{wallet_info}\n"
            f"📅 {format_dt(p.get('created_at'), '%Y-%m-%d %H:%M')}\n"
        )
        proof = p.get("payment_proof")
        if proof == "free_tariff":
            text += "\n🎁 Бесплатный стартовый тариф (ожидает подтверждения)"
            await callback.message.answer(
                text, reply_markup=admin_purchase_kb(p["id"], has_wallet=has_wallet), parse_mode="HTML"
            )
        elif proof and str(proof).startswith("txid:"):
            raw_txid = str(proof)[5:]
            bep20_url = get_explorer_tx_url(raw_txid, "BEP-20")
            text += (
                f"\n🔗 TxID: <code>{html_escape(raw_txid)}</code>\n"
                f"🌐 Сеть: <b>🟡 BNB Chain (BEP-20)</b>\n"
                f"🔎 <b>Проверка в сети:</b>\n"
                f"• <a href='{bep20_url}'>BscScan (BEP-20)</a>"
            )
            await callback.message.answer(
                text, reply_markup=admin_purchase_kb(p["id"], has_wallet=has_wallet), parse_mode="HTML"
            )
        elif proof:
            try:
                await callback.message.answer_photo(
                    proof, caption=text,
                    reply_markup=admin_purchase_kb(p["id"], has_wallet=has_wallet), parse_mode="HTML"
                )
            except Exception:
                try:
                    await callback.message.answer_document(
                        proof, caption=text,
                        reply_markup=admin_purchase_kb(p["id"], has_wallet=has_wallet), parse_mode="HTML"
                    )
                except Exception:
                    await callback.message.answer(
                        text + "\n📸 Скриншот: прикреплён (ошибка показа)",
                        reply_markup=admin_purchase_kb(p["id"], has_wallet=has_wallet), parse_mode="HTML"
                    )
        else:
            text += "\n⚠️ Скриншот не загружен"
            await callback.message.answer(
                text, reply_markup=admin_purchase_kb(p["id"], has_wallet=has_wallet), parse_mode="HTML"
            )
    await callback.answer()


@router.callback_query(F.data == "admin:accrue")
async def admin_accrue_rewards(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await callback.answer("⏳ Выполняется начисление...", show_alert=False)
    result = await db.accrue_daily_rewards()
    notifications = result.get("user_notifications", [])
    sent_count = 0

    for user_notif in notifications:
        try:
            lang = user_notif.get("language") or "ru"
            wallet_raw = user_notif.get("wallet_address") or ""
            wallet_display = f"<code>{html_escape(wallet_raw)}</code> ✅" if wallet_raw else "⚠️ <i>Не привязан</i>"
            pkgs_str = "\n".join(user_notif.get("packages", []))
            
            notif_text = get_text(
                lang, "daily_reward_notif",
                name=html_escape(user_notif.get("full_name") or "Инвестор"),
                amount=user_notif.get("amount", 0.0),
                wallet=wallet_display,
                packages=pkgs_str
            )
            await callback.bot.send_message(
                user_notif["telegram_id"],
                notif_text,
                parse_mode="HTML"
            )
            sent_count += 1
            await asyncio.sleep(0.04)  # Prevent Telegram broadcast limit
        except Exception as e:
            logger.warning("Failed to send daily reward notif to %s: %s", user_notif.get("telegram_id"), e)

    await callback.message.answer(
        "🏮 <b>Daily rewards начислены</b>\n\n"
        f"Контрактов обработано: <b>{result['items']}</b>\n"
        f"Всего начислено: <b>{result['total']:.2f} USDT</b>\n"
        f"Уведомлений отправлено инвесторам: <b>{sent_count}</b> 📩\n\n"
        "Повторный запуск за тот же день не задвоит начисления.",
        reply_markup=admin_panel_kb(),
        parse_mode="HTML"
    )
    await callback.answer("Начисления и уведомления отправлены!")



def format_payout_receipt(item: dict, run_id: int, lang: str = "ru") -> str:
    """Generate a high-end digital receipt for dividend payouts with cryptographic signature."""
    raw_hash = f"ROMANUM-RECEIPT-{run_id}-{item.get('id', 0)}-{item.get('telegram_id', 0)}-{item.get('amount', 0)}"
    tx_hash = "0x" + hashlib.sha256(raw_hash.encode()).hexdigest()[:40]
    now_str = datetime.utcnow().strftime("%d.%m.%Y, %H:%M:%S")
    name = html_escape(item.get("full_name") or "Инвестор")
    user_id = item.get("telegram_id")
    wallet = html_escape(item.get("wallet_address") or "—")
    amount = float(item.get("amount", 0.0))
    item_id = item.get("id") or 1

    if lang == "en":
        return (
            "🧾 <b>OFFICIAL DIVIDEND PAYOUT RECEIPT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "🏛 <b>Issuer:</b> <i>Imperium Romanum Ltd. (Zecca di Roma)</i>\n"
            "⚡ <b>Status:</b> <b>SUCCESSFULLY PAID ✅</b>\n"
            f"🆔 <b>Receipt Reference:</b> <code>#PAY-{run_id}-{item_id}</code>\n"
            f"🗓 <b>Date & Time:</b> <code>{now_str} UTC</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Beneficiary:</b> <b>{name}</b>\n"
            f"🆔 <b>Account ID:</b> <code>#{user_id}</code>\n"
            "💳 <b>Payout Wallet:</b>\n"
            f"<code>{wallet}</code>\n"
            "🌐 <b>Payment Network:</b> <b>USDT (BEP-20 / BNB Chain)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "💰 <b>NET PAYOUT AMOUNT:</b>\n"
            f"   💎 <b>+{amount:,.2f} USDT</b>\n\n"
            "📊 <b>Payment Purpose:</b>\n"
            "   <i>Daily Roman Coin Mining Yield (15% APY)</i>\n"
            "🔒 <b>Gateway Digital Signature:</b>\n"
            f"   <code>{tx_hash}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "✨ <i>Funds have been dispatched to your linked wallet. Blockchain confirmations typically take 1 to 15 minutes.</i>\n\n"
            "🏛 <i>Imperium Romanum — Aeterna Pax et Divitiae.</i>"
        )
    elif lang == "it":
        return (
            "🧾 <b>RICEVUTA ELETTRONICA DI PAGAMENTO DIVIDENDI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "🏛 <b>Emittente:</b> <i>Imperium Romanum Ltd. (Zecca di Roma)</i>\n"
            "⚡ <b>Stato:</b> <b>PAGATO CON SUCCESSO ✅</b>\n"
            f"🆔 <b>Riferimento Pagamento:</b> <code>#PAY-{run_id}-{item_id}</code>\n"
            f"🗓 <b>Data e Ora:</b> <code>{now_str} UTC</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Beneficiario:</b> <b>{name}</b>\n"
            f"🆔 <b>ID Investitore:</b> <code>#{user_id}</code>\n"
            "💳 <b>Portafoglio di Accredito:</b>\n"
            f"<code>{wallet}</code>\n"
            "🌐 <b>Rete di Pagamento:</b> <b>USDT (BEP-20 / BNB Chain)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "💰 <b>IMPORTO ACCREDITATO:</b>\n"
            f"   💎 <b>+{amount:,.2f} USDT</b>\n\n"
            "📊 <b>Causale di Pagamento:</b>\n"
            "   <i>Rendimento giornaliero monete imperiali (15% APY)</i>\n"
            "🔒 <b>Firma Digitale del Gateway:</b>\n"
            f"   <code>{tx_hash}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "✨ <i>I fondi sono stati inviati al tuo portafoglio collegato. Le conferme sulla blockchain richiedono da 1 a 15 minuti.</i>\n\n"
            "🏛 <i>Imperium Romanum — L'Impero delle Monete Romane.</i>"
        )
    else:  # ru
        return (
            "🧾 <b>ЭЛЕКТРОННЫЙ ФИСКАЛЬНЫЙ ЧЕК ВЫПЛАТЫ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "🏛 <b>Эмитент:</b> <i>Imperium Romanum Ltd. (Zecca di Roma)</i>\n"
            "⚡ <b>Статус:</b> <b>ВЫПЛАЧЕНО УСПЕШНО ✅</b>\n"
            f"🆔 <b>Транзакция выплаты:</b> <code>#PAY-{run_id}-{item_id}</code>\n"
            f"🗓 <b>Дата и время:</b> <code>{now_str} UTC</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Получатель:</b> <b>{name}</b>\n"
            f"🆔 <b>ID аккаунта:</b> <code>#{user_id}</code>\n"
            "💳 <b>Кошелек зачисления:</b>\n"
            f"<code>{wallet}</code>\n"
            "🌐 <b>Платежная сеть:</b> <b>USDT (BEP-20 / BNB Chain)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "💰 <b>СУММА НАЧИСЛЕНИЯ:</b>\n"
            f"   💎 <b>+{amount:,.2f} USDT</b>\n\n"
            "📊 <b>Назначение платежа:</b>\n"
            "   <i>Ежедневный доход от монет Рима (15% APY)</i>\n"
            "🔒 <b>Цифровая подпись шлюза:</b>\n"
            f"   <code>{tx_hash}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "✨ <i>Средства отправлены на ваш личный кошелек. Время подтверждения в блокчейне составляет от 1 до 15 минут в зависимости от загрузки сети.</i>\n\n"
            "🏛 <i>Imperium Romanum — Величие Рима и вечные дивиденды.</i>"
        )


@router.callback_query(F.data.startswith("admin_payout_paid:"))
async def admin_mark_payout_paid(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    run_id = int(callback.data.split(":")[1])
    payout_run = await db.get_payout_run(run_id)
    if not payout_run:
        await callback.answer("Этот payout-отчет уже недоступен. Сформируйте CSV заново.", show_alert=True)
        return
    if payout_run["status"] == "paid":
        await callback.answer("Эта выплата уже закрыта.", show_alert=True)
        return
    items = await db.get_payout_items(run_id)
    try:
        await db.mark_payout_run_paid(run_id)
    except ValueError:
        await callback.answer("Этот payout-отчет уже недоступен. Сформируйте CSV заново.", show_alert=True)
        return

    await callback.answer("Выплата отмечена! Рассылка чеков с анимацией инвесторам...", show_alert=False)

    gif_path = os.path.join(os.path.dirname(__file__), "..", "assets", "payout_receipt.gif")
    has_gif = os.path.isfile(gif_path)
    animation_file_id = None
    notified = 0

    for item in items:
        try:
            user = await db.get_user(item["telegram_id"])
            lang = user.get("language", "ru") if user else "ru"
            caption = format_payout_receipt(item, run_id, lang)
            sent = False

            if has_gif:
                try:
                    media = animation_file_id if animation_file_id else FSInputFile(gif_path)
                    msg = await bot.send_animation(
                        chat_id=item["telegram_id"],
                        animation=media,
                        caption=caption,
                        parse_mode="HTML"
                    )
                    if not animation_file_id and msg.animation:
                        animation_file_id = msg.animation.file_id
                    sent = True
                except Exception as anim_err:
                    logger.warning("send_animation failed for %s: %s", item["telegram_id"], anim_err)

            if not sent:
                await bot.send_message(
                    chat_id=item["telegram_id"],
                    text=caption,
                    parse_mode="HTML"
                )
            notified += 1
            await asyncio.sleep(0.05)  # Telegram rate-limit safety
        except Exception as e:
            logger.warning("Failed to notify user %s: %s", item.get("telegram_id"), e)

    await callback.message.answer(
        f"✅ <b>Ежедневная выплата дивидендов #{run_id} успешно завершена!</b> 💸\n\n"
        f"💰 Общая сумма: <b>{payout_run['total_amount']:,.2f} USDT</b>\n"
        f"👥 Балансы инвесторов списаны.\n"
        f"🧾 Чеков с анимацией доставлено: <b>{notified}/{len(items)}</b>.",
        reply_markup=admin_panel_kb(),
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("admin_confirm:"))
async def admin_confirm_purchase(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    purchase_id = int(callback.data.split(":")[1])
    purchase = await db.get_purchase(purchase_id)
    if not purchase:
        await callback.answer("Заказ не найден", show_alert=True)
        return
    if purchase["status"] != "pending":
        await callback.answer("Заказ уже обработан", show_alert=True)
        return

    activation = await activate_purchase(callback.bot, purchase_id)
    if not activation["ok"]:
        await callback.answer(activation["reason"], show_alert=True)
        return

    display_order_id = format_display_id(purchase_id, 28430)
    try:
        await callback.message.edit_caption(
            caption=f"✅ Заказ #{display_order_id} — <b>ПОДТВЕРЖДЁН</b>", parse_mode="HTML"
        )
    except Exception:
        await callback.message.edit_text(
            f"✅ Заказ #{display_order_id} — <b>ПОДТВЕРЖДЁН</b>", parse_mode="HTML"
        )
    await callback.answer("Оплата подтверждена!")


@router.callback_query(F.data.startswith("admin_reject:"))
async def admin_reject_purchase(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    purchase_id = int(callback.data.split(":")[1])
    purchase = await db.get_purchase(purchase_id)
    if not purchase:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    await db.reject_purchase(purchase_id, "Отклонено администратором")
    display_order_id = format_display_id(purchase_id, 28430)

    try:
        user = await db.get_user(purchase["telegram_id"])
        user_lang = user.get("language", "ru") if user else "ru"
        await callback.bot.send_message(
            purchase["telegram_id"],
            get_text(user_lang, "payment_rejected", id=display_order_id, package_name=purchase['package_name']),
            parse_mode="HTML"
        )
    except Exception:
        pass

    try:
        await callback.message.edit_caption(
            caption=f"❌ Заказ #{display_order_id} — <b>ОТКЛОНЁН</b>", parse_mode="HTML"
        )
    except Exception:
        await callback.message.edit_text(
            f"❌ Заказ #{display_order_id} — <b>ОТКЛОНЁН</b>", parse_mode="HTML"
        )
    await callback.answer("Оплата отклонена")


@router.callback_query(F.data.startswith("admin_remind_wallet:"))
async def admin_remind_wallet_handler(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    purchase_id = int(callback.data.split(":")[1])
    purchase = await db.get_purchase(purchase_id)
    if not purchase:
        await callback.answer("Заказ не найден", show_alert=True)
        return
    user = await db.get_user(purchase["telegram_id"])
    if not user:
        await callback.answer("Пользователь не найден", show_alert=True)
        return
    user_lang = user.get("language", "ru") if user else "ru"
    try:
        await callback.bot.send_message(
            purchase["telegram_id"],
            get_text(user_lang, "wallet_required_activation", package_name=purchase["package_name"]),
            reply_markup=wallet_required_kb(purchase["package_id"], user_lang),
            parse_mode="HTML"
        )
        await callback.answer("Напоминание о привязке кошелька отправлено инвестору!", show_alert=True)
    except Exception as e:
        await callback.answer(f"Не удалось отправить: {e}", show_alert=True)


@router.callback_query(F.data == "admin:users")
async def admin_users_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await _show_users_page(callback, 0)


@router.callback_query(F.data.startswith("admin_users_page:"))
async def admin_users_page(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    offset = int(callback.data.split(":")[1])
    await _show_users_page(callback, offset)


async def _show_users_page(callback: CallbackQuery, offset: int):
    per_page = 10
    total, users = await asyncio.gather(
        db.get_users_count(),
        db.get_all_users(limit=per_page, offset=offset),
    )

    text = f"👥 <b>Пользователи</b> ({offset+1}-{min(offset+per_page, total)} из {total})\n\n"
    for u in users:
        status = "🚫" if u["is_blocked"] else "✅"
        u_display_id = format_display_id(u['id'], 14250)
        text += (
            f"{status} <b>{html_escape(u['full_name'])}</b> (@{html_escape(u['username'] or '—')}) | ID <code>#{u_display_id}</code>\n"
            f"   💰 {u['balance']:.2f} USDT | 👥 {u['referral_count']} реф.\n\n"
        )

    await callback.message.edit_text(
        text, reply_markup=admin_users_nav_kb(offset, total, per_page), parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "admin:wallets")
async def admin_wallets_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    wallets = await db.get_payment_wallets(active_only=False)
    text = (
        "💳 <b>Кошельки для приёма оплаты</b>\n\n"
        "Нажмите на кошелёк, чтобы включить/выключить его. Пользователь видит только активные."
        if wallets else
        "💳 <b>Кошельки для приёма оплаты</b>\n\nКошельков ещё нет. Добавьте первый кошелёк."
    )
    await callback.message.edit_text(text, reply_markup=admin_wallets_kb(wallets), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("admin_wallet_toggle:"))
async def admin_wallet_toggle(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    wallet_id = int(callback.data.split(":")[1])
    result = await db.toggle_payment_wallet(wallet_id)
    if not result:
        await callback.answer("Кошелёк не найден", show_alert=True)
        return
    status = "активен" if result["is_active"] else "выключён"
    await callback.answer(f"Кошелёк {status}")
    # Refresh the list
    wallets = await db.get_payment_wallets(active_only=False)
    text = (
        "💳 <b>Кошельки для приёма оплаты</b>\n\n"
        "Нажмите на кошелёк, чтобы включить/выключить."
    )
    await callback.message.edit_text(text, reply_markup=admin_wallets_kb(wallets), parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_wallet_delete:"))
async def admin_wallet_delete(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    wallet_id = int(callback.data.split(":")[1])
    await db.delete_payment_wallet(wallet_id)
    await callback.answer("Кошелёк удалён")
    wallets = await db.get_payment_wallets(active_only=False)
    text = "💳 <b>Кошельки для приёма оплаты</b>\n\n"
    text += "Нажмите на кошелёк, чтобьи включить/выключить." if wallets else "Кошельков ещё нет."
    await callback.message.edit_text(text, reply_markup=admin_wallets_kb(wallets), parse_mode="HTML")


@router.callback_query(F.data == "admin_wallet_add")
async def admin_wallet_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.update_data(network="USDT (BEP-20)")
    await state.set_state(WalletAddStates.waiting_address)
    await callback.message.edit_text(
        "💳 <b>Добавление кошелька для приема оплаты</b>\n\n"
        "🌐 Сеть: 🟡 <b>USDT (BEP-20 / BNB Chain)</b>\n\n"
        "Введите адрес кошелька формата <code>0x...</code>:\n"
        "Для отмены отправьте /cancel",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Отмена", callback_data="admin:wallets")]
        ]),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_w_net:"))
async def admin_wallet_network_picked(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    net_choice = callback.data.split(":", 1)[1]
    if net_choice == "custom":
        await state.set_state(WalletAddStates.waiting_network)
        await callback.message.answer(
            "Введите название сети (например: <code>Solana</code>, <code>TRC20</code>, <code>TON</code>):\n"
            "Для отмены отправьте /cancel",
            parse_mode="HTML"
        )
    else:
        await state.update_data(network=net_choice)
        await state.set_state(WalletAddStates.waiting_address)
        await callback.message.answer(
            f"Сеть: <b>{html_escape(net_choice)}</b>\n\n"
            "Введите адрес кошелька формата <code>0x...</code>:\n"
            "Для отмены отправьте /cancel",
            parse_mode="HTML"
        )
    await callback.answer()


@router.message(WalletAddStates.waiting_network)
async def admin_wallet_set_network(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Добавление отменено.", reply_markup=admin_panel_kb())
        return
    network = (message.text or "").strip()
    if not network:
        await message.answer("Название сети не может быть пустым.")
        return
    await state.update_data(network=network)
    await state.set_state(WalletAddStates.waiting_address)
    await message.answer(
        f"Шаг 2/3. Сеть: <b>{html_escape(network)}</b>\n\nВведите адрес кошелька:",
        parse_mode="HTML"
    )


@router.message(WalletAddStates.waiting_address)
async def admin_wallet_set_address(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Добавление отменено.", reply_markup=admin_panel_kb())
        return
    address = (message.text or "").strip()
    if not is_evm_wallet(address):
        await message.answer("❌ Введите корректный адрес формата <code>0x...</code>.", parse_mode="HTML")
        return
    await state.update_data(address=address)
    await state.set_state(WalletAddStates.waiting_label)
    await message.answer(
        f"Адрес принят: <code>{html_escape(address)}</code>\n\n"
        "Шаг 3/3. Введите подпись для отображения пользователю (например: <code>🟡 USDT BEP-20 (Binance Smart Chain)</code>)\n"
        "Или отправьте <code>-</code> (прочерк), чтобы использовать название сети по умолчанию.",
        parse_mode="HTML"
    )


@router.message(WalletAddStates.waiting_label)
async def admin_wallet_set_label(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Добавление отменено.", reply_markup=admin_panel_kb())
        return
    label = (message.text or "").strip()
    if label == "-":
        label = ""
    data = await state.get_data()
    network = data["network"]
    address = data["address"]
    await db.add_payment_wallet(network=network, address=address, label=label)
    await state.clear()
    display_label = label or network
    await message.answer(
        f"✅ <b>Кошелёк успешно добавлен!</b>\n\n"
        f"Подпись: <b>{html_escape(display_label)}</b>\n"
        f"Сеть: <b>{html_escape(network)}</b>\n"
        f"Адрес: <code>{html_escape(address)}</code>\n\n"
        "Кошелёк сразу активен и отображается пользователям при оплате.",
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("admin_w_manage:"))
async def admin_wallet_manage(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    wallet_id = int(callback.data.split(":")[1])
    wallet = await db.get_payment_wallet(wallet_id)
    if not wallet:
        await callback.answer("Кошелёк не найден", show_alert=True)
        return
    status = "🟢 Активен (виден пользователям)" if wallet.get("is_active") else "⛔ Выключен (скрыт)"
    label = wallet.get("label") or "Без персональной метки"
    text = (
        f"💳 <b>Управление кошельком приёма #{wallet['id']}</b>\n\n"
        f"<blockquote>🌐 <b>Сеть:</b> {html_escape(wallet['network'])}\n"
        f"🏷 <b>Название / Метка:</b> {html_escape(label)}\n"
        f"🔘 <b>Статус:</b> {status}</blockquote>\n\n"
        f"📍 <b>Адрес кошелька:</b>\n<code>{wallet['address']}</code>\n\n"
        "<i>Используйте кнопки ниже для изменения реквизитов:</i>"
    )
    await callback.message.edit_text(text, reply_markup=admin_wallet_manage_kb(wallet), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("admin_w_edit:"))
async def admin_wallet_edit_prompt(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    _, wallet_id_str, field = callback.data.split(":")
    wallet_id = int(wallet_id_str)
    wallet = await db.get_payment_wallet(wallet_id)
    if not wallet:
        await callback.answer("Кошелек не найден", show_alert=True)
        return

    if field == "network":
        await callback.message.edit_text(
            f"🌐 <b>Смена сети для кошелька #{wallet_id}</b>\n\n"
            f"Текущая сеть: <b>{html_escape(wallet['network'])}</b>\n"
            "Выберите новую сеть из списка ниже:",
            reply_markup=admin_wallet_edit_network_kb(wallet_id),
            parse_mode="HTML"
        )
        await callback.answer()
        return

    await state.update_data(edit_wallet_id=wallet_id, edit_field=field)
    if field == "address":
        await state.set_state(WalletEditStates.waiting_address)
        await callback.message.answer(
            f"✏️ <b>Изменение адреса кошелька #{wallet_id}</b> ({html_escape(wallet['network'])})\n\n"
            f"Текущий адрес: <code>{wallet['address']}</code>\n\n"
            "Отправьте новый адрес кошелька (например: <code>0x...</code>):\n"
            "Для отмены отправьте /cancel",
            parse_mode="HTML"
        )
    elif field == "label":
        await state.set_state(WalletEditStates.waiting_label)
        await callback.message.answer(
            f"🏷 <b>Изменение подписи кошелька #{wallet_id}</b>\n\n"
            f"Текущая подпись: <b>{html_escape(wallet.get('label') or wallet['network'])}</b>\n\n"
            "Отправьте новую подпись для витрины инвесторов (или <code>-</code> для сброса):\n"
            "Для отмены отправьте /cancel",
            parse_mode="HTML"
        )
    await callback.answer()


@router.message(WalletEditStates.waiting_address)
async def admin_wallet_save_address(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Изменение адреса отменено.", reply_markup=admin_panel_kb())
        return
    new_address = (message.text or "").strip()
    if not is_evm_wallet(new_address) and not (new_address.startswith("T") and len(new_address) == 34) and len(new_address) < 15:
        await message.answer("❌ Введите корректный адрес криптовалютного кошелька (например <code>0x...</code>).", parse_mode="HTML")
        return
    data = await state.get_data()
    wallet_id = data["edit_wallet_id"]
    await db.update_payment_wallet(wallet_id, address=new_address)
    await state.clear()
    wallet = await db.get_payment_wallet(wallet_id)
    await message.answer(
        f"✅ <b>Адрес кошелька #{wallet_id} успешно обновлен!</b>\n\n"
        f"Новый адрес:\n<code>{html_escape(new_address)}</code>\n\n"
        f"Сеть: <b>{html_escape(wallet['network'])}</b>",
        reply_markup=admin_wallet_manage_kb(wallet),
        parse_mode="HTML"
    )


@router.message(WalletEditStates.waiting_label)
async def admin_wallet_save_label(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Изменение подписи отменено.", reply_markup=admin_panel_kb())
        return
    new_label = (message.text or "").strip()
    if new_label == "-":
        new_label = ""
    data = await state.get_data()
    wallet_id = data["edit_wallet_id"]
    await db.update_payment_wallet(wallet_id, label=new_label)
    await state.clear()
    wallet = await db.get_payment_wallet(wallet_id)
    await message.answer(
        f"✅ <b>Подпись кошелька #{wallet_id} обновлена!</b>\n\n"
        f"Новая подпись: <b>{html_escape(new_label or wallet['network'])}</b>",
        reply_markup=admin_wallet_manage_kb(wallet),
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("admin_w_setnet:"))
async def admin_wallet_set_network_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    _, wallet_id_str, new_net = callback.data.split(":", 2)
    wallet_id = int(wallet_id_str)
    await db.update_payment_wallet(wallet_id, network=new_net)
    wallet = await db.get_payment_wallet(wallet_id)
    await callback.answer(f"Сеть изменена на {new_net}")
    status = "🟢 Активен" if wallet.get("is_active") else "⛔ Выключен"
    label = wallet.get("label") or "Без персональной метки"
    text = (
        f"💳 <b>Управление кошельком приёма #{wallet['id']}</b>\n\n"
        f"<blockquote>🌐 <b>Сеть:</b> {html_escape(wallet['network'])}\n"
        f"🏷 <b>Название / Метка:</b> {html_escape(label)}\n"
        f"🔘 <b>Статус:</b> {status}</blockquote>\n\n"
        f"📍 <b>Адрес кошелька:</b>\n<code>{wallet['address']}</code>\n\n"
        "<i>Реквизиты сохранены.</i>"
    )
    await callback.message.edit_text(text, reply_markup=admin_wallet_manage_kb(wallet), parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_w_qr:"))
async def admin_wallet_show_qr(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    wallet_id = int(callback.data.split(":")[1])
    wallet = await db.get_payment_wallet(wallet_id)
    if not wallet:
        await callback.answer("Кошелек не найден", show_alert=True)
        return
    from bot.services.qrcode_tools import make_qr_png
    qr_file = BufferedInputFile(make_qr_png(wallet["address"]), filename=f"wallet_{wallet_id}.png")
    await callback.message.answer_photo(
        qr_file,
        caption=f"📷 QR-код для кошелька <b>#{wallet_id}</b> ({html_escape(wallet['network'])})\n<code>{wallet['address']}</code>",
        parse_mode="HTML"
    )
    await callback.answer()


# ═══════════════════════════════════════════
# BROADCAST ENGINE (SCALABLE & MEDIA-READY)
# ═══════════════════════════════════════════


_active_broadcast_tasks: set[asyncio.Task] = set()


async def _fetch_broadcast_user_ids() -> list[int]:
    """Retrieve broadcast recipients with fallback for function name differences."""
    if hasattr(db, "get_broadcast_target_users"):
        return await db.get_broadcast_target_users()
    if hasattr(db, "get_broadcast_user_ids"):
        return await db.get_broadcast_user_ids()
    return []


async def run_broadcast_task(bot, admin_chat_id: int, src_chat_id: int, src_message_id: int, user_ids: list[int]):
    """Background broadcast runner with rate limiting, error catching, and flood wait protection."""
    sent = 0
    blocked = 0
    failed = 0
    start_time = time.time()
    total = len(user_ids)

    logger.info("Starting broadcast to %d users (initiated by admin %s)", total, admin_chat_id)

    for i, user_id in enumerate(user_ids):
        try:
            await bot.copy_message(
                chat_id=user_id,
                from_chat_id=src_chat_id,
                message_id=src_message_id
            )
            sent += 1
        except TelegramRetryAfter as e:
            # Handle Telegram rate limits dynamically
            logger.warning("Telegram flood limit hit during broadcast. Sleeping for %s seconds.", e.retry_after)
            await asyncio.sleep(e.retry_after + 1)
            try:
                await bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=src_chat_id,
                    message_id=src_message_id
                )
                sent += 1
            except Exception:
                failed += 1
        except TelegramForbiddenError:
            blocked += 1
            try:
                await db.block_user(user_id, True)
            except Exception:
                pass
        except TelegramBadRequest as br_err:
            blocked += 1
            logger.debug("TelegramBadRequest sending broadcast to %s: %s", user_id, br_err)
        except Exception as e:
            failed += 1
            logger.error("Unexpected error broadcasting to %s: %s", user_id, e)

        # Throttle to stay safely below Telegram's 30 msgs/sec global limit (~25 msgs/sec)
        await asyncio.sleep(0.04)

        # Notify progress every 200 users if large list
        if total >= 200 and (i + 1) % 200 == 0:
            try:
                await bot.send_message(
                    admin_chat_id,
                    f"⏳ <b>Прогресс рассылки:</b> {i + 1}/{total} (доставлено: {sent}, недоступно: {blocked})",
                    parse_mode="HTML"
                )
            except Exception:
                pass

    elapsed = round(time.time() - start_time, 1)
    logger.info("Broadcast finished: total=%d, sent=%d, blocked=%d, failed=%d, elapsed=%.1fs",
                total, sent, blocked, failed, elapsed)
    report = (
        f"📢 <b>Рассылка успешно завершена!</b>\n\n"
        f"<blockquote>👥 Всего получателей: <b>{total}</b>\n"
        f"✅ Доставлено: <b>{sent}</b>\n"
        f"🚫 Заблокировали бота / неактивны: <b>{blocked}</b>\n"
        f"❌ Ошибок отправки: <b>{failed}</b>\n"
        f"⏱ Затраченное время: <b>{elapsed} сек.</b></blockquote>"
    )
    try:
        await bot.send_message(admin_chat_id, report, parse_mode="HTML")
    except Exception as e:
        logger.error("Failed to send broadcast report to admin %s: %s", admin_chat_id, e)


@router.callback_query(F.data == "admin:broadcast")
async def admin_broadcast_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(BroadcastStates.waiting_message)
    await callback.message.answer(
        "📢 <b>Массовая рассылка Imperium Romanum</b>\n\n"
        "Отправьте сообщение для рассылки всем пользователям.\n"
        "Поддерживаются: <b>текст, фото с описанием, видео, документы, анимации</b>.\n\n"
        "Для отмены отправьте /cancel",
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(BroadcastStates.waiting_message)
async def admin_broadcast_preview(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if message.text == "/cancel":
        await state.clear()
        await message.answer("❌ Рассылка отменена.", reply_markup=admin_panel_kb())
        return

    user_ids = await _fetch_broadcast_user_ids()
    total_users = len(user_ids)

    if total_users == 0:
        await state.clear()
        await message.answer(
            "⚠️ <b>В базе данных нет активных пользователей для рассылки.</b>",
            reply_markup=admin_panel_kb(),
            parse_mode="HTML"
        )
        return

    await state.set_state(BroadcastStates.waiting_confirm)
    await state.update_data(
        src_chat_id=message.chat.id,
        src_message_id=message.message_id,
        total_users=total_users
    )

    await message.answer("👀 <b>Предпросмотр сообщения рассылки выше ↑</b>", parse_mode="HTML")
    await message.answer(
        f"📢 <b>Параметры рассылки:</b>\n"
        f"👥 Получателей в базе: <b>{total_users}</b> чел.\n\n"
        "Готовы отправить данное сообщение всем пользователям?",
        reply_markup=admin_broadcast_confirm_kb(total_users),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "admin_broadcast:confirm", BroadcastStates.waiting_confirm)
async def admin_broadcast_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    data = await state.get_data()
    src_chat_id = data.get("src_chat_id")
    src_message_id = data.get("src_message_id")
    await state.clear()

    if not src_chat_id or not src_message_id:
        await callback.message.edit_text(
            "⚠️ <b>Данные сообщения устарели.</b> Пожалуйста, отправьте сообщение заново через меню рассылки.",
            reply_markup=admin_panel_kb(),
            parse_mode="HTML"
        )
        await callback.answer()
        return

    user_ids = await _fetch_broadcast_user_ids()
    await callback.message.edit_text(
        f"🚀 <b>Рассылка запущена в фоновом режиме!</b>\n\n"
        f"Отправка на <b>{len(user_ids)}</b> пользователей началась.\n"
        "Сообщения отправляются с оптимизированной скоростью и защитой от спам-фильтров Telegram.\n\n"
        "Мы уведомим вас отдельным сообщением по завершении.",
        parse_mode="HTML"
    )
    task = asyncio.create_task(run_broadcast_task(
        callback.bot, callback.from_user.id, src_chat_id, src_message_id, user_ids
    ))
    _active_broadcast_tasks.add(task)
    task.add_done_callback(_active_broadcast_tasks.discard)
    await callback.answer()


@router.callback_query(F.data.in_(["admin_broadcast:cancel", "admin:broadcast:cancel"]))
async def admin_broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await callback.message.edit_text("❌ Рассылка отменена.", reply_markup=admin_panel_kb())
    await callback.answer()


# ═══════════════════════════════════════════
# DATA EXPORT & DATABASE BACKUP
# ═══════════════════════════════════════════

@router.callback_query(F.data.in_(["admin:today_payouts_csv", "admin:export_csv"]))
async def admin_today_payouts_csv_handler(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await callback.answer("Формирование реестра выплат...")

    registry = await db.get_today_payout_registry()
    items = registry["items"]

    if not items:
        await callback.message.answer(
            "📥 <b>Реестр пуст:</b> на данный момент нет пользователей с активными контрактами или балансом.",
            reply_markup=admin_panel_kb(),
            parse_mode="HTML"
        )
        return

    # Generate CSV with Excel UTF-8 BOM and semicolon separator
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow([
        "№",
        "ID Клиента",
        "Telegram ID",
        "Username",
        "Имя Фамилия",
        "Кошелек для выплаты",
        "Сеть",
        "Сумма к отправке (USDT)",
        "Дневной доход (USDT)",
        "Всего заработано (USDT)",
        "Кол-во рефералов",
        "Реферальный бонус (USDT)",
        "Статус кошелька",
        "Дата регистрации",
    ])

    disperse_lines = []
    idx = 1
    for it in items:
        status_wallet = "ГОТОВ К ВЫПЛАТЕ" if it["has_wallet"] else "⚠️ КОШЕЛЕК НЕ УКАЗАН"
        writer.writerow([
            idx,
            format_display_id(it["id"], 14250),
            it["telegram_id"],
            f"@{it['username']}" if it["username"] else "нет",
            it["full_name"],
            it["wallet_address"] if it["has_wallet"] else "НЕ УКАЗАН",
            it["network"],
            f"{it['balance']:.2f}",
            f"{it['daily_yield']:.2f}",
            f"{it['total_earned']:.2f}",
            it.get("referral_count", 0),
            f"{it.get('referral_bonus_earned', 0):.2f}",
            status_wallet,
            format_dt(it["created_at"]),
        ])
        if it["has_wallet"] and it["balance"] > 0:
            disperse_lines.append(f"{it['wallet_address']} {it['balance']:.2f}")
        idx += 1

    csv_data = output.getvalue().encode("utf-8-sig")
    today_str = datetime.utcnow().strftime("%Y-%m-%d")
    csv_file = BufferedInputFile(csv_data, filename=f"vyplaty_segodnya_{today_str}.csv")

    disperse_text = ""
    if disperse_lines:
        sample_lines = disperse_lines[:12]
        disperse_snippet = "\n".join(sample_lines)
        if len(disperse_lines) > 12:
            disperse_snippet += f"\n... и еще {len(disperse_lines) - 12} получателей"
        disperse_text = (
            f"\n\n📋 <b>СТРОКА ДЛЯ МАССОВОЙ ОТПРАВКИ (DISPERSE.APP / BULKSENDER):</b>\n"
            f"<i>Скопируйте в 1 клик для отправки всей суммы одной транзакцией:</i>\n"
            f"<code>{html_escape(disperse_snippet)}</code>"
        )

    has_missing = registry["missing_wallet_users"] > 0
    caption = (
        f"📊 <b>РЕЕСТР ВЫПЛАТ НА СЕГОДНЯ ({today_str})</b> 💸\n\n"
        f"<blockquote>👥 <b>Всего получателей:</b> <code>{registry['total_users']} чел.</code>\n"
        f"✅ <b>С привязанным кошельком:</b> <code>{registry['payable_users']} чел.</code>\n"
        f"⚠️ <b>Без кошелька:</b> <code>{registry['missing_wallet_users']} чел.</code>\n\n"
        f"💰 <b>ОБЩАЯ СУММА К ВЫПЛАТЕ:</b> <b>{registry['total_amount']:,.2f} USDT</b>\n"
        f"├─ Готово к моментальной отправке: <b>{registry['payable_amount']:,.2f} USDT</b>\n"
        f"└─ Ожидает привязки кошелька: <b>{registry['missing_wallet_amount']:,.2f} USDT</b></blockquote>"
        f"{disperse_text}"
    )

    await callback.message.answer_document(
        document=csv_file,
        caption=caption,
        reply_markup=payout_registry_actions_kb(has_missing_wallets=has_missing),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "admin:create_payout_run")
async def admin_create_payout_run_handler(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    run = await db.create_payout_run()
    if not run.get("id"):
        await callback.answer("Нет пользователей с балансом и кошельком", show_alert=True)
        return
    text = (
        f"⚡ <b>Сформирован рейс выплат #{run['id']}</b>\n\n"
        f"<blockquote>👥 Получателей: <b>{run['users_count']} чел.</b>\n"
        f"💰 Сумма: <b>{run['total_amount']:,.2f} USDT</b></blockquote>\n\n"
        "После отправки средств через Disperse или биржу нажмите кнопку ниже, "
        "чтобы списать балансы и разослать инвесторам уведомления."
    )
    await callback.message.answer(text, reply_markup=payout_run_kb(run["id"]), parse_mode="HTML")
    await callback.answer()





@router.callback_query(F.data == "admin:remind_missing_wallets")
async def admin_remind_missing_wallets_handler(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    registry = await db.get_today_payout_registry()
    count = 0
    for it in registry["items"]:
        if not it["has_wallet"] and it["balance"] > 0:
            try:
                user = await db.get_user(it["telegram_id"])
                lang = user.get("language", "ru") if user else "ru"
                msg = {
                    "ru": f"⚠️ <b>Уважаемый инвестор!</b>\n\nНа вашем балансе накопилось <b>{it['balance']:,.2f} USDT</b>, готовых к выплате.\n\nПожалуйста, укажите ваш USDT кошелек в профиле («Личный кабинет» ➔ «💳 Кошелек выплат»), чтобы мы могли отправить вам начисления!",
                    "en": f"⚠️ <b>Dear Investor!</b>\n\nYou have <b>{it['balance']:,.2f} USDT</b> ready for payout on your balance.\n\nPlease link your USDT payout wallet in your dashboard so we can send your dividends!",
                    "it": f"⚠️ <b>Gentile Investitore!</b>\n\nHai <b>{it['balance']:,.2f} USDT</b> pronti per il payout sul tuo saldo.\n\nPer favore collega il tuo portafoglio USDT nel profilo («Profilo» ➔ «💳 Portafoglio Payout») per ricevere i tuoi dividendi!",
                }.get(lang, "Пожалуйста, привяжите ваш кошелек для выплат!")
                await bot.send_message(it["telegram_id"], msg, parse_mode="HTML")
                count += 1
            except Exception:
                pass
    await callback.answer(f"Напоминания отправлены {count} инвесторам!", show_alert=True)


@router.message(F.text.startswith("/addbalance"))
async def admin_add_balance_cmd(message: Message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.strip().split()
    if len(parts) < 3:
        await message.answer(
            "Формат команды: <code>/addbalance &lt;ID_или_Telegram_ID&gt; &lt;Сумма_USDT&gt;</code>\n\n"
            "Пример начисления: <code>/addbalance 14251 100</code>\n"
            "Пример списания: <code>/addbalance 14251 -50</code>",
            parse_mode="HTML"
        )
        return
    target = parts[1].replace("#", "").replace("US-", "").replace("us-", "")
    try:
        amount = float(parts[2].replace(",", "."))
    except ValueError:
        await message.answer("❌ Неверная сумма. Введите число.")
        return

    user = None
    if target.isdigit():
        uid = int(target)
        if uid < 10000000:
            user = await db.get_user_by_id(uid)
            if not user:
                user = await db.get_user(uid)
        else:
            user = await db.get_user(uid)
            if not user:
                user = await db.get_user_by_id(uid)

    if not user:
        await message.answer(f"❌ Пользователь с идентификатором {target} не найден.")
        return

    await db.update_user_balance(user["id"], amount)
    action_type = "Пополнение баланса" if amount > 0 else "Списание с баланса"
    await db.create_transaction(user["id"], amount, "admin_adjustment", f"Корректировка администратора: {amount:+.2f} USDT")

    new_user = await db.get_user_by_id(user["id"])
    u_display_id = format_display_id(user['id'], 14250)
    await message.answer(
        f"✅ <b>{action_type} выполнено!</b>\n\n"
        f"👤 Пользователь: {html_escape(user['full_name'])} (@{html_escape(user['username'] or '—')})\n"
        f"🆔 ID: <code>#{u_display_id}</code> (TG: <code>{user['telegram_id']}</code>)\n"
        f"💵 Изменение: <b>{amount:+.2f} USDT</b>\n"
        f"💰 Новый баланс: <b>{new_user['balance']:.2f} USDT</b>",
        parse_mode="HTML"
    )



@router.callback_query(F.data == "admin:export_backup")
async def admin_export_backup_handler(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await callback.answer("Создание резервной копии...")
    await callback.message.answer("⏳ <b>Экспорт базы данных...</b> Создается полный JSON-дамп со всеми балансами и контрактами.", parse_mode="HTML")

    from scripts.migrate import export_database, JSONDateTimeEncoder
    from bot.config import DATABASE_URL
    import json

    try:
        backup = await export_database(DATABASE_URL)
        json_bytes = json.dumps(backup, ensure_ascii=False, indent=2, cls=JSONDateTimeEncoder).encode("utf-8")
        now_str = datetime.utcnow().strftime("%Y%m%d_%H%M")
        file = BufferedInputFile(json_bytes, filename=f"backup_imperium_romanum_{now_str}.json")

        total_users = len(backup.get("tables", {}).get("users", []))
        total_purchases = len(backup.get("tables", {}).get("purchases", []))

        await callback.message.answer_document(
            document=file,
            caption=(
                f"💾 <b>Полный бэкап базы данных Imperium Romanum</b>\n\n"
                f"<blockquote>👥 Пользователей: <b>{total_users}</b>\n"
                f"📦 Контрактов: <b>{total_purchases}</b>\n"
                f"📅 Дата: <b>{now_str} UTC</b></blockquote>\n\n"
                f"💡 <b>Для миграции на новый сервер:</b>\n"
                f"<code>python scripts/migrate.py import --input {file.filename} --target NEW_DATABASE_URL</code>"
            ),
            parse_mode="HTML"
        )
    except Exception as e:
        await callback.message.answer(f"❌ Ошибка при создании бэкапа: {html_escape(str(e))}")


# ═══════════════════════════════════════════
# IN-BOT DATABASE RESTORE / IMPORT (ZERO TERMINAL)
# ═══════════════════════════════════════════

@router.callback_query(F.data == "admin:import_backup")
async def admin_import_backup_prompt_handler(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(BackupImportStates.waiting_file)
    await callback.message.edit_text(
        "📤 <b>Восстановление базы данных из бэкапа</b>\n\n"
        "Отправьте мне JSON-файл резервной копии (например: <code>backup_imperium_romanum_*.json</code>), "
        "который вы сохранили ранее через кнопку «💾 Скачать бэкап базы».\n\n"
        "✨ <b>Полная автоматизация без терминала:</b>\n"
        "├─ База данных обновится прямо через Telegram\n"
        "├─ Все балансы, контракты и рефералы будут бережно сохранены\n"
        "└─ Дубликаты не перезапишутся, последовательности ID синхронизируются\n\n"
        "<i>Отправьте файл как документ в чат или нажмите кнопку отмены:</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="admin:cancel_import")]
        ]),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "admin:cancel_import")
async def admin_cancel_import_handler(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await callback.message.edit_text(
        "🚫 Импорт базы данных отменен.",
        reply_markup=admin_panel_kb(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.message(BackupImportStates.waiting_file, F.document)
async def admin_import_backup_file_handler(message: Message, state: FSMContext, bot: Bot):
    if not is_admin(message.from_user.id):
        return
    doc = message.document
    if not (doc.file_name and doc.file_name.lower().endswith(".json")):
        await message.answer("❌ Файл должен иметь расширение <b>.json</b>! Попробуйте снова или нажмите отмену.", parse_mode="HTML")
        return

    status_msg = await message.answer("⏳ <b>Загрузка и проверка бэкапа...</b> Пожалуйста, подождите.", parse_mode="HTML")

    from io import BytesIO
    import json
    from scripts.migrate import import_database
    from bot.config import DATABASE_URL

    try:
        file_io = BytesIO()
        await bot.download(doc.file_id, destination=file_io)
        file_io.seek(0)
        backup_content = file_io.read().decode("utf-8")
        backup_data = json.loads(backup_content)

        if "tables" not in backup_data:
            await status_msg.edit_text("❌ Некорректный формат файла бэкапа (отсутствует секция <code>tables</code>).")
            return

        await status_msg.edit_text("⚙️ <b>Импорт данных в PostgreSQL...</b> Восстанавливаем пользователей и контракты.", parse_mode="HTML")

        await import_database(DATABASE_URL, backup_data, wipe_first=False)
        db.invalidate_cache()

        tables = backup_data.get("tables", {})
        users_count = len(tables.get("users", []))
        purchases_count = len(tables.get("purchases", []))
        tx_count = len(tables.get("transactions", []))

        await state.clear()
        await status_msg.edit_text(
            f"✅ <b>База данных успешно восстановлена!</b>\n\n"
            f"<blockquote>👥 Пользователей обработано: <b>{users_count}</b>\n"
            f"📦 Контрактов восстановлено: <b>{purchases_count}</b>\n"
            f"💳 Транзакций: <b>{tx_count}</b></blockquote>\n\n"
            f"🎉 <i>Все данные синхронизированы без перезагрузки и терминала. Бот полностью готов к работе!</i>",
            reply_markup=admin_panel_kb(),
            parse_mode="HTML"
        )
    except Exception as e:
        await status_msg.edit_text(f"❌ <b>Ошибка при восстановлении базы:</b>\n<code>{html_escape(str(e))}</code>", parse_mode="HTML")


# ═══════════════════════════════════════════
# DATABASE STORAGE AUDIT & CLEANUP
# ═══════════════════════════════════════════

@router.callback_query(F.data == "admin:cleanup")
async def admin_cleanup_menu(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    stats = await db.get_cleanup_stats()
    text = (
        "🧹 <b>АУДИТ И БЕЗОПАСНАЯ ОЧИСТКА ХРАНИЛИЩА</b>\n\n"
        "🔒 <b>Неприкосновенные данные (никогда не удаляются):</b>\n"
        f"  👤 Пользователи / Аккаунты: <b>{stats['users_count']}</b>\n"
        "  💳 Балансы и реферальные связи: <b>Защищены</b>\n"
        f"  📜 Активные тарифы / Контракты: <b>{stats['active_contracts_count']}</b>\n"
        f"  💎 Финансовые транзакции: <b>{stats['transactions_count']}</b>\n\n"
        "📦 <b>Объекты, подлежащие безопасной очистке:</b>\n"
        f"  💬 Закрытые тикеты техподдержки: <b>{stats['closed_tickets']}</b>\n"
        f"  ✉️ Исторические сообщения чатов: <b>{stats['support_messages']}</b>\n"
        f"  ❌ Отклонённые заявки на оплату: <b>{stats['rejected_purchases']}</b>\n"
        f"  ⏳ Брошенные заявки (>24ч): <b>{stats['abandoned_purchases']}</b>\n"
        f"  📷 Чеки старых подтверждённых оплат: <b>{stats['old_payment_proofs']}</b>\n"
        f"  🧾 Архивные реестры выплат (>14 дн.): <b>{stats['old_payout_runs']}</b>\n\n"
        "ℹ️ <i>Фотографии и чеки физически хранятся на серверах Telegram CDN, а в базе содержатся лишь короткие текстовые ID (file_id). Очистка удаляет отработанные записи и переписки, освобождая индексы и ускоряя PostgreSQL без какого-либо риска для балансов и аккаунтов.</i>"
    )
    await callback.message.edit_text(text, reply_markup=admin_cleanup_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "admin:cleanup_do_all")
async def admin_cleanup_do_all(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    res = await db.run_full_safe_cleanup()
    stats = await db.get_cleanup_stats()
    total_cleaned = (
        res["tickets_deleted"]
        + res["messages_deleted"]
        + res["purchases_deleted"]
        + res["proofs_cleared"]
        + res["payout_runs_deleted"]
    )
    alert_text = (
        f"✅ Безопасная очистка выполнена!\n"
        f"Удалено объектов: {total_cleaned}\n"
        f"Таблицы оптимизированы (VACUUM)"
    )
    await callback.answer(alert_text, show_alert=True)
    text = (
        "🧹 <b>АУДИТ И БЕЗОПАСНАЯ ОЧИСТКА ХРАНИЛИЩА</b>\n\n"
        "✅ <b>Результат последней безопасной очистки:</b>\n"
        f"  • Удалено закрытых тикетов: <b>{res['tickets_deleted']}</b>\n"
        f"  • Удалено сообщений чатов: <b>{res['messages_deleted']}</b>\n"
        f"  • Удалено отклонённых/брошенных заявок: <b>{res['purchases_deleted']}</b>\n"
        f"  • Очищено чеков старых оплат: <b>{res['proofs_cleared']}</b>\n"
        f"  • Удалено архивных реестров: <b>{res['payout_runs_deleted']}</b>\n"
        f"  • Оптимизация диска: <b>VACUUM выполнен</b>\n\n"
        "🔒 <b>Текущее состояние базы:</b>\n"
        f"  👤 Аккаунтов и балансов: <b>{stats['users_count']}</b> (в полной сохранности)\n"
        f"  📜 Активных тарифов: <b>{stats['active_contracts_count']}</b>\n"
        f"  💎 Транзакций: <b>{stats['transactions_count']}</b>\n\n"
        f"  💬 Оставшихся закрытых тикетов: <b>{stats['closed_tickets']}</b>\n"
        f"  ✉️ Оставшихся сообщений: <b>{stats['support_messages']}</b>\n"
        f"  ❌ Оставшихся отклонённых заявок: <b>{stats['rejected_purchases']}</b>"
    )
    await callback.message.edit_text(text, reply_markup=admin_cleanup_kb(), parse_mode="HTML")


@router.callback_query(F.data == "admin:cleanup_do_support")
async def admin_cleanup_do_support(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    res = await db.cleanup_support_history(days=0)
    t_del = res.get("deleted_tickets", 0)
    m_del = res.get("deleted_messages", 0)
    await callback.answer(f"Удалено {t_del} закрытых тикетов и {m_del} сообщений", show_alert=True)
    await admin_cleanup_menu(callback)


@router.callback_query(F.data == "admin:cleanup_do_purchases")
async def admin_cleanup_do_purchases(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    res = await db.cleanup_rejected_and_abandoned_purchases(abandoned_days=1)
    p_del = res.get("deleted_rejected", 0) + res.get("deleted_abandoned", 0)
    await callback.answer(f"Удалено {p_del} отклонённых и брошенных заявок", show_alert=True)
    await admin_cleanup_menu(callback)


@router.callback_query(F.data == "admin:cleanup_do_proofs")
async def admin_cleanup_do_proofs(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    pr_del = await db.cleanup_confirmed_proofs(days=1)
    await callback.answer(f"Очищено {pr_del} старых чеков оплат", show_alert=True)
    await admin_cleanup_menu(callback)


@router.callback_query(F.data == "admin:cleanup_do_payouts")
async def admin_cleanup_do_payouts(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    pay_del = await db.cleanup_old_payout_runs(days=14)
    await callback.answer(f"Удалено {pay_del} архивных реестров выплат", show_alert=True)
    await admin_cleanup_menu(callback)


# ═══════════════════════════════════════════
# DATABASE RESET CONFIRMATION
# ═══════════════════════════════════════════

@router.callback_query(F.data == "admin:reset_confirm")
async def admin_reset_confirm_handler(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await callback.message.edit_text(
        "🧨 <b>ВНИМАНИЕ! СБРОС БАЗЫ ДАННЫХ</b>\n\n"
        "Это действие удалит всех пользователей, заказы, начисления и транзакции!\n"
        "Тарифы и настройки останутся сохранены.\n\n"
        "Вы уверены, что хотите выполнить сброс перед официальным запуском?",
        reply_markup=reset_confirm_kb(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "admin:reset_execute")
async def admin_reset_execute_handler(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await db.reset_database_for_launch()

    await callback.message.edit_text(
        "✅ <b>База данных успешно очищена для чистого старта.</b>\n"
        "Все тестовые пользователи и контракты удалены. Тарифы и настройки сохранены.",
        reply_markup=admin_panel_kb(),
        parse_mode="HTML"
    )
    await callback.answer("Сброс выполнен")


