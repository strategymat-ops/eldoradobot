import asyncio
import sys
import os
sys.path.insert(0, os.path.abspath("."))
from bot.database_clean import init_db, seed_packages, pool


async def main():
    print("Connecting to Neon PostgreSQL database...")
    await init_db()
    print("Database schema created and social proof sequences initialized!")
    await seed_packages()
    print("Packages successfully seeded and synced!")
    
    async with pool.acquire() as db:
        packages = await db.fetch("SELECT id, name, price, duration_days FROM packages")
        print(f"Total packages in DB: {len(packages)}")
        for p in packages:
            print(f" - [{p['id']}] {p['name']}: {p['price']} USDT (duration: {p['duration_days']})")
            
        wallets = await db.fetch("SELECT id, network, address, is_active FROM payment_wallets")
        print(f"Total payment wallets in DB: {len(wallets)}")
        for w in wallets:
            print(f" - [{w['id']}] {w['network']}: {w['address']}")

if __name__ == "__main__":
    asyncio.run(main())
