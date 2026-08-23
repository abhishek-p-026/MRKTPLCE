"""One-shot migration: split the single agent_admin.db (in the sqlite_data
docker volume) into two repo-side files:
  - agent_admin.db  : control-plane tables (drop the 2 data-plane tables)
  - agent_client.db : data-plane tables (provider_connections, client_mcp_access)

Preserves schema + indexes + UNIQUE constraints by copying the exact CREATE
statements from sqlite_master (NOT `CREATE TABLE AS SELECT`, which drops them).
"""
import os
import shutil
import sqlite3
import sys

SRC = "/d/agent_admin.db"
OUT_DIR = "/out"
DATA_TABLES = ("provider_connections", "client_mcp_access")


def main():
    src = sqlite3.connect(SRC)
    src.row_factory = sqlite3.Row
    all_tables = [r[0] for r in src.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    print("source tables:", all_tables)
    for t in all_tables:
        try:
            n = src.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            print(f"  {t}: {n} rows")
        except Exception as e:  # noqa: BLE001
            print(f"  {t}: ERR {e}")

    os.makedirs(OUT_DIR, exist_ok=True)
    client_path = os.path.join(OUT_DIR, "agent_client.db")
    admin_path = os.path.join(OUT_DIR, "agent_admin.db")

    # 1. Data-plane file: create the 2 tables from the source's exact CREATE
    #    sql, copy rows, and recreate their indexes.
    if os.path.exists(client_path):
        os.remove(client_path)
    client = sqlite3.connect(client_path)
    client.execute(f"ATTACH '{SRC}' AS src")
    for tbl in DATA_TABLES:
        create_sql = src.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
        ).fetchone()[0]
        client.execute(create_sql)
        n = client.execute(f'INSERT INTO "{tbl}" SELECT * FROM src."{tbl}"').rowcount
        print(f"data-plane {tbl}: copied {n} rows")
        for (idx_sql,) in src.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
            "AND sql IS NOT NULL", (tbl,)
        ):
            client.execute(idx_sql)
    client.commit()
    client.close()

    # 2. Control-plane file: copy the source verbatim, then drop the 2 data tables.
    shutil.copy(SRC, admin_path)
    admin = sqlite3.connect(admin_path)
    admin.execute("DROP TABLE IF EXISTS provider_connections")
    admin.execute("DROP TABLE IF EXISTS client_mcp_access")
    admin.execute("VACUUM")
    admin.commit()
    admin.close()
    src.close()

    # 3. Verify.
    print("\n--- verify agent_admin.db ---")
    a = sqlite3.connect(admin_path)
    print("tables:", [r[0] for r in a.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")])
    for t in ("mcp_servers", "users", "client_credentials"):
        try:
            print(f"  {t}: {a.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]} rows")
        except Exception as e:  # noqa: BLE001
            print(f"  {t}: ERR {e}")
    for r in a.execute("SELECT id,name,provider,status FROM mcp_servers"):
        print("   mcp:", r)
    a.close()

    print("\n--- verify agent_client.db ---")
    c = sqlite3.connect(client_path)
    print("tables:", [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")])
    for t in DATA_TABLES:
        print(f"  {t}: {c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]} rows")
    print("indexes:", [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")])
    c.close()
    print("\nMIGRATION OK")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print(f"MIGRATION FAILED: {e}", file=sys.stderr)
        raise