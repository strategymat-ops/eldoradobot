import asyncio
import logging
import time
import asyncpg
from datetime import datetime, date, timedelta
from bot.config import DATABASE_URL, BEP20_USDT_WALLET, ERC20_USDT_WALLET, get_db_ssl_context

logger = logging.getLogger(__name__)

pool = None

# ═══════════════════════════════════════════
# IN-MEMORY TTL CACHE (Render Free Tier 512MB RAM Optimization)
# ═══════════════════════════════════════════
_PACKAGES_CACHE = None
_PACKAGES_CACHE_TIME = 0.0

_WALLETS_CACHE = None
_WALLETS_CACHE_TIME = 0.0

_SETTINGS_CACHE = None
_SETTINGS_CACHE_TIME = 0.0

CACHE_TTL = 60.0  # 60 seconds TTL for static catalog data


def invalidate_cache(cache_type: str | None = None):
    """Invalidate in-memory cache when administrative updates occur."""
    global _PACKAGES_CACHE, _PACKAGES_CACHE_TIME
    global _WALLETS_CACHE, _WALLETS_CACHE_TIME
    global _SETTINGS_CACHE, _SETTINGS_CACHE_TIME
    if cache_type == "packages" or cache_type is None:
        _PACKAGES_CACHE = None
        _PACKAGES_CACHE_TIME = 0.0
    if cache_type == "wallets" or cache_type is None:
        _WALLETS_CACHE = None
        _WALLETS_CACHE_TIME = 0.0
    if cache_type == "settings" or cache_type is None:
        _SETTINGS_CACHE = None
        _SETTINGS_CACHE_TIME = 0.0


async def init_db():
    global pool
    ssl_ctx = get_db_ssl_context()
    logger.info("Initializing database pool (SSL=%s)...", ssl_ctx is not None)
    
    last_err = None
    for attempt in range(1, 6):
        try:
            if ssl_ctx:
                pool = await asyncpg.create_pool(
                    DATABASE_URL,
                    ssl=ssl_ctx,
                    min_size=2,
                    max_size=8,
                    max_inactive_connection_lifetime=300.0,
                    max_queries=50000,
                    timeout=20.0,
                    command_timeout=25.0
                )
            else:
                pool = await asyncpg.create_pool(
                    DATABASE_URL,
                    min_size=2,
                    max_size=8,
                    max_inactive_connection_lifetime=300.0,
                    max_queries=50000,
                    timeout=20.0,
                    command_timeout=25.0
                )
            logger.info("Database pool established successfully on attempt %d (size: 2-8)", attempt)
            break
        except Exception as e:
            last_err = e
            logger.warning("DB connection attempt %d failed: %s. Retrying in 2s...", attempt, e)
            await asyncio.sleep(2)
    else:
        logger.critical("Could not connect to database after 5 attempts: %s", last_err)
        raise last_err

    async with pool.acquire() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                telegram_id BIGINT UNIQUE NOT NULL,
                username TEXT,
                full_name TEXT,
                balance DOUBLE PRECISION DEFAULT 0.0,
                total_earned DOUBLE PRECISION DEFAULT 0.0,
                total_spent DOUBLE PRECISION DEFAULT 0.0,
                referrer_id INTEGER REFERENCES users(id),
                referral_code TEXT UNIQUE,
                referral_count INTEGER DEFAULT 0,
                is_admin INTEGER DEFAULT 0,
                is_blocked INTEGER DEFAULT 0,
                language TEXT DEFAULT 'ru',
                wallet_address TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS packages (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                emoji TEXT DEFAULT '📦',
                description TEXT,
                price DOUBLE PRECISION NOT NULL,
                duration_days INTEGER NOT NULL DEFAULT 0,
                features TEXT,
                is_active INTEGER DEFAULT 1,
                sort_order INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS purchases (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                package_id INTEGER NOT NULL REFERENCES packages(id),
                amount DOUBLE PRECISION NOT NULL,
                status TEXT DEFAULT 'pending',
                payment_proof TEXT,
                admin_note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                confirmed_at TIMESTAMP,
                expires_at TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                amount DOUBLE PRECISION NOT NULL,
                type TEXT NOT NULL,
                description TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        await db.execute("""
            ALTER TABLE users ADD COLUMN IF NOT EXISTS language TEXT DEFAULT 'ru';
        """)
        await db.execute("""
            ALTER TABLE users ADD COLUMN IF NOT EXISTS wallet_address TEXT;
        """)
        await db.execute("""
            ALTER TABLE packages ADD COLUMN IF NOT EXISTS daily_percent DOUBLE PRECISION DEFAULT 0.0;
        """)
        await db.execute("""
            ALTER TABLE packages ADD COLUMN IF NOT EXISTS referral_percent DOUBLE PRECISION DEFAULT 0.0;
        """)
        await db.execute("""
            ALTER TABLE purchases ADD COLUMN IF NOT EXISTS daily_percent DOUBLE PRECISION DEFAULT 0.0;
        """)
        await db.execute("""
            ALTER TABLE purchases ADD COLUMN IF NOT EXISTS accrued_until DATE;
        """)
        await db.execute("""
            ALTER TABLE purchases ADD COLUMN IF NOT EXISTS total_accrued DOUBLE PRECISION DEFAULT 0.0;
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS payout_runs (
                id SERIAL PRIMARY KEY,
                status TEXT DEFAULT 'draft',
                total_amount DOUBLE PRECISION DEFAULT 0.0,
                users_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                paid_at TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS payout_items (
                id SERIAL PRIMARY KEY,
                payout_run_id INTEGER NOT NULL REFERENCES payout_runs(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id),
                telegram_id BIGINT NOT NULL,
                username TEXT,
                full_name TEXT,
                wallet_address TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS payment_wallets (
                id SERIAL PRIMARY KEY,
                network TEXT NOT NULL,
                address TEXT NOT NULL,
                label TEXT,
                is_active INTEGER DEFAULT 1,
                sort_order INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS support_tickets (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                telegram_id BIGINT NOT NULL,
                status TEXT DEFAULT 'open',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS support_messages (
                id SERIAL PRIMARY KEY,
                ticket_id INTEGER NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
                sender_type TEXT NOT NULL,
                sender_id BIGINT NOT NULL,
                message_text TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        await db.execute("""
            INSERT INTO app_settings (key, value)
            VALUES
                ('referral_bonus_multiplier', '1.0'),
                ('referral_join_extension_days', '30'),
                ('referral_headline_ru', '🏰 Имперская партнерская программа')
            ON CONFLICT (key) DO NOTHING;
        """)

        # Ensure unique index on packages.name for upsert to work
        await db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS packages_name_unique ON packages(name);
        """)

        # Infinite tariffs migration: remove expiration dates so contracts run forever
        await db.execute("""
            UPDATE purchases SET expires_at = NULL WHERE status = 'confirmed';
            UPDATE packages SET duration_days = 0;
        """)

        # Seed default payment wallets if none exist
        wallets_count = await db.fetchval("SELECT COUNT(*) FROM payment_wallets")
        if wallets_count == 0:
            if BEP20_USDT_WALLET:
                await db.execute("""
                    INSERT INTO payment_wallets (network, address, label, is_active, sort_order)
                    VALUES ('USDT (BEP-20)', $1, '🟡 USDT (BEP-20 / BNB Chain)', 1, 1)
                """, BEP20_USDT_WALLET)
            if ERC20_USDT_WALLET:
                await db.execute("""
                    INSERT INTO payment_wallets (network, address, label, is_active, sort_order)
                    VALUES ('USDT (ERC-20)', $1, '🔷 USDT (ERC-20 / Ethereum)', 1, 2)
                """, ERC20_USDT_WALLET)

        # Baseline sequence numbers for social proof (multi-thousand IDs)
        baseline_sequences = {
            "users": 14250,
            "purchases": 28430,
            "support_tickets": 19350,
            "transactions": 45200,
            "payout_runs": 1280,
            "payout_items": 5420,
            "support_messages": 38100,
        }
        for table, start_val in baseline_sequences.items():
            has_serial = await db.fetchval(f"SELECT pg_get_serial_sequence('{table}', 'id')")
            if has_serial:
                current_max = await db.fetchval(f"SELECT COALESCE(MAX(id), 0) FROM {table}")
                if current_max < start_val:
                    await db.execute(f"SELECT setval('{has_serial}', {start_val}, false)")

        # High-Performance Indexes for Render Free Tier (512MB RAM & Shared CPU optimization)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_users_referrer_id ON users(referrer_id);
            CREATE INDEX IF NOT EXISTS idx_users_wallet_address ON users(wallet_address) WHERE wallet_address IS NOT NULL AND wallet_address <> '';
            CREATE INDEX IF NOT EXISTS idx_users_balance ON users(balance) WHERE balance > 0;
            CREATE INDEX IF NOT EXISTS idx_purchases_user_id ON purchases(user_id);
            CREATE INDEX IF NOT EXISTS idx_purchases_user_status ON purchases(user_id, status);
            CREATE INDEX IF NOT EXISTS idx_purchases_status ON purchases(status);
            CREATE INDEX IF NOT EXISTS idx_purchases_accrual ON purchases(status, accrued_until) WHERE status = 'confirmed';
            CREATE INDEX IF NOT EXISTS idx_transactions_user_id ON transactions(user_id);
            CREATE INDEX IF NOT EXISTS idx_transactions_created_at ON transactions(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_support_tickets_user_id ON support_tickets(user_id);
            CREATE INDEX IF NOT EXISTS idx_support_tickets_telegram_id ON support_tickets(telegram_id);
            CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status);
            CREATE INDEX IF NOT EXISTS idx_support_messages_ticket_id ON support_messages(ticket_id);
            CREATE INDEX IF NOT EXISTS idx_payout_items_run_id ON payout_items(payout_run_id);
            CREATE INDEX IF NOT EXISTS idx_payout_runs_status ON payout_runs(status);
        """)


async def seed_packages():
    """Upsert luxury Spanish-themed packages: 5–500 USDT, 15% daily, infinite duration, 24h auto-payout."""
    packages = [
        # (name, emoji, description, price, days, features, daily_percent, referral_percent, sort_order)
        (
            "🌹 La Rosa Andaluza",  "🌹",
            "Ла Роса Андалуса. Стартовый пакет облачного фарминга. / La Rosa Andaluza. Entry-level cloud farming contract. / La Rosa Andaluza. Contrato inicial de farming en la nube.",
            5.0, 0,
            "💰 Контракт: 5 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 0.75 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            1
        ),
        (
            "🗡️ El Conquistador",  "🗡️",
            "Эль Конкистадор. Первый уровень инвестора. / El Conquistador. First investor tier. / El Conquistador. Primer nivel de inversor.",
            10.0, 0,
            "💰 Контракт: 10 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 1.50 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            2
        ),
        (
            "💃 La Flamenca",  "💃",
            "Ла Фламенка. Усиленный пакет пассивного дохода. / La Flamenca. Enhanced passive income package. / La Flamenca. Paquete mejorado de ingresos pasivos.",
            25.0, 0,
            "💰 Контракт: 25 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 3.75 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            3
        ),
        (
            "🐂 El Torero",  "🐂",
            "Эль Тореро. Мощный контракт для уверенных инвесторов. / El Torero. Powerful contract for confident investors. / El Torero. Contrato potente para inversores decididos.",
            50.0, 0,
            "💰 Контракт: 50 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 7.50 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            4
        ),
        (
            "🏆 El Dorado",  "🏆",
            "Эль Дорадо. Золотой премиальный контракт империи. / El Dorado. Golden premium empire contract. / El Dorado. Contrato dorado premium del imperio.",
            100.0, 0,
            "💰 Контракт: 100 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 15.00 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            5
        ),
        (
            "👑 La Corona Real",  "👑",
            "Ла Корона Реаль. Королевский VIP-контракт. / La Corona Real. Royal VIP contract. / La Corona Real. Contrato VIP Real.",
            250.0, 0,
            "💰 Контракт: 250 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 37.50 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            6
        ),
        (
            "☀️ Sol Invictus",  "☀️",
            "Соль Инвиктус. Максимальный имперский контракт. / Sol Invictus. Maximum imperial contract. / Sol Invictus. Contrato imperial máximo.",
            500.0, 0,
            "💰 Контракт: 500 USDT\n📈 Доходность: 15% / день\n🏰 Ежедневно: 75.00 USDT\n📥 Выплаты: автоматически каждый день в течение суток\n⏱ Срок: ♾ Бессрочно\n🎁 Реферальный бонус: 10%",
            15.0, 10.0,
            7
        ),
    ]
    async with pool.acquire() as db:
        new_names = [p[0] for p in packages]
        await db.execute("""
            UPDATE packages SET is_active = 0 WHERE name != ALL($1::text[])
        """, new_names)
        for name, emoji, desc, price, days, features, daily_percent, referral_percent, sort_order in packages:
            await db.execute("""
                INSERT INTO packages (name, emoji, description, price, duration_days, features, daily_percent, referral_percent, sort_order, is_active)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 1)
                ON CONFLICT (name) DO UPDATE SET 
                    price = EXCLUDED.price,
                    duration_days = 0,
                    description = EXCLUDED.description,
                    features = EXCLUDED.features,
                    daily_percent = EXCLUDED.daily_percent,
                    referral_percent = EXCLUDED.referral_percent,
                    sort_order = EXCLUDED.sort_order,
                    is_active = 1
            """, name, emoji, desc, price, days, features, daily_percent, referral_percent, sort_order)
    invalidate_cache("packages")


# ═══════════════════════════════════════════
# USER OPERATIONS
# ═══════════════════════════════════════════

async def get_user(telegram_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT * FROM users WHERE telegram_id = $1", telegram_id)
        return dict(row) if row else None

async def get_user_by_id(user_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT * FROM users WHERE id = $1", user_id)
        return dict(row) if row else None

async def create_user(telegram_id: int, username: str, full_name: str, referral_code: str, referrer_id: int = None) -> dict:
    async with pool.acquire() as db:
        async with db.transaction():
            await db.execute(
                "INSERT INTO users (telegram_id, username, full_name, referral_code, referrer_id) VALUES ($1, $2, $3, $4, $5)",
                telegram_id, username, full_name, referral_code, referrer_id
            )
            if referrer_id:
                await db.execute(
                    "UPDATE users SET referral_count = referral_count + 1 WHERE id = $1",
                    referrer_id
                )
        row = await db.fetchrow("SELECT * FROM users WHERE telegram_id = $1", telegram_id)
        return dict(row) if row else None

async def get_user_by_referral_code(code: str) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT * FROM users WHERE referral_code = $1", code)
        return dict(row) if row else None

async def update_user_balance(user_id: int, amount: float):
    async with pool.acquire() as db:
        if amount > 0:
            await db.execute(
                "UPDATE users SET balance = balance + $1, total_earned = total_earned + $2 WHERE id = $3",
                amount, amount, user_id
            )
        else:
            await db.execute(
                "UPDATE users SET balance = balance + $1, total_spent = total_spent + $2 WHERE id = $3",
                amount, abs(amount), user_id
            )

async def record_user_spend(user_id: int, amount: float):
    async with pool.acquire() as db:
        await db.execute(
            "UPDATE users SET total_spent = total_spent + $1 WHERE id = $2",
            amount, user_id
        )

async def get_referrals(user_id: int) -> list[dict]:
    """Return referrals with total purchases and referral bonuses earned from each."""
    async with pool.acquire() as db:
        rows = await db.fetch("""
            SELECT
                u.id,
                u.telegram_id,
                u.username,
                u.full_name,
                u.created_at,
                COALESCE((
                    SELECT SUM(p.amount)
                    FROM purchases p
                    WHERE p.user_id = u.id AND p.status = 'confirmed'
                ), 0.0) AS total_invested,
                COALESCE((
                    SELECT SUM(t.amount)
                    FROM transactions t
                    WHERE t.user_id = $1
                      AND t.type = 'referral_bonus'
                      AND (t.description LIKE '%[ref:' || u.id || ']%' OR t.description LIKE '%' || u.full_name || '%')
                ), 0.0) AS bonus_earned
            FROM users u
            WHERE u.referrer_id = $1
            ORDER BY u.created_at DESC
        """, user_id)
        return [dict(row) for row in rows]


async def get_referral_stats(user_id: int) -> dict:
    """Aggregate referral stats: count, total invested by referrals, total bonus earned."""
    async with pool.acquire() as db:
        row = await db.fetchrow("""
            SELECT
                COUNT(u.id) AS referral_count,
                COALESCE((
                    SELECT SUM(p.amount)
                    FROM purchases p
                    JOIN users ru ON p.user_id = ru.id
                    WHERE ru.referrer_id = $1 AND p.status = 'confirmed'
                ), 0.0) AS total_referral_invested,
                COALESCE((
                    SELECT SUM(t.amount)
                    FROM transactions t
                    WHERE t.user_id = $1 AND t.type = 'referral_bonus'
                ), 0.0) AS total_bonus_earned
            FROM users u
            WHERE u.referrer_id = $1
        """, user_id)
        return dict(row) if row else {"referral_count": 0, "total_referral_invested": 0.0, "total_bonus_earned": 0.0}


async def get_all_users(limit: int = 50, offset: int = 0) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch(
            "SELECT * FROM users ORDER BY created_at DESC LIMIT $1 OFFSET $2",
            limit, offset
        )
        return [dict(row) for row in rows]

async def get_users_count() -> int:
    async with pool.acquire() as db:
        return await db.fetchval("SELECT COUNT(*) FROM users")

async def block_user(telegram_id: int, block: bool = True):
    async with pool.acquire() as db:
        await db.execute("UPDATE users SET is_blocked = $1 WHERE telegram_id = $2", int(block), telegram_id)

async def update_user_language(telegram_id: int, lang: str):
    async with pool.acquire() as db:
        await db.execute("UPDATE users SET language = $1 WHERE telegram_id = $2", lang, telegram_id)

async def update_user_wallet(telegram_id: int, wallet: str):
    async with pool.acquire() as db:
        await db.execute("UPDATE users SET wallet_address = $1 WHERE telegram_id = $2", wallet, telegram_id)

async def get_payout_report() -> list[dict]:
    """Returns users who have a payable balance and a payout wallet."""
    async with pool.acquire() as db:
        rows = await db.fetch("""
            SELECT telegram_id, username, full_name, balance, wallet_address 
            FROM users 
            WHERE balance > 0 AND wallet_address IS NOT NULL AND wallet_address <> ''
            ORDER BY balance DESC
        """)
        return [dict(row) for row in rows]

async def get_missing_wallet_report() -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch("""
            SELECT telegram_id, username, full_name, balance
            FROM users
            WHERE balance > 0 AND (wallet_address IS NULL OR wallet_address = '')
            ORDER BY balance DESC
        """)
        return [dict(row) for row in rows]

async def extend_user_packages(user_id: int, days: int = 30):
    """Legacy helper: contracts are now infinite."""
    async with pool.acquire() as db:
        await db.execute("""
            UPDATE purchases 
            SET expires_at = NULL
            WHERE user_id = $1 AND status = 'confirmed'
        """, user_id)

# ═══════════════════════════════════════════
# PAYMENT WALLET OPERATIONS
# ═══════════════════════════════════════════

async def get_payment_wallets(active_only: bool = True) -> list[dict]:
    global _WALLETS_CACHE, _WALLETS_CACHE_TIME
    now = time.monotonic()
    if _WALLETS_CACHE is not None and (now - _WALLETS_CACHE_TIME) < CACHE_TTL:
        if active_only:
            return [w for w in _WALLETS_CACHE if w.get("is_active") == 1]
        return list(_WALLETS_CACHE)

    async with pool.acquire() as db:
        if active_only:
            rows = await db.fetch(
                "SELECT * FROM payment_wallets WHERE is_active = 1 ORDER BY sort_order ASC, id ASC"
            )
            # Fetch all to refresh cache
            all_rows = await db.fetch("SELECT * FROM payment_wallets ORDER BY sort_order ASC, id ASC")
            _WALLETS_CACHE = [dict(row) for row in all_rows]
            _WALLETS_CACHE_TIME = now
            return [dict(row) for row in rows]
        else:
            rows = await db.fetch(
                "SELECT * FROM payment_wallets ORDER BY sort_order ASC, id ASC"
            )
            _WALLETS_CACHE = [dict(row) for row in rows]
            _WALLETS_CACHE_TIME = now
            return [dict(row) for row in rows]

async def add_payment_wallet(network: str, address: str, label: str = "") -> dict:
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "INSERT INTO payment_wallets (network, address, label) VALUES ($1, $2, $3) RETURNING *",
            network, address, label
        )
        invalidate_cache("wallets")
        return dict(row)

async def toggle_payment_wallet(wallet_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "UPDATE payment_wallets SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = $1 RETURNING *",
            wallet_id
        )
        invalidate_cache("wallets")
        return dict(row) if row else None

async def delete_payment_wallet(wallet_id: int):
    async with pool.acquire() as db:
        await db.execute("DELETE FROM payment_wallets WHERE id = $1", wallet_id)
        invalidate_cache("wallets")

async def get_payment_wallet(wallet_id: int) -> dict | None:
    global _WALLETS_CACHE, _WALLETS_CACHE_TIME
    now = time.monotonic()
    if _WALLETS_CACHE is not None and (now - _WALLETS_CACHE_TIME) < CACHE_TTL:
        for w in _WALLETS_CACHE:
            if w.get("id") == wallet_id:
                return w
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT * FROM payment_wallets WHERE id = $1", wallet_id)
        return dict(row) if row else None

async def update_payment_wallet(
    wallet_id: int,
    network: str | None = None,
    address: str | None = None,
    label: str | None = None
) -> dict | None:
    """Update fields of an existing payment receiving wallet."""
    async with pool.acquire() as db:
        fields = []
        args = []
        idx = 1
        if network is not None:
            fields.append(f"network = ${idx}")
            args.append(network.strip())
            idx += 1
        if address is not None:
            fields.append(f"address = ${idx}")
            args.append(address.strip())
            idx += 1
        if label is not None:
            fields.append(f"label = ${idx}")
            args.append(label.strip())
            idx += 1
        if not fields:
            return await get_payment_wallet(wallet_id)
        args.append(wallet_id)
        query = f"UPDATE payment_wallets SET {', '.join(fields)} WHERE id = ${idx} RETURNING *"
        row = await db.fetchrow(query, *args)
        invalidate_cache("wallets")
        return dict(row) if row else None


async def get_setting(key: str, default: str = "") -> str:
    async with pool.acquire() as db:
        value = await db.fetchval("SELECT value FROM app_settings WHERE key = $1", key)
        return value if value is not None else default


async def set_setting(key: str, value: str):
    async with pool.acquire() as db:
        await db.execute("""
            INSERT INTO app_settings (key, value, updated_at)
            VALUES ($1, $2, CURRENT_TIMESTAMP)
            ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP
        """, key, str(value))
        invalidate_cache("settings")


async def get_referral_settings() -> dict:
    global _SETTINGS_CACHE, _SETTINGS_CACHE_TIME
    now = time.monotonic()
    if _SETTINGS_CACHE is not None and (now - _SETTINGS_CACHE_TIME) < CACHE_TTL:
        return dict(_SETTINGS_CACHE)
    bonus_multiplier_raw = await get_setting("referral_bonus_multiplier", "1.0")
    extension_days_raw = await get_setting("referral_join_extension_days", "30")
    headline = await get_setting("referral_headline_ru", "🏰 Имперская партнерская программа")
    try:
        bonus_multiplier = float(bonus_multiplier_raw)
    except ValueError:
        bonus_multiplier = 1.0
    try:
        join_extension_days = int(extension_days_raw)
    except ValueError:
        join_extension_days = 30
    _SETTINGS_CACHE = {
        "bonus_multiplier": bonus_multiplier,
        "join_extension_days": join_extension_days,
        "headline_ru": headline,
    }
    _SETTINGS_CACHE_TIME = now
    return dict(_SETTINGS_CACHE)


async def update_referral_settings(bonus_multiplier: float | None = None,
                                   join_extension_days: int | None = None,
                                   headline_ru: str | None = None):
    if bonus_multiplier is not None:
        await set_setting("referral_bonus_multiplier", str(bonus_multiplier))
    if join_extension_days is not None:
        await set_setting("referral_join_extension_days", str(join_extension_days))
    if headline_ru is not None:
        await set_setting("referral_headline_ru", headline_ru)
    invalidate_cache("settings")

# ═══════════════════════════════════════════
# PACKAGE OPERATIONS
# ═══════════════════════════════════════════

async def get_packages(active_only: bool = True) -> list[dict]:
    global _PACKAGES_CACHE, _PACKAGES_CACHE_TIME
    now = time.monotonic()
    if _PACKAGES_CACHE is not None and (now - _PACKAGES_CACHE_TIME) < CACHE_TTL:
        if active_only:
            return [p for p in _PACKAGES_CACHE if p.get("is_active") == 1]
        return list(_PACKAGES_CACHE)

    async with pool.acquire() as db:
        rows = await db.fetch("SELECT * FROM packages ORDER BY sort_order ASC, price ASC")
        _PACKAGES_CACHE = [dict(row) for row in rows]
        _PACKAGES_CACHE_TIME = now
        if active_only:
            return [p for p in _PACKAGES_CACHE if p.get("is_active") == 1]
        return list(_PACKAGES_CACHE)

async def get_package(package_id: int) -> dict | None:
    global _PACKAGES_CACHE, _PACKAGES_CACHE_TIME
    now = time.monotonic()
    if _PACKAGES_CACHE is not None and (now - _PACKAGES_CACHE_TIME) < CACHE_TTL:
        for p in _PACKAGES_CACHE:
            if p.get("id") == package_id:
                return p
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT * FROM packages WHERE id = $1", package_id)
        return dict(row) if row else None

async def create_package(
    name: str,
    emoji: str,
    description: str,
    price: float,
    duration_days: int = 0,
    daily_percent: float = 0.0,
    referral_percent: float = 0.0,
    features: str = "",
    sort_order: int = 0
) -> dict:
    async with pool.acquire() as db:
        row = await db.fetchrow("""
            INSERT INTO packages (
                name, emoji, description, price, duration_days,
                daily_percent, referral_percent, features, sort_order, is_active
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 1)
            RETURNING *
        """, name, emoji, description, price, duration_days, daily_percent, referral_percent, features, sort_order)
        invalidate_cache("packages")
        return dict(row)


async def update_package(package_id: int, **fields) -> dict | None:
    allowed = {
        "name", "emoji", "description", "price", "duration_days", "features",
        "daily_percent", "referral_percent", "sort_order", "is_active"
    }
    updates = []
    args = []
    idx = 1
    for key, value in fields.items():
        if key in allowed:
            updates.append(f"{key} = ${idx}")
            args.append(value)
            idx += 1
    if not updates:
        return await get_package(package_id)
    args.append(package_id)
    query = f"UPDATE packages SET {', '.join(updates)} WHERE id = ${idx} RETURNING *"
    async with pool.acquire() as db:
        row = await db.fetchrow(query, *args)
        invalidate_cache("packages")
        return dict(row) if row else None


async def toggle_package(package_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "UPDATE packages SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = $1 RETURNING *",
            package_id
        )
        invalidate_cache("packages")
        return dict(row) if row else None


async def delete_package(package_id: int):
    async with pool.acquire() as db:
        await db.execute("DELETE FROM packages WHERE id = $1", package_id)
        invalidate_cache("packages")


async def get_package_sales_stats(package_id: int) -> dict:
    async with pool.acquire() as db:
        count = await db.fetchval(
            "SELECT COUNT(*) FROM purchases WHERE package_id = $1 AND status = 'confirmed'",
            package_id
        )
        total = await db.fetchval(
            "SELECT COALESCE(SUM(amount), 0.0) FROM purchases WHERE package_id = $1 AND status = 'confirmed'",
            package_id
        )
        return {"count": count or 0, "total": float(total or 0.0)}


async def get_broadcast_target_users() -> list[int]:
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT telegram_id FROM users WHERE is_blocked = 0 ORDER BY id ASC")
        return [r["telegram_id"] for r in rows]

# ═══════════════════════════════════════════
# PURCHASE OPERATIONS
# ═══════════════════════════════════════════

async def create_purchase(user_id: int, package_id: int, amount: float) -> int | None:
    async with pool.acquire() as db:
        user = await db.fetchrow("SELECT wallet_address FROM users WHERE id = $1", user_id)
        if not user or not user["wallet_address"]:
            return None
        purchase_id = await db.fetchval(
            "INSERT INTO purchases (user_id, package_id, amount, status) VALUES ($1, $2, $3, 'pending') RETURNING id",
            user_id, package_id, amount
        )
        return purchase_id

async def get_purchase(purchase_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow(
            """SELECT p.*, pkg.name as package_name, pkg.emoji as package_emoji, 
                      pkg.duration_days, pkg.daily_percent as package_daily_percent,
                      pkg.referral_percent as package_referral_percent,
                      u.telegram_id, u.username, u.full_name as user_name, u.wallet_address
               FROM purchases p 
               JOIN packages pkg ON p.package_id = pkg.id
               JOIN users u ON p.user_id = u.id
               WHERE p.id = $1""",
            purchase_id
        )
        return dict(row) if row else None

async def update_purchase_proof(purchase_id: int, file_id: str):
    async with pool.acquire() as db:
        await db.execute(
            "UPDATE purchases SET payment_proof = $1 WHERE id = $2",
            file_id, purchase_id
        )

async def confirm_purchase(purchase_id: int, duration_days: int = 0, daily_percent: float = 0.0) -> bool:
    """Confirm a purchase and set it to infinite/perpetual status (expires_at = NULL).
    Guarantees user has a linked payout wallet before confirming."""
    async with pool.acquire() as db:
        row = await db.fetchrow(
            """SELECT u.wallet_address FROM purchases p
               JOIN users u ON p.user_id = u.id
               WHERE p.id = $1""",
            purchase_id
        )
        if not row or not row["wallet_address"]:
            return False

        await db.execute(
            """UPDATE purchases 
               SET status = 'confirmed', 
                   confirmed_at = CURRENT_TIMESTAMP,
                   expires_at = NULL,
                   daily_percent = $1,
                   accrued_until = CURRENT_DATE - INTERVAL '1 day'
               WHERE id = $2""",
            daily_percent, purchase_id
        )
        return True

async def reject_purchase(purchase_id: int, note: str = ""):
    async with pool.acquire() as db:
        await db.execute(
            "UPDATE purchases SET status = 'rejected', admin_note = $1 WHERE id = $2 AND status = 'pending'",
            note, purchase_id
        )

async def get_pending_purchases() -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch(
            """SELECT p.*, pkg.name as package_name, pkg.emoji as package_emoji,
                      u.telegram_id, u.username, u.full_name as user_name, u.wallet_address
               FROM purchases p
               JOIN packages pkg ON p.package_id = pkg.id
               JOIN users u ON p.user_id = u.id
               WHERE p.status = 'pending'
               ORDER BY p.created_at ASC"""
        )
        return [dict(row) for row in rows]

async def get_user_purchases(user_id: int) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch(
            """SELECT p.*, pkg.name as package_name, pkg.emoji as package_emoji
               FROM purchases p
               JOIN packages pkg ON p.package_id = pkg.id
               WHERE p.user_id = $1
               ORDER BY p.created_at DESC""",
            user_id
        )
        return [dict(row) for row in rows]

async def get_user_pending_purchases(user_id: int) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch(
            """SELECT p.*, pkg.name as package_name, pkg.emoji as package_emoji
               FROM purchases p
               JOIN packages pkg ON p.package_id = pkg.id
               WHERE p.user_id = $1 AND p.status = 'pending'
               ORDER BY p.created_at DESC""",
            user_id
        )
        return [dict(row) for row in rows]

async def get_user_active_packages(user_id: int) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch(
            """SELECT p.*, pkg.name as package_name, pkg.emoji as package_emoji, pkg.features,
                      pkg.daily_percent AS package_daily_percent
               FROM purchases p
               JOIN packages pkg ON p.package_id = pkg.id
               WHERE p.user_id = $1 AND p.status = 'confirmed' AND (p.expires_at IS NULL OR p.expires_at > CURRENT_TIMESTAMP)
               ORDER BY p.confirmed_at DESC""",
            user_id
        )
        return [dict(row) for row in rows]

async def accrue_daily_rewards() -> dict:
    """Accrue daily reward credits for active confirmed purchases once per day (infinite contracts) in high-speed batches."""
    async with pool.acquire() as db:
        async with db.transaction():
            rows = await db.fetch("""
                SELECT p.id, p.user_id, p.amount,
                       COALESCE(NULLIF(p.daily_percent, 0), pkg.daily_percent, 15.0) AS daily_percent,
                       p.accrued_until,
                       p.confirmed_at,
                       CURRENT_DATE AS accrue_to,
                       pkg.name AS package_name,
                       pkg.emoji AS package_emoji,
                       u.telegram_id, u.full_name, u.language, u.wallet_address
                FROM purchases p
                JOIN packages pkg ON p.package_id = pkg.id
                JOIN users u ON p.user_id = u.id
                WHERE p.status = 'confirmed'
                  AND (p.expires_at IS NULL OR p.expires_at::date >= CURRENT_DATE)
                  AND (p.accrued_until IS NULL OR p.accrued_until < CURRENT_DATE)
                  AND COALESCE(NULLIF(p.daily_percent, 0), pkg.daily_percent, 15.0) > 0
            """)

            if not rows:
                return {"items": 0, "total": 0.0, "user_notifications": []}

            total = 0.0
            count = 0
            purchase_updates = []
            user_accruals = {}
            tx_inserts = []
            notifications_map = {}

            from html import escape as _html_esc

            for row in rows:
                from_date = row["accrued_until"]
                if from_date is None:
                    from_date = row["confirmed_at"].date() if row.get("confirmed_at") else row["accrue_to"]
                days = (row["accrue_to"] - from_date).days
                if days <= 0:
                    days = 1
                amount = round(float(row["amount"]) * float(row["daily_percent"]) / 100 * days, 8)
                if amount <= 0:
                    continue

                purchase_updates.append((row["accrue_to"], amount, row["id"]))
                user_accruals[row["user_id"]] = user_accruals.get(row["user_id"], 0.0) + amount
                tx_inserts.append((
                    row["user_id"],
                    amount,
                    'daily_reward',
                    f"Ежедневное начисление: {row['package_name']} ({days} дн.)"
                ))
                total += amount
                count += 1

                # Group rewards per user for Telegram notifications
                uid = row["user_id"]
                if uid not in notifications_map:
                    notifications_map[uid] = {
                        "telegram_id": row["telegram_id"],
                        "full_name": row["full_name"],
                        "language": row["language"] or "ru",
                        "wallet_address": row["wallet_address"] or "",
                        "amount": 0.0,
                        "packages": []
                    }
                notifications_map[uid]["amount"] += amount
                emoji = row.get("package_emoji") or "📦"
                pkg_name_esc = _html_esc(row.get("package_name") or "Контракт", quote=False)
                notifications_map[uid]["packages"].append(
                    f"• {emoji} <b>{pkg_name_esc}</b> (+{amount:.2f} USDT)"
                )

            if purchase_updates:
                await db.executemany(
                    """UPDATE purchases
                       SET accrued_until = $1, total_accrued = total_accrued + $2
                       WHERE id = $3""",
                    purchase_updates
                )
                user_updates = [(amt, amt, uid) for uid, amt in user_accruals.items()]
                await db.executemany(
                    """UPDATE users
                       SET balance = balance + $1, total_earned = total_earned + $2
                       WHERE id = $3""",
                    user_updates
                )
                await db.executemany(
                    """INSERT INTO transactions (user_id, amount, type, description)
                       VALUES ($1, $2, $3, $4)""",
                    tx_inserts
                )

            return {
                "items": count,
                "total": total,
                "user_notifications": list(notifications_map.values())
            }

# ═══════════════════════════════════════════
# PAYOUT OPERATIONS
# ═══════════════════════════════════════════

async def create_payout_run() -> dict:
    """Create a payout snapshot for users with linked wallets using bulk insertion."""
    async with pool.acquire() as db:
        async with db.transaction():
            await db.execute("DELETE FROM payout_runs WHERE status = 'draft'")
            users = await db.fetch("""
                SELECT id, telegram_id, username, full_name, wallet_address, balance
                FROM users
                WHERE balance > 0 AND wallet_address IS NOT NULL AND wallet_address <> ''
                ORDER BY balance DESC
            """)
            total = sum(float(u["balance"]) for u in users)
            if not users:
                return {"id": None, "users_count": 0, "total_amount": 0.0}
            run_id = await db.fetchval(
                "INSERT INTO payout_runs (total_amount, users_count) VALUES ($1, $2) RETURNING id",
                total, len(users)
            )
            items_data = [
                (run_id, u["id"], u["telegram_id"], u["username"], u["full_name"], u["wallet_address"], u["balance"])
                for u in users
            ]
            await db.executemany("""
                INSERT INTO payout_items (
                    payout_run_id, user_id, telegram_id, username, full_name, wallet_address, amount
                ) VALUES ($1, $2, $3, $4, $5, $6, $7)
            """, items_data)
            return {"id": run_id, "users_count": len(users), "total_amount": total}

async def get_payout_run(run_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT * FROM payout_runs WHERE id = $1", run_id)
        return dict(row) if row else None

async def get_payout_items(run_id: int) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch("""
            SELECT *
            FROM payout_items
            WHERE payout_run_id = $1
            ORDER BY amount DESC
        """, run_id)
        return [dict(row) for row in rows]

async def mark_payout_run_paid(run_id: int):
    """Mark payout run paid and update balances/transactions in bulk."""
    async with pool.acquire() as db:
        async with db.transaction():
            run = await db.fetchrow("SELECT * FROM payout_runs WHERE id = $1 FOR UPDATE", run_id)
            if not run:
                raise ValueError("Payout run not found")
            if run["status"] == "paid":
                return
            items = await db.fetch("SELECT * FROM payout_items WHERE payout_run_id = $1", run_id)
            if items:
                user_updates = [(item["amount"], item["user_id"]) for item in items]
                await db.executemany(
                    """UPDATE users
                       SET balance = GREATEST(balance - $1, 0)
                       WHERE id = $2""",
                    user_updates
                )
                tx_inserts = [(item["user_id"], -float(item["amount"]), f"Выплата #{run_id}") for item in items]
                await db.executemany(
                    """INSERT INTO transactions (user_id, amount, type, description)
                       VALUES ($1, $2, 'payout', $3)""",
                    tx_inserts
                )
                await db.execute("UPDATE payout_items SET status = 'paid' WHERE payout_run_id = $1", run_id)
            await db.execute(
                "UPDATE payout_runs SET status = 'paid', paid_at = CURRENT_TIMESTAMP WHERE id = $1",
                run_id
            )

async def get_today_payout_registry() -> dict:
    """Fetch complete statistics on how much to send today, to which wallets, and in what amounts.
    Includes active contracts, daily accrual, current balance, and wallet status.
    """
    async with pool.acquire() as db:
        users = await db.fetch("""
            SELECT u.id, u.telegram_id, u.username, u.full_name, u.wallet_address,
                   u.balance, u.total_earned, u.total_spent, u.referral_count, u.created_at,
                   COALESCE((
                       SELECT SUM(p.amount * p.daily_percent / 100.0)
                       FROM purchases p
                       WHERE p.user_id = u.id 
                         AND p.status = 'confirmed' 
                         AND (p.expires_at IS NULL OR p.expires_at > CURRENT_TIMESTAMP)
                   ), 0.0) AS daily_yield,
                   COALESCE((
                       SELECT COUNT(p.id)
                       FROM purchases p
                       WHERE p.user_id = u.id 
                         AND p.status = 'confirmed' 
                         AND (p.expires_at IS NULL OR p.expires_at > CURRENT_TIMESTAMP)
                   ), 0) AS active_contracts_count,
                   COALESCE((
                       SELECT SUM(t.amount)
                       FROM transactions t
                       WHERE t.user_id = u.id AND t.type = 'referral_bonus'
                   ), 0.0) AS referral_bonus_earned
            FROM users u
            WHERE u.balance > 0 OR EXISTS (
                SELECT 1 FROM purchases p 
                WHERE p.user_id = u.id 
                  AND p.status = 'confirmed' 
                  AND (p.expires_at IS NULL OR p.expires_at > CURRENT_TIMESTAMP)
            )
            ORDER BY u.balance DESC, daily_yield DESC
        """)

        items = []
        total_payout_amount = 0.0
        payable_amount = 0.0
        missing_wallet_amount = 0.0
        payable_count = 0
        missing_wallet_count = 0

        for u in users:
            bal = round(float(u["balance"] or 0), 2)
            daily = round(float(u["daily_yield"] or 0), 2)
            wallet = (u["wallet_address"] or "").strip()
            has_wallet = bool(wallet and len(wallet) >= 10)
            
            if wallet.startswith("0x") or wallet.startswith("0X"):
                network = "USDT (BEP-20 / BSC)"
            elif wallet.startswith("T") and len(wallet) == 34:
                network = "USDT (TRC-20)"
            elif has_wallet:
                network = "EVM / USDT"
            else:
                network = "Не указан"

            total_payout_amount += bal
            if has_wallet and bal > 0:
                payable_amount += bal
                payable_count += 1
            elif bal > 0:
                missing_wallet_amount += bal
                missing_wallet_count += 1

            items.append({
                "id": u["id"],
                "telegram_id": u["telegram_id"],
                "username": u["username"] or "",
                "full_name": u["full_name"] or "Пользователь",
                "wallet_address": wallet,
                "network": network,
                "balance": bal,
                "daily_yield": daily,
                "has_wallet": has_wallet,
                "active_contracts": u["active_contracts_count"],
                "total_earned": round(float(u["total_earned"] or 0), 2),
                "total_spent": round(float(u["total_spent"] or 0), 2),
                "referral_count": int(u["referral_count"] or 0),
                "referral_bonus_earned": round(float(u["referral_bonus_earned"] or 0), 2),
                "created_at": u["created_at"],
            })

        return {
            "items": items,
            "total_users": len(items),
            "payable_users": payable_count,
            "missing_wallet_users": missing_wallet_count,
            "total_amount": round(total_payout_amount, 2),
            "payable_amount": round(payable_amount, 2),
            "missing_wallet_amount": round(missing_wallet_amount, 2),
        }

async def reset_database_for_launch():
    """Delete old users/orders/transactions/payouts while keeping seeded packages."""
    async with pool.acquire() as db:
        async with db.transaction():
            await db.execute("TRUNCATE payout_items, payout_runs, transactions, purchases, users RESTART IDENTITY CASCADE")

# ═══════════════════════════════════════════
# TRANSACTION OPERATIONS
# ═══════════════════════════════════════════

async def create_transaction(user_id: int, amount: float, tx_type: str, description: str):
    async with pool.acquire() as db:
        await db.execute(
            "INSERT INTO transactions (user_id, amount, type, description) VALUES ($1, $2, $3, $4)",
            user_id, amount, tx_type, description
        )

async def get_user_transactions(user_id: int, limit: int = 20) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch(
            "SELECT * FROM transactions WHERE user_id = $1 ORDER BY created_at DESC LIMIT $2",
            user_id, limit
        )
        return [dict(row) for row in rows]

# ═══════════════════════════════════════════
# STATISTICS
# ═══════════════════════════════════════════

async def get_stats() -> dict:
    async with pool.acquire() as db:
        users_count = await db.fetchval("SELECT COUNT(*) FROM users")
        purchases_total = await db.fetchval("SELECT COALESCE(SUM(amount), 0) FROM purchases WHERE status = 'confirmed'")
        purchases_count = await db.fetchval("SELECT COUNT(*) FROM purchases WHERE status = 'confirmed'")
        pending_count = await db.fetchval("SELECT COUNT(*) FROM purchases WHERE status = 'pending'")
        today_users = await db.fetchval("SELECT COUNT(*) FROM users WHERE DATE(created_at) = CURRENT_DATE")
        payable_total = await db.fetchval("""
            SELECT COALESCE(SUM(balance), 0)
            FROM users
            WHERE balance > 0 AND wallet_address IS NOT NULL AND wallet_address <> ''
        """)
        payable_users = await db.fetchval("""
            SELECT COUNT(*)
            FROM users
            WHERE balance > 0 AND wallet_address IS NOT NULL AND wallet_address <> ''
        """)
        missing_wallet_users = await db.fetchval("""
            SELECT COUNT(*)
            FROM users
            WHERE balance > 0 AND (wallet_address IS NULL OR wallet_address = '')
        """)
        return {
            "users_count": users_count,
            "purchases_total": purchases_total,
            "purchases_count": purchases_count,
            "pending_count": pending_count,
            "today_users": today_users,
            "payable_total": payable_total,
            "payable_users": payable_users,
            "missing_wallet_users": missing_wallet_users,
        }

# ═══════════════════════════════════════════
# SUPPORT TICKET OPERATIONS
# ═══════════════════════════════════════════

async def create_support_ticket(user_id: int, telegram_id: int, message_text: str) -> dict:
    async with pool.acquire() as db:
        async with db.transaction():
            ticket_id = await db.fetchval("""
                INSERT INTO support_tickets (user_id, telegram_id, status)
                VALUES ($1, $2, 'open')
                RETURNING id
            """, user_id, telegram_id)
            
            msg_id = await db.fetchval("""
                INSERT INTO support_messages (ticket_id, sender_type, sender_id, message_text)
                VALUES ($1, 'user', $2, $3)
                RETURNING id
            """, ticket_id, telegram_id, message_text)
            
            row = await db.fetchrow("SELECT * FROM support_tickets WHERE id = $1", ticket_id)
            return dict(row)

async def add_ticket_message(ticket_id: int, sender_type: str, sender_id: int, message_text: str):
    async with pool.acquire() as db:
        async with db.transaction():
            await db.execute("""
                INSERT INTO support_messages (ticket_id, sender_type, sender_id, message_text)
                VALUES ($1, $2, $3, $4)
            """, ticket_id, sender_type, sender_id, message_text)
            
            new_status = 'answered' if sender_type == 'admin' else 'open'
            await db.execute("""
                UPDATE support_tickets
                SET status = $1, updated_at = CURRENT_TIMESTAMP
                WHERE id = $2
            """, new_status, ticket_id)

async def get_support_ticket(ticket_id: int) -> dict | None:
    async with pool.acquire() as db:
        row = await db.fetchrow("""
            SELECT t.*, COALESCE(u.full_name, 'Пользователь') as user_name, u.username
            FROM support_tickets t
            LEFT JOIN users u ON t.user_id = u.id
            WHERE t.id = $1
        """, ticket_id)
        return dict(row) if row else None

async def get_ticket_messages(ticket_id: int) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch("""
            SELECT * FROM support_messages
            WHERE ticket_id = $1
            ORDER BY created_at ASC
        """, ticket_id)
        return [dict(row) for row in rows]

async def get_user_open_tickets(user_id: int) -> list[dict]:
    async with pool.acquire() as db:
        rows = await db.fetch("""
            SELECT * FROM support_tickets
            WHERE user_id = $1 AND status != 'closed'
            ORDER BY updated_at DESC
        """, user_id)
        return [dict(row) for row in rows]

async def close_support_ticket(ticket_id: int):
    async with pool.acquire() as db:
        await db.execute("UPDATE support_tickets SET status = 'closed', updated_at = CURRENT_TIMESTAMP WHERE id = $1", ticket_id)

async def get_open_tickets_count() -> int:
    async with pool.acquire() as db:
        return await db.fetchval("SELECT COUNT(*) FROM support_tickets WHERE status = 'open'")


# ═══════════════════════════════════════════
# DATABASE STORAGE AUDIT & CLEANUP
# ═══════════════════════════════════════════

async def get_cleanup_stats() -> dict:
    """Retrieve statistics about tables that can be cleaned vs critical preserved data."""
    async with pool.acquire() as db:
        users_count = await db.fetchval("SELECT COUNT(*) FROM users")
        confirmed_contracts = await db.fetchval("SELECT COUNT(*) FROM purchases WHERE status = 'confirmed'")
        transactions_count = await db.fetchval("SELECT COUNT(*) FROM transactions")

        # Clutter items:
        closed_tickets = await db.fetchval("SELECT COUNT(*) FROM support_tickets WHERE status = 'closed'")
        support_msgs_count = await db.fetchval("SELECT COUNT(*) FROM support_messages")
        rejected_purchases = await db.fetchval("SELECT COUNT(*) FROM purchases WHERE status = 'rejected'")
        abandoned_purchases = await db.fetchval(
            "SELECT COUNT(*) FROM purchases WHERE status = 'pending' AND created_at < CURRENT_TIMESTAMP - INTERVAL '1 day'"
        )
        old_proofs = await db.fetchval(
            "SELECT COUNT(*) FROM purchases WHERE status = 'confirmed' AND payment_proof IS NOT NULL AND confirmed_at < CURRENT_TIMESTAMP - INTERVAL '1 day'"
        )
        old_paid_payout_runs = await db.fetchval(
            "SELECT COUNT(*) FROM payout_runs WHERE status = 'paid' AND created_at < CURRENT_TIMESTAMP - INTERVAL '14 days'"
        )

        return {
            "users_count": users_count or 0,
            "active_contracts_count": confirmed_contracts or 0,
            "confirmed_contracts": confirmed_contracts or 0,
            "transactions_count": transactions_count or 0,
            "closed_tickets": closed_tickets or 0,
            "support_messages": support_msgs_count or 0,
            "support_msgs_count": support_msgs_count or 0,
            "rejected_purchases": rejected_purchases or 0,
            "abandoned_purchases": abandoned_purchases or 0,
            "old_payment_proofs": old_proofs or 0,
            "old_proofs": old_proofs or 0,
            "old_payout_runs": old_paid_payout_runs or 0,
            "old_paid_payout_runs": old_paid_payout_runs or 0,
        }

async def cleanup_support_history(days: int = 0) -> dict:
    """Clean closed support tickets and their messages older than `days` days."""
    async with pool.acquire() as db:
        deleted_msgs = await db.fetchval("""
            WITH deleted AS (
                DELETE FROM support_messages
                WHERE ticket_id IN (
                    SELECT id FROM support_tickets
                    WHERE status = 'closed' AND ($1 = 0 OR updated_at <= CURRENT_TIMESTAMP - ($1 * INTERVAL '1 day'))
                )
                RETURNING id
            )
            SELECT COUNT(*) FROM deleted
        """, days)

        deleted_tickets = await db.fetchval("""
            WITH deleted AS (
                DELETE FROM support_tickets
                WHERE status = 'closed' AND ($1 = 0 OR updated_at <= CURRENT_TIMESTAMP - ($1 * INTERVAL '1 day'))
                RETURNING id
            )
            SELECT COUNT(*) FROM deleted
        """, days)

        return {
            "deleted_messages": deleted_msgs or 0,
            "deleted_tickets": deleted_tickets or 0
        }

async def cleanup_rejected_and_abandoned_purchases(abandoned_days: int = 1) -> dict:
    """Remove rejected purchases and abandoned pending orders older than `abandoned_days` days.
    Guarantees confirmed contracts are NEVER touched."""
    async with pool.acquire() as db:
        deleted_rejected = await db.fetchval("""
            WITH deleted AS (
                DELETE FROM purchases
                WHERE status = 'rejected'
                RETURNING id
            )
            SELECT COUNT(*) FROM deleted
        """)

        deleted_abandoned = await db.fetchval("""
            WITH deleted AS (
                DELETE FROM purchases
                WHERE status = 'pending' AND ($1 = 0 OR created_at <= CURRENT_TIMESTAMP - ($1 * INTERVAL '1 day'))
                RETURNING id
            )
            SELECT COUNT(*) FROM deleted
        """, abandoned_days)

        return {
            "deleted_rejected": deleted_rejected or 0,
            "deleted_abandoned": deleted_abandoned or 0
        }

async def cleanup_confirmed_proofs(days: int = 1) -> int:
    """Clear payment_proof strings from purchases that have been confirmed for > `days` days.
    Retains the purchase record, date, yield, user, amount, etc. perfectly intact."""
    async with pool.acquire() as db:
        updated = await db.fetchval("""
            WITH updated_rows AS (
                UPDATE purchases
                SET payment_proof = NULL
                WHERE status = 'confirmed' AND payment_proof IS NOT NULL
                  AND ($1 = 0 OR confirmed_at <= CURRENT_TIMESTAMP - ($1 * INTERVAL '1 day'))
                RETURNING id
            )
            SELECT COUNT(*) FROM updated_rows
        """, days)
        return updated or 0

async def cleanup_old_payout_runs(days: int = 14) -> int:
    """Clean old paid payout runs (payout_items are deleted by CASCADE)."""
    async with pool.acquire() as db:
        deleted = await db.fetchval("""
            WITH deleted AS (
                DELETE FROM payout_runs
                WHERE status = 'paid' AND ($1 = 0 OR created_at <= CURRENT_TIMESTAMP - ($1 * INTERVAL '1 day'))
                RETURNING id
            )
            SELECT COUNT(*) FROM deleted
        """, days)
        return deleted or 0

async def run_full_safe_cleanup() -> dict:
    """Run full safe cleanup of all clutter without touching users, balances, transactions, or active contracts."""
    support_res = await cleanup_support_history(days=0)
    purchases_res = await cleanup_rejected_and_abandoned_purchases(abandoned_days=1)
    proofs_cleared = await cleanup_confirmed_proofs(days=1)
    payouts_cleared = await cleanup_old_payout_runs(days=14)

    # Reclaim disk space if permitted
    try:
        async with pool.acquire() as db:
            await db.execute("VACUUM")
    except Exception:
        pass

    tickets_deleted = support_res.get("deleted_tickets", 0)
    messages_deleted = support_res.get("deleted_messages", 0)
    purchases_deleted = purchases_res.get("deleted_rejected", 0) + purchases_res.get("deleted_abandoned", 0)

    return {
        "tickets_deleted": tickets_deleted,
        "deleted_tickets": tickets_deleted,
        "messages_deleted": messages_deleted,
        "deleted_messages": messages_deleted,
        "purchases_deleted": purchases_deleted,
        "deleted_rejected": purchases_res.get("deleted_rejected", 0),
        "deleted_abandoned": purchases_res.get("deleted_abandoned", 0),
        "proofs_cleared": proofs_cleared,
        "cleared_proofs": proofs_cleared,
        "payout_runs_deleted": payouts_cleared,
        "deleted_payout_runs": payouts_cleared,
    }
