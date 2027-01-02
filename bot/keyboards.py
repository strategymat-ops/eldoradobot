import os
from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
)
from bot.config import WALLETCONNECT_PROJECT_ID
from bot.locales import get_text


# ===========================================
# MAIN MENU
# ===========================================

def main_menu_kb(lang: str = "ru") -> ReplyKeyboardMarkup:
    """Sticky reply keyboard for main menu."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=get_text(lang, "btn_miners")),
                KeyboardButton(text=get_text(lang, "btn_wallet")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_referral")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_profile")),
                KeyboardButton(text=get_text(lang, "btn_contracts")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_balance")),
                KeyboardButton(text=get_text(lang, "btn_help")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_support")),
                KeyboardButton(text=get_text(lang, "btn_lang")),
            ],
        ],
        resize_keyboard=True,
        is_persistent=True
    )


def admin_menu_kb(lang: str = "ru") -> ReplyKeyboardMarkup:
    """Sticky reply keyboard for admin menu."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=get_text(lang, "btn_miners")),
                KeyboardButton(text=get_text(lang, "btn_wallet")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_referral")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_profile")),
                KeyboardButton(text=get_text(lang, "btn_contracts")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_balance")),
                KeyboardButton(text=get_text(lang, "btn_help")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_support")),
                KeyboardButton(text=get_text(lang, "btn_lang")),
            ],
            [
                KeyboardButton(text=get_text(lang, "btn_admin")),
            ],
        ],
        resize_keyboard=True,
        is_persistent=True
    )


def lang_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru")],
        [InlineKeyboardButton(text="🇬🇧 English", callback_data="lang:en")],
        [InlineKeyboardButton(text="🇮🇹 Italiano", callback_data="lang:it")],
    ])

def profile_kb(lang: str = "ru") -> InlineKeyboardMarkup:
    """Keyboard for profile to set wallet address and invite partners."""
    set_wallet_btn = {
        "ru": "💳 Указать кошелек для выплат",
        "en": "💳 Set Payout Wallet",
        "it": "💳 Imposta Portafoglio Payout",
    }.get(lang, "💳 Указать кошелек для выплат")
    ref_btn = {
        "ru": "🤝 Пригласить друзей (+10%)",
        "en": "🤝 Invite Friends (+10%)",
        "it": "🤝 Invita Amici (+10%)",
    }.get(lang, "🤝 Пригласить друзей (+10%)")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=set_wallet_btn, callback_data="profile:set_wallet")],
        [InlineKeyboardButton(text=get_text(lang, "btn_miners"), callback_data="packages_list")],
        [InlineKeyboardButton(text=ref_btn, callback_data="menu:referral")],
    ])


def balance_kb(lang: str = "ru") -> InlineKeyboardMarkup:
    """Keyboard for balance overview: invite friends, tariffs, wallet."""
    ref_btn = {
        "ru": "🤝 Пригласить друзей и заработать (+10%)",
        "en": "🤝 Invite Friends & Earn (+10%)",
        "it": "🤝 Invita Amici e Guadagna (+10%)",
    }.get(lang, "🤝 Пригласить друзей (+10%)")
    wallet_btn = {
        "ru": "💳 Изменить кошелек выплат",
        "en": "💳 Change Payout Wallet",
        "it": "💳 Cambia Portafoglio Payout",
    }.get(lang, "💳 Изменить кошелек выплат")
    tariffs_btn = {
        "ru": "🖥 Тарифы (активировать)",
        "en": "🖥 Tariffs (activate)",
        "it": "🖥 Tariffe (attiva)",
    }.get(lang, "🖥 Тарифы")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=ref_btn, callback_data="menu:referral")],
        [InlineKeyboardButton(text=tariffs_btn, callback_data="packages_list")],
        [InlineKeyboardButton(text=wallet_btn, callback_data="profile:set_wallet")],
    ])


def contracts_kb(lang: str = "ru") -> InlineKeyboardMarkup:
    """Keyboard for active contracts overview: invite friends, wallet, tariffs."""
    ref_btn = {
        "ru": "🤝 Пригласить друзей и заработать (+10%)",
        "en": "🤝 Invite Friends & Earn (+10%)",
        "it": "🤝 Invita Amici e Guadagna (+10%)",
    }.get(lang, "🤝 Пригласить друзей (+10%)")
    wallet_btn = {
        "ru": "💳 Указать / изменить кошелек",
        "en": "💳 Set / Change Payout Wallet",
        "it": "💳 Imposta / Cambia Portafoglio",
    }.get(lang, "💳 Кошелек выплат")
    tariffs_btn = {
        "ru": "🖥 Открыть тарифы",
        "en": "🖥 Open Tariffs",
        "it": "🖥 Apri Tariffe",
    }.get(lang, "🖥 Тарифы")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=ref_btn, callback_data="menu:referral")],
        [InlineKeyboardButton(text=wallet_btn, callback_data="profile:set_wallet")],
        [InlineKeyboardButton(text=tariffs_btn, callback_data="packages_list")],
    ])


# ===========================================
# PACKAGES
# ===========================================

def packages_list_kb(packages: list[dict], lang: str = "ru") -> InlineKeyboardMarkup:
    buttons = []
    free_label = {
        "ru": "🎁 БЕСПЛАТНО (0 USDT)",
        "en": "🎁 FREE (0 USDT)",
        "it": "🎁 GRATIS (0 USDT)",
    }.get(lang, "🎁 БЕСПЛАТНО (0 USDT)")
    for pkg in packages:
        price = float(pkg.get("price") or 0)
        price_str = free_label if price <= 0 else f"{price:.0f} USDT"
        buttons.append([
            InlineKeyboardButton(
                text=f"{pkg['emoji']} {pkg['name']} — {price_str}",
                callback_data=f"pkg:{pkg['id']}"
            )
        ])
    ref_btn_text = {
        "ru": "🤝 Пригласить друзей и заработать (+10%)",
        "en": "🤝 Invite Friends & Earn (+10%)",
        "it": "🤝 Invita Amici e Guadagna (+10%)",
    }.get(lang, "🤝 Пригласить друзей и заработать (+10%)")
    buttons.append([InlineKeyboardButton(text=ref_btn_text, callback_data="menu:referral")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def package_detail_kb(package_id: int, lang: str = "ru", has_wallet: bool = True) -> InlineKeyboardMarkup:
    calc_text = {
        "ru": "🧮 Калькулятор прибыли",
        "en": "🧮 Profit Calculator",
        "it": "🧮 Calcolatore di Profitto",
    }.get(lang, "🧮 Калькулятор прибыли")
    if not has_wallet:
        buttons = [
            [InlineKeyboardButton(text=get_text(lang, "btn_bind_wallet_first"), callback_data=f"profile:set_wallet:buy:{package_id}")],
            [InlineKeyboardButton(text=get_text(lang, "btn_buy"), callback_data=f"buy:{package_id}")],
            [InlineKeyboardButton(text=calc_text, callback_data=f"calc:{package_id}")],
            [InlineKeyboardButton(text=get_text(lang, "btn_back_miners"), callback_data="packages_list")],
        ]
    else:
        buttons = [
            [InlineKeyboardButton(text=get_text(lang, "btn_buy"), callback_data=f"buy:{package_id}")],
            [InlineKeyboardButton(text=calc_text, callback_data=f"calc:{package_id}")],
            [InlineKeyboardButton(text=get_text(lang, "btn_wallet"), callback_data=f"profile:set_wallet:buy:{package_id}")],
            [InlineKeyboardButton(text=get_text(lang, "btn_back_miners"), callback_data="packages_list")],
        ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def calculator_back_kb(package_id: int, lang: str = "ru") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=get_text(lang, "btn_buy"), callback_data=f"buy:{package_id}")],
        [InlineKeyboardButton(text="◀️ Назад к описанию", callback_data=f"pkg:{package_id}")],
    ])


def payment_confirm_kb(purchase_id: int, wallets: list[dict] | None = None) -> InlineKeyboardMarkup:
    buttons = []
    # Buttons for active BNB Chain (BEP-20) wallet: copy address and QR code
    for w in (wallets or []):
        buttons.append([
            InlineKeyboardButton(
                text="📋 Скопировать адрес (BEP-20)",
                callback_data=f"copy_wallet:{w['id']}:{purchase_id}"
            ),
            InlineKeyboardButton(
                text="📷 QR-код (BEP-20)",
                callback_data=f"show_qr:{w['id']}:{purchase_id}"
            ),
        ])
    buttons.append([InlineKeyboardButton(text="📸 Отправить подтверждение оплаты", callback_data=f"send_proof:{purchase_id}")])
    buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data=f"cancel_purchase:{purchase_id}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def wallet_required_kb(package_id: int, lang: str = "ru") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=get_text(lang, "btn_bind_wallet_first"), callback_data=f"profile:set_wallet:buy:{package_id}")],
        [InlineKeyboardButton(text=get_text(lang, "btn_back_miners"), callback_data=f"pkg:{package_id}")],
    ])


def wallet_saved_next_kb(package_id: int | None = None, lang: str = "ru") -> InlineKeyboardMarkup:
    buttons = []
    if package_id:
        buttons.append([InlineKeyboardButton(text=get_text(lang, "btn_buy"), callback_data=f"buy:{package_id}")])
    buttons.append([InlineKeyboardButton(text=get_text(lang, "btn_miners"), callback_data="packages_list")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ===========================================
# ADMIN
# ===========================================

def admin_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏳ Ожидающие оплаты", callback_data="admin:pending")],
        [InlineKeyboardButton(text="🏰 Тарифы", callback_data="admin:packages")],
        [InlineKeyboardButton(text="🎁 Реферальная программа", callback_data="admin:referral")],
        [InlineKeyboardButton(text="💳 Кошельки для оплаты", callback_data="admin:wallets")],
        [InlineKeyboardButton(text="🏰 Начислить daily rewards", callback_data="admin:accrue")],
        [InlineKeyboardButton(text="👥 Все пользователи", callback_data="admin:users")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin:stats")],
        [InlineKeyboardButton(text="📢 Рассылка", callback_data="admin:broadcast")],
        [InlineKeyboardButton(text="📊 Реестр выплат на сегодня (CSV)", callback_data="admin:today_payouts_csv")],
        [InlineKeyboardButton(text="💾 Скачать бэкап базы (JSON)", callback_data="admin:export_backup")],
        [InlineKeyboardButton(text="📤 Восстановить базу из файла", callback_data="admin:import_backup")],
        [InlineKeyboardButton(text="🧹 Очистка базы данных", callback_data="admin:cleanup")],
        [InlineKeyboardButton(text="🧨 Сброс базы перед запуском", callback_data="admin:reset_confirm")],
    ])


def admin_cleanup_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧹 Выполнить безопасную очистку ВСЕГО лишнего", callback_data="admin:cleanup_do_all")],
        [
            InlineKeyboardButton(text="💬 Удалить тикеты поддержки", callback_data="admin:cleanup_do_support"),
            InlineKeyboardButton(text="🗑 Удалить брошенные заказы", callback_data="admin:cleanup_do_purchases"),
        ],
        [
            InlineKeyboardButton(text="📷 Очистить старые чеки (proofs)", callback_data="admin:cleanup_do_proofs"),
            InlineKeyboardButton(text="🧾 Очистить старые реестры", callback_data="admin:cleanup_do_payouts"),
        ],
        [InlineKeyboardButton(text="🔄 Обновить статистику", callback_data="admin:cleanup")],
        [InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")],
    ])


def admin_purchase_kb(purchase_id: int, has_wallet: bool = True) -> InlineKeyboardMarkup:
    if has_wallet:
        return InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"admin_confirm:{purchase_id}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"admin_reject:{purchase_id}"),
            ],
        ])
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚠️ Напомнить о кошельке", callback_data=f"admin_remind_wallet:{purchase_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"admin_reject:{purchase_id}"),
        ],
        [
            InlineKeyboardButton(text="🔒 Подтвердить (кошелек не привязан)", callback_data=f"admin_confirm:{purchase_id}"),
        ],
    ])


def admin_packages_kb(packages: list[dict]) -> InlineKeyboardMarkup:
    buttons = []
    for pkg in packages:
        status = "✅" if pkg.get("is_active") else "⛔"
        price = float(pkg.get("price") or 0)
        price_str = "🎁 БЕСПЛАТНО" if price <= 0 else f"{price:.0f} USDT"
        buttons.append([
            InlineKeyboardButton(
                text=f"{status} {pkg['emoji']} {pkg['name']} — {price_str}",
                callback_data=f"admin_pkg:{pkg['id']}"
            )
        ])
    buttons.append([InlineKeyboardButton(text="➕ Создать новый тариф", callback_data="admin_pkg_add")])
    buttons.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def admin_package_edit_kb(package_id: int, is_active: int = 1) -> InlineKeyboardMarkup:
    toggle_text = "⛔ Выключить тариф" if is_active else "✅ Включить тариф"
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💵 Цена", callback_data=f"admin_pkg_edit:{package_id}:price"),
            InlineKeyboardButton(text="📈 %/день", callback_data=f"admin_pkg_edit:{package_id}:daily_percent"),
        ],
        [
            InlineKeyboardButton(text="💰 Выплата (USDT)", callback_data=f"admin_pkg_edit:{package_id}:fixed_daily_amount"),
            InlineKeyboardButton(text="🎁 Реф %", callback_data=f"admin_pkg_edit:{package_id}:referral_percent"),
        ],
        [
            InlineKeyboardButton(text="♾ Срок: Бессрочно", callback_data=f"admin_pkg_edit:{package_id}:infinite_info"),
            InlineKeyboardButton(text="🔢 Позиция (Sort)", callback_data=f"admin_pkg_edit:{package_id}:sort_order"),
        ],
        [
            InlineKeyboardButton(text="✏️ Название", callback_data=f"admin_pkg_edit:{package_id}:name"),
            InlineKeyboardButton(text="👑 Эмодзи", callback_data=f"admin_pkg_edit:{package_id}:emoji"),
        ],
        [InlineKeyboardButton(text="📝 Описание", callback_data=f"admin_pkg_edit:{package_id}:description")],
        [InlineKeyboardButton(text="🏰 Витрина / текст бонусов", callback_data=f"admin_pkg_edit:{package_id}:features")],
        [InlineKeyboardButton(text=toggle_text, callback_data=f"admin_pkg_toggle:{package_id}")],
        [InlineKeyboardButton(text="🗑️ Удалить тариф", callback_data=f"admin_pkg_del:{package_id}")],
        [InlineKeyboardButton(text="🔙 К тарифам", callback_data="admin:packages")],
    ])



def admin_package_delete_confirm_kb(package_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧨 Да, удалить тариф", callback_data=f"admin_pkg_del_confirm:{package_id}")],
        [InlineKeyboardButton(text="🔙 Отмена", callback_data=f"admin_pkg:{package_id}")],
    ])


def admin_broadcast_confirm_kb(total_users: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🚀 Запустить рассылку ({total_users} чел.)", callback_data="admin_broadcast:confirm")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_broadcast:cancel")],
    ])


def admin_wallet_network_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🟡 USDT (BEP-20 / BNB Chain)", callback_data="admin_w_net:USDT (BEP-20)")],
        [InlineKeyboardButton(text="🔙 Отмена", callback_data="admin:wallets")],
    ])



def admin_referral_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Множитель выплат", callback_data="admin_ref_edit:referral_bonus_multiplier")],
        [InlineKeyboardButton(text="🏰 Дни за нового участника", callback_data="admin_ref_edit:referral_join_extension_days")],
        [InlineKeyboardButton(text="🏰 Заголовок витрины", callback_data="admin_ref_edit:referral_headline_ru")],
        [InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")],
    ])


def payout_run_kb(run_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Ежедневная выплата дивидендов отправлена", callback_data=f"admin_payout_paid:{run_id}")],
        [InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")],
    ])


def reset_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🧨 Да, удалить старые данные", callback_data="admin:reset_execute")],
        [InlineKeyboardButton(text="🔙 Отмена", callback_data="admin:panel")],
    ])


def admin_wallets_kb(wallets: list[dict]) -> InlineKeyboardMarkup:
    """List all payment wallets with direct manage/edit options."""
    buttons = []
    for w in wallets:
        status = "🟢" if w.get("is_active") else "⛔"
        net = w.get("network", "")
        addr = w.get("address", "")
        short_addr = addr[:8] + "..." + addr[-6:] if len(addr) > 16 else addr
        label = w.get("label") or net
        buttons.append([
            InlineKeyboardButton(
                text=f"{status} {label} ({net}) — {short_addr}",
                callback_data=f"admin_w_manage:{w['id']}"
            )
        ])
        buttons.append([
            InlineKeyboardButton(text="✏️ Настроить / Изменить", callback_data=f"admin_w_manage:{w['id']}"),
            InlineKeyboardButton(text="🔄 Вкл/Выкл", callback_data=f"admin_wallet_toggle:{w['id']}"),
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"admin_wallet_delete:{w['id']}"),
        ])
    buttons.append([InlineKeyboardButton(text="➕ Добавить кошелёк", callback_data="admin_wallet_add")])
    buttons.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def admin_wallet_manage_kb(wallet: dict) -> InlineKeyboardMarkup:
    """Full settings and editor for a specific payment wallet."""
    status_btn = "⛔ Выключить (скрыть)" if wallet.get("is_active") else "🟢 Включить (показывать)"
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✏️ Изменить адрес", callback_data=f"admin_w_edit:{wallet['id']}:address"),
            InlineKeyboardButton(text="🏷 Изменить подпись", callback_data=f"admin_w_edit:{wallet['id']}:label"),
        ],
        [
            InlineKeyboardButton(text="🌐 Сменить сеть", callback_data=f"admin_w_edit:{wallet['id']}:network"),
            InlineKeyboardButton(text=status_btn, callback_data=f"admin_wallet_toggle:{wallet['id']}"),
        ],
        [
            InlineKeyboardButton(text="📷 Показать QR-код", callback_data=f"admin_w_qr:{wallet['id']}"),
            InlineKeyboardButton(text="🗑 Удалить кошелёк", callback_data=f"admin_wallet_delete:{wallet['id']}"),
        ],
        [InlineKeyboardButton(text="🔙 К списку кошельков", callback_data="admin:wallets")],
    ])


def admin_wallet_edit_network_kb(wallet_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🟡 USDT (BEP-20 / BNB Chain)", callback_data=f"admin_w_setnet:{wallet_id}:USDT (BEP-20)")],
        [InlineKeyboardButton(text="🔙 Отмена", callback_data=f"admin_w_manage:{wallet_id}")],
    ])


def payout_registry_actions_kb(has_missing_wallets: bool = False) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text="📥 Обновить и скачать CSV", callback_data="admin:today_payouts_csv"),
            InlineKeyboardButton(text="⚡️ Сформировать транзакционный рейс", callback_data="admin:create_payout_run"),
        ]
    ]
    if has_missing_wallets:
        buttons.append([
            InlineKeyboardButton(text="📢 Напомнить участникам указать кошелёк", callback_data="admin:remind_missing_wallets")
        ])
    buttons.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)



def admin_users_nav_kb(offset: int, total: int, per_page: int = 10) -> InlineKeyboardMarkup:
    buttons = []
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"admin_users_page:{offset - per_page}"))
    if offset + per_page < total:
        nav.append(InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"admin_users_page:{offset + per_page}"))
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="admin:panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def admin_ticket_kb(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💬 Ответить", callback_data=f"admin_reply_ticket:{ticket_id}"),
            InlineKeyboardButton(text="❌ Закрыть тикет", callback_data=f"admin_close_ticket:{ticket_id}"),
        ],
    ])


def support_cancel_kb(lang: str = "ru") -> InlineKeyboardMarkup:
    cancel_text = {
        "ru": "❌ Отменить обращение",
        "en": "❌ Cancel Inquiry",
        "it": "❌ Annulla Richiesta",
    }.get(lang, "❌ Отменить обращение")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=cancel_text, callback_data="support_cancel")],
    ])


def user_ticket_status_kb(ticket_id: int, lang: str = "ru") -> InlineKeyboardMarkup:
    add_text = {
        "ru": "💬 Дополнить сообщение",
        "en": "💬 Add Details",
        "it": "💬 Aggiungi Dettagli",
    }.get(lang, "💬 Дополнить сообщение")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=add_text, callback_data=f"user_reply_ticket:{ticket_id}")],
    ])


def user_ticket_reply_kb(ticket_id: int, lang: str = "ru") -> InlineKeyboardMarkup:
    reply_text = {
        "ru": "💬 Ответить поддержке",
        "en": "💬 Reply to Support",
        "it": "💬 Rispondi al Supporto",
    }.get(lang, "💬 Ответить поддержке")
    resolved_text = {
        "ru": "✅ Вопрос решён (Закрыть)",
        "en": "✅ Resolved (Close)",
        "it": "✅ Risolto (Chiudi)",
    }.get(lang, "✅ Вопрос решён (Закрыть)")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=reply_text, callback_data=f"user_reply_ticket:{ticket_id}")],
        [InlineKeyboardButton(text=resolved_text, callback_data=f"user_close_ticket:{ticket_id}")],
    ])


# ===========================================
# REFERRAL
# ===========================================

def referral_kb(bot_username: str, referral_code: str, lang: str = "ru") -> InlineKeyboardMarkup:
    import urllib.parse
    ref_link = f"https://t.me/{bot_username}?start=ref_{referral_code}"
    share_texts = {
        "ru": "🏛️ Imperium Romanum — пассивный доход 15% ежедневно с автоматическими выплатами USDT! Присоединяйся по ссылке:",
        "en": "🏛️ Imperium Romanum — 15% daily passive income with automatic USDT payouts! Join via link:",
        "it": "🏛️ Imperium Romanum — 15% di profitto giornaliero con pagamenti automatici USDT! Unisciti tramite il link:",
    }
    share_text = share_texts.get(lang, share_texts["ru"])
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={urllib.parse.quote(share_text)}"

    share_btn = {
        "ru": "🚀 Поделиться с друзьями",
        "en": "🚀 Share with Friends",
        "it": "🚀 Condividi con Amici",
    }.get(lang, "🚀 Поделиться с друзьями")

    calc_btn = {
        "ru": "🧮 Калькулятор дохода (+10%)",
        "en": "🧮 Profit Calculator (+10%)",
        "it": "🧮 Calcolatore di Guadagno (+10%)",
    }.get(lang, "🧮 Калькулятор дохода (+10%)")

    my_refs_btn = {
        "ru": "👥 Мои рефералы",
        "en": "👥 My Referrals",
        "it": "👥 I Miei Referral",
    }.get(lang, "👥 Мои рефералы")

    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=share_btn, url=share_url)],
        [InlineKeyboardButton(text=calc_btn, callback_data="ref_calculator")],
        [InlineKeyboardButton(text=my_refs_btn, callback_data="my_referrals")],
    ])



# ===========================================
# COMMON
# ===========================================

def back_to_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 В главное меню", callback_data="main_menu")],
    ])


def pancakeswap_only_kb(lang: str = "ru") -> InlineKeyboardMarkup:
    """Direct link to official PancakeSwap website."""
    btn_text = {
        "ru": "🥞 Открыть PancakeSwap",
        "en": "🥞 Open PancakeSwap",
        "it": "🥞 Apri PancakeSwap",
    }.get(lang, "🥞 Открыть PancakeSwap")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_text, url="https://pancakeswap.finance")],
    ])


def trustwallet_pancakeswap_kb(
    lang: str = "ru",
    purchase_id: int | None = None,
    contract_folder: str | None = None,
) -> InlineKeyboardMarkup:
    """Mini App 2-step flow (PancakeSwap -> Trust Wallet verification), with direct PancakeSwap fallback."""
    base_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if base_url and WALLETCONNECT_PROJECT_ID:
        connect_text = {
            "ru": "🥞 Подключить PancakeSwap и Trust Wallet",
            "en": "🥞 Connect PancakeSwap & Trust Wallet",
            "it": "🥞 Collega PancakeSwap e Trust Wallet",
        }.get(lang, "🥞 Подключить PancakeSwap и Trust Wallet")
        pid = purchase_id or 0
        url = f"{base_url}/connect?pid={pid}"
        if contract_folder:
            import urllib.parse
            url += f"&folder={urllib.parse.quote(contract_folder.strip(), safe='')}"
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text=connect_text,
                web_app=WebAppInfo(url=url),
            )],
        ])
    return pancakeswap_only_kb(lang)
