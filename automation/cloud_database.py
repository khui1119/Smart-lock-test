"""Small sqlite/MySQL DB-API adapter used by the cloud hub."""
from __future__ import annotations
import sqlite3
from pathlib import Path

SCHEMA = ("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name VARCHAR(40) UNIQUE NOT NULL, salt VARCHAR(64) NOT NULL, password VARCHAR(128) NOT NULL, role VARCHAR(16) NOT NULL DEFAULT 'user')",
"CREATE TABLE IF NOT EXISTS agents(id VARCHAR(64) PRIMARY KEY, user INTEGER UNIQUE NOT NULL, token VARCHAR(128) UNIQUE NOT NULL, name VARCHAR(80) NOT NULL)",
"CREATE TABLE IF NOT EXISTS history(id VARCHAR(64) PRIMARY KEY, user INTEGER NOT NULL, path VARCHAR(255) NOT NULL, created DOUBLE NOT NULL, state VARCHAR(32) NOT NULL)",
"CREATE TABLE IF NOT EXISTS cloud_documents(owner INTEGER NOT NULL, name VARCHAR(100) NOT NULL, payload LONGTEXT NOT NULL, PRIMARY KEY(owner,name))")

class Result:
    def __init__(self, rows=()): self._rows = list(rows)
    def fetchone(self): return self._rows.pop(0) if self._rows else None
    def fetchall(self): rows, self._rows = self._rows, []; return rows
    def __iter__(self): return iter(self._rows)

class Database:
    def __init__(self, conn, dialect):
        self._conn, self.dialect = conn, dialect
        self.in_transaction = False
    def execute(self, sql, params=()):
        if self.dialect == "mysql": sql = sql.replace("?", "%s").replace("INSERT OR REPLACE", "REPLACE")
        if self.dialect == "sqlite": return Result(self._conn.execute(sql, params).fetchall())
        self._conn.ping(reconnect=not self.in_transaction)
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params)
            return Result(cur.fetchall() if cur.description else ())
        finally: cur.close()
    def begin(self):
        if self.dialect == "mysql": self._conn.begin()
        else: self._conn.execute("BEGIN")
        self.in_transaction = True
    def commit(self):
        self._conn.commit()
        self.in_transaction = False
    def rollback(self):
        self._conn.rollback()
        self.in_transaction = False
    def close(self): return self._conn.close()
    @property
    def integrity_errors(self):
        if self.dialect == "sqlite": return (sqlite3.IntegrityError,)
        import pymysql
        return (pymysql.IntegrityError,)
    def initialize(self, recover=False):
        statements = SCHEMA
        if self.dialect == "mysql":
            statements = ("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTO_INCREMENT, name VARCHAR(40) UNIQUE NOT NULL, salt VARCHAR(64) NOT NULL, password VARCHAR(128) NOT NULL, role VARCHAR(16) NOT NULL DEFAULT 'user')",) + SCHEMA[1:]
        for statement in statements:
            if self.dialect == "mysql":
                statement += " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
            self.execute(statement)
        if self.dialect == "sqlite":
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(users)").fetchall()}
            if "role" not in cols: self._conn.execute("ALTER TABLE users ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'user'")
        if recover:
            self.execute("UPDATE history SET state=? WHERE state=?", ("unknown", "delivered"))
            self.execute("UPDATE history SET state=? WHERE state=?", ("not-sent", "queued"))
        self.commit()
    def record_history(self, job):
        if self.dialect == "mysql":
            self.execute("REPLACE INTO history VALUES(?,?,?,?,?)", (job.id, job.user, job.path, job.created, job.state))
        else: self.execute("INSERT OR REPLACE INTO history VALUES(?,?,?,?,?)", (job.id, job.user, job.path, job.created, job.state))
        ids = [r[0] if not isinstance(r, dict) else r["id"] for r in self.execute("SELECT id FROM history WHERE user=? ORDER BY created DESC", (job.user,))]
        if len(ids) > 500: self.execute("DELETE FROM history WHERE user=? AND id IN (%s)" % ",".join("?" * (len(ids)-500)), (job.user, *ids[500:]))
        self.commit()

def connect_database(root: Path, config: dict | None = None) -> Database:
    config = config or {"engine": "sqlite"}
    dialect = str(config.get("engine", "sqlite")).lower()
    if dialect == "sqlite":
        Path(root).mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(Path(root) / "hub.sqlite3", check_same_thread=False)
        conn.row_factory = sqlite3.Row
    elif dialect == "mysql":
        try: import pymysql
        except ImportError as exc: raise RuntimeError("MySQL 后端需要安装 PyMySQL") from exc
        opts = dict(config.get("mysql", config)); password = opts.get("password")
        if not password: raise ValueError("MySQL password must be nonempty")
        conn = pymysql.connect(host=opts["host"], port=int(opts.get("port", 3306)), user=opts["user"], password=password, database=opts.get("database", opts.get("name")), charset="utf8mb4", autocommit=True, connect_timeout=10, read_timeout=30, write_timeout=30, cursorclass=pymysql.cursors.DictCursor)
    else: raise ValueError("不支持的数据库引擎")
    db = Database(conn, dialect)
    db.initialize()
    return db

def migrate_sqlite(source: Path, target: Database) -> int:
    """Offline migration only. The original SQLite database is never modified."""
    source = Path(source).resolve()
    src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    try:
        for table in ("users", "agents", "history", "cloud_documents"):
            if target.execute(f"SELECT * FROM {table} LIMIT 1").fetchone():
                raise ValueError("目标数据库必须为空；请使用新建的专用数据库")
        source_tables = {row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "cloud_documents" in source_tables and src.execute("SELECT owner FROM cloud_documents LIMIT 1").fetchone():
            raise ValueError("此迁移仅适用于旧版账号库；含加密业务数据的数据库需连同原密钥专门迁移")
        columns = {row[1] for row in src.execute("PRAGMA table_info(users)")}
        rows = src.execute("SELECT id,name,salt,password," + ("role" if "role" in columns else "'user'") + " FROM users").fetchall()
        target.begin()
        for row in rows:
            target.execute("INSERT INTO users(id,name,salt,password,role) VALUES(?,?,?,?,?)", tuple(row))
        for table, cols in (("agents", "id,user,token,name"), ("history", "id,user,path,created,state")):
            for row in src.execute(f"SELECT {cols} FROM {table}").fetchall():
                target.execute(f"INSERT INTO {table}({cols}) VALUES({','.join('?' for _ in row)})", tuple(row))
        target.commit()
        return len(rows)
    except Exception:
        target.rollback()
        raise
    finally:
        src.close()
