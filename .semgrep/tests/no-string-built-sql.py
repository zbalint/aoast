import sqlite3


def unsafe_sql(conn: sqlite3.Connection, item_id: str, table: str) -> None:
    # ruleid: no-string-built-sql
    conn.execute(f"SELECT * FROM items WHERE id = {item_id}")
    # ruleid: no-string-built-sql
    conn.execute("SELECT * FROM items WHERE id = %s" % item_id)
    # ruleid: no-string-built-sql
    conn.execute("SELECT * FROM items WHERE id = {}".format(item_id))
    # ruleid: no-string-built-sql
    conn.execute("SELECT * FROM items WHERE id = " + item_id)
    # ruleid: no-string-built-sql
    conn.executemany(f"INSERT INTO {table} VALUES (?)", [(item_id,)])
    # ruleid: no-string-built-sql
    conn.executescript("DELETE FROM " + table)


def safe_sql(conn: sqlite3.Connection, item_id: str, ids: list[str]) -> None:
    # ok: no-string-built-sql
    conn.execute("SELECT * FROM items WHERE id = ?", (item_id,))
    # ok: no-string-built-sql
    conn.executemany("INSERT INTO items VALUES (?)", [(item_id,)])
    # ok: no-string-built-sql
    conn.executescript("DELETE FROM items;")
    # ok: no-string-built-sql
    conn.execute("SELECT * FROM items WHERE id IN (" + ",".join("?" * len(ids)) + ")", ids)
    # ok: no-string-built-sql
    conn.execute("SELECT * FROM items WHERE id IN (" + ",".join("?" for _ in ids) + ")", ids)
