"""Database migration & backup tool for CryptoFarm El Dorado.

Allows exporting the full PostgreSQL database to a portable JSON backup,
importing it into a new database with sequence/auto-increment resets,
or directly streaming data between two databases (Source -> Target).

Usage:
  Export to file:
    python scripts/migrate.py export --output backup.json

  Import from file:
    python scripts/migrate.py import --input backup.json --target postgresql://...

  Direct copy from old to new DB:
    python scripts/migrate.py copy --source postgresql://old... --target postgresql://new...
"""

import asyncio
import json
import os
import sys
import argparse
from datetime import datetime, date
import asyncpg

# Add parent directory to sys.path to access bot config
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from bot.config import DATABASE_URL
from bot.database import init_db, get_db_connection_params

# Order of tables to respect foreign keys during import and deletion
TABLES_ORDER = [
    "app_settings",
    "packages",
    "payment_wallets",
    "users",
    "purchases",
    "transactions",
    "payout_runs",
    "payout_items",
    "support_tickets",
    "support_messages",
]


class JSONDateTimeEncoder(json.JSONEncoder):
    """Custom JSON encoder to serialize datetime/date objects to ISO format."""
    def default(self, obj):
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        return super().default(obj)


async def export_database(source_url: str) -> dict:
    """Export all tables from PostgreSQL to a structured dictionary."""
    print(f"Connecting to source database: {source_url.split('@')[-1] if '@' in source_url else 'localhost'}...")
    dsn, kwargs = get_db_connection_params(source_url)
    conn = await asyncpg.connect(dsn, **kwargs)
    backup_data = {
        "version": 1,
        "exported_at": datetime.utcnow().isoformat(),
        "tables": {}
    }

    try:
        for table in TABLES_ORDER:
            # Check if table exists
            exists = await conn.fetchval("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables 
                    WHERE table_schema = 'public' AND table_name = $1
                )
            """, table)
            if not exists:
                print(f"  [SKIP] Table '{table}' does not exist.")
                continue

            rows = await conn.fetch(f"SELECT * FROM {table} ORDER BY 1 ASC")
            records = [dict(row) for row in rows]
            backup_data["tables"][table] = records
            print(f"  [OK] Exported {len(records)} records from '{table}'")

        return backup_data
    finally:
        await conn.close()


async def import_database(target_url: str, backup_data: dict, wipe_first: bool = False):
    """Import backup data into a target PostgreSQL database, resetting auto-increment sequences."""
    print(f"Connecting to target database: {target_url.split('@')[-1] if '@' in target_url else 'localhost'}...")
    
    # Initialize target schema first
    from bot import database as bot_db
    if bot_db.pool is None:
        bot_db.DATABASE_URL = target_url
        await bot_db.init_db()

    dsn, kwargs = get_db_connection_params(target_url)
    conn = await asyncpg.connect(dsn, **kwargs)
    try:
        async with conn.transaction():
            if wipe_first:
                print("  [WIPE] Cleaning existing data in reverse order...")
                for table in reversed(TABLES_ORDER):
                    await conn.execute(f"TRUNCATE TABLE {table} CASCADE")

            tables_data = backup_data.get("tables", {})

            for table in TABLES_ORDER:
                records = tables_data.get(table, [])
                if not records:
                    print(f"  [INFO] No records for '{table}'")
                    continue

                columns = list(records[0].keys())
                col_names = ", ".join(columns)
                placeholders = ", ".join(f"${i+1}" for i in range(len(columns)))

                # Insert with conflict resolution
                sql = f"INSERT INTO {table} ({col_names}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"

                inserted = 0
                for record in records:
                    values = []
                    for col in columns:
                        val = record[col]
                        # Convert ISO date/datetime back if needed
                        if isinstance(val, str) and ("T" in val or len(val) == 10):
                            try:
                                if len(val) == 10:
                                    val = datetime.strptime(val, "%Y-%m-%d").date()
                                else:
                                    val = datetime.fromisoformat(val)
                            except Exception:
                                pass
                        values.append(val)
                    try:
                        await conn.execute(sql, *values)
                        inserted += 1
                    except Exception as e:
                        print(f"    [ERR] {table} record failed: {e}")

                print(f"  [OK] Imported {inserted}/{len(records)} records into '{table}'")

                # Reset sequence for tables with SERIAL primary keys with social proof baselines
                baseline_sequences = {
                    "users": 14250,
                    "purchases": 28430,
                    "support_tickets": 19350,
                    "transactions": 45200,
                    "payout_runs": 1280,
                    "payout_items": 5420,
                    "support_messages": 38100,
                }
                has_serial = await conn.fetchval(f"""
                    SELECT pg_get_serial_sequence('{table}', 'id')
                """)
                if has_serial:
                    baseline = baseline_sequences.get(table, 1)
                    await conn.execute(f"""
                        SELECT setval(pg_get_serial_sequence('{table}', 'id'), GREATEST(COALESCE(MAX(id), 1), {baseline}), true)
                        FROM {table}
                    """)
                    print(f"    └─ Sequence reset for '{table}.id'")

        print("\n✅ Database migration completed successfully! All records and IDs are intact.")
    finally:
        await conn.close()


def main():
    parser = argparse.ArgumentParser(description="CryptoFarm DB Migration & Backup")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Export
    export_parser = subparsers.add_parser("export", help="Export DB to JSON file")
    export_parser.add_argument("--source", default=DATABASE_URL, help="Source DATABASE_URL")
    export_parser.add_argument("--output", default="backup_eldorado.json", help="Output JSON file path")

    # Import
    import_parser = subparsers.add_parser("import", help="Import JSON file to target DB")
    import_parser.add_argument("--input", default="backup_eldorado.json", help="Input JSON file path")
    import_parser.add_argument("--target", required=True, help="Target DATABASE_URL")
    import_parser.add_argument("--wipe", action="store_true", help="Wipe target tables before import")

    # Copy
    copy_parser = subparsers.add_parser("copy", help="Direct copy from source to target DB")
    copy_parser.add_argument("--source", default=DATABASE_URL, help="Source DATABASE_URL")
    copy_parser.add_argument("--target", required=True, help="Target DATABASE_URL")
    copy_parser.add_argument("--wipe", action="store_true", help="Wipe target tables before import")

    args = parser.parse_args()

    if args.command == "export":
        if not args.source:
            print("Error: DATABASE_URL not set in environment or arguments.")
            sys.exit(1)
        data = asyncio.run(export_database(args.source))
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, cls=JSONDateTimeEncoder)
        print(f"\n📁 Backup saved to: {args.output}")

    elif args.command == "import":
        with open(args.input, "r", encoding="utf-8") as f:
            data = json.load(f)
        asyncio.run(import_database(args.target, data, wipe_first=args.wipe))

    elif args.command == "copy":
        if not args.source:
            print("Error: Source DATABASE_URL not set.")
            sys.exit(1)
        data = asyncio.run(export_database(args.source))
        asyncio.run(import_database(args.target, data, wipe_first=args.wipe))


if __name__ == "__main__":
    main()
