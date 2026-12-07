"""Database access for xwiki.

Production uses ToolsDB (MariaDB). Credentials come from the TOOL_TOOLSDB_USER /
TOOL_TOOLSDB_PASSWORD variables Toolforge provides, or from ~/replica.my.cnf.
For local development set XWIKI_SQLITE=path/to/file.db to use SQLite instead.

Queries are written with %s placeholders; the SQLite path converts them.
"""
import configparser
import os
import sqlite3
from datetime import datetime
from contextlib import contextmanager

SQLITE_PATH = os.getenv("XWIKI_SQLITE")
sqlite3.register_adapter(datetime, lambda d: d.isoformat(" "))
sqlite3.register_converter("TIMESTAMP", lambda b: datetime.fromisoformat(b.decode()))
IS_SQLITE = bool(SQLITE_PATH)

MYSQL_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS events (
      id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
      meta_id CHAR(36) NOT NULL,
      wiki VARCHAR(64) NOT NULL,
      server_url VARCHAR(255) NOT NULL,
      namespace INT NULL,
      title VARCHAR(512) NOT NULL DEFAULT '',
      user VARCHAR(255) NOT NULL,
      type VARCHAR(16) NOT NULL,
      log_type VARCHAR(64) NULL,
      log_action VARCHAR(64) NULL,
      rev_new BIGINT UNSIGNED NULL,
      rev_old BIGINT UNSIGNED NULL,
      len_old INT NULL,
      len_new INT NULL,
      minor TINYINT(1) NOT NULL DEFAULT 0,
      bot TINYINT(1) NOT NULL DEFAULT 0,
      comment TEXT NULL,
      ts DATETIME NOT NULL,
      UNIQUE KEY uq_meta (meta_id),
      KEY idx_ts (ts),
      KEY idx_user_ts (user, ts),
      KEY idx_wiki_ts (wiki, ts)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin""",
    """CREATE TABLE IF NOT EXISTS state (
      name VARCHAR(64) PRIMARY KEY,
      val TEXT NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS allowed_users (
      username VARCHAR(255) PRIMARY KEY,
      role ENUM('viewer','admin') NOT NULL DEFAULT 'viewer',
      added_by VARCHAR(255) NULL,
      added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin""",
    """CREATE TABLE IF NOT EXISTS tracked_users (
      username VARCHAR(255) PRIMARY KEY,
      note VARCHAR(255) NULL,
      added_by VARCHAR(255) NULL,
      added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin""",
]

SQLITE_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT, meta_id TEXT NOT NULL UNIQUE, wiki TEXT NOT NULL,
      server_url TEXT NOT NULL, namespace INTEGER, title TEXT NOT NULL DEFAULT '', user TEXT NOT NULL,
      type TEXT NOT NULL, log_type TEXT, log_action TEXT, rev_new INTEGER, rev_old INTEGER,
      len_old INTEGER, len_new INTEGER, minor INTEGER NOT NULL DEFAULT 0, bot INTEGER NOT NULL DEFAULT 0,
      comment TEXT, ts TIMESTAMP NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS idx_ts ON events (ts)",
    "CREATE INDEX IF NOT EXISTS idx_user_ts ON events (user, ts)",
    "CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, val TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS allowed_users (username TEXT PRIMARY KEY,
      role TEXT NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer','admin')), added_by TEXT,
      added_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS tracked_users (username TEXT PRIMARY KEY, note TEXT, added_by TEXT,
      added_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
]


def _mysql_credentials():
    user = os.getenv("TOOL_TOOLSDB_USER")
    password = os.getenv("TOOL_TOOLSDB_PASSWORD")
    if user and password:
        return user, password
    paths = [os.getenv("MYSQL_CNF_PATH"), os.path.expanduser("~/replica.my.cnf"), os.path.expanduser("~/.my.cnf")]
    for path in filter(None, paths):
        if os.path.exists(path):
            cp = configparser.ConfigParser()
            cp.read(path)
            return cp["client"]["user"].strip("'\""), cp["client"]["password"].strip("'\"")
    raise RuntimeError("No ToolsDB credentials: set TOOL_TOOLSDB_USER/PASSWORD or provide ~/replica.my.cnf")


def database_name():
    # ToolsDB only allows databases named <credential user>__<anything>
    return os.getenv("TOOLSDB_DATABASE") or f"{_mysql_credentials()[0]}__xwiki"


class _SqliteCursor:
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=()):
        self._cur.execute(sql.replace("%s", "?"), tuple(params))
        return self

    def executemany(self, sql, seq):
        self._cur.executemany(sql.replace("%s", "?"), [tuple(p) for p in seq])

    def fetchone(self):
        r = self._cur.fetchone()
        return dict(r) if r is not None else None

    def fetchall(self):
        return [dict(r) for r in self._cur.fetchall()]

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        self._cur.close()


class _SqliteConn:
    def __init__(self):
        self._conn = sqlite3.connect(SQLITE_PATH, detect_types=sqlite3.PARSE_DECLTYPES, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._conn.isolation_level = None  # autocommit, like the MariaDB connection
        self._conn.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def cursor(self):
        cur = _SqliteCursor(self._conn.cursor())
        try:
            yield cur
        finally:
            cur.close()

    def ping(self, reconnect=True):
        pass

    def close(self):
        self._conn.close()


def connect(with_database=True):
    if IS_SQLITE:
        return _SqliteConn()
    import pymysql

    user, password = _mysql_credentials()
    return pymysql.connect(
        host=os.getenv("TOOLSDB_HOST", "tools.db.svc.wikimedia.cloud"),
        user=user,
        password=password,
        database=database_name() if with_database else None,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
        init_command="SET time_zone = '+00:00'",
        connect_timeout=10,
    )


@contextmanager
def connection():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def ensure_schema(admins=()):
    """Create the database, tables and bootstrap admins if they are missing. Safe to run repeatedly."""
    if not IS_SQLITE:
        conn = connect(with_database=False)
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{database_name()}` CHARACTER SET utf8mb4")
        finally:
            conn.close()
    with connection() as conn, conn.cursor() as cur:
        for stmt in SQLITE_SCHEMA if IS_SQLITE else MYSQL_SCHEMA:
            cur.execute(stmt)
        for name in admins:
            upsert_allowed(cur, name, "admin", "bootstrap")


# --- small dialect-specific helpers -----------------------------------------------------

def _upsert(table, key, cols):
    names = ", ".join((key,) + cols)
    marks = ", ".join(["%s"] * (len(cols) + 1))
    if IS_SQLITE:
        upd = ", ".join(f"{c}=excluded.{c}" for c in cols[:1])
        return f"INSERT INTO {table} ({names}) VALUES ({marks}) ON CONFLICT({key}) DO UPDATE SET {upd}"
    upd = ", ".join(f"{c}=VALUES({c})" for c in cols[:1])
    return f"INSERT INTO {table} ({names}) VALUES ({marks}) ON DUPLICATE KEY UPDATE {upd}"


def upsert_allowed(cur, username, role, added_by):
    cur.execute(_upsert("allowed_users", "username", ("role", "added_by")), (username, role, added_by))


def upsert_tracked(cur, username, note, added_by):
    cur.execute(_upsert("tracked_users", "username", ("note", "added_by")), (username, note, added_by))


def set_state(cur, name, val):
    cur.execute(_upsert("state", "name", ("val",)), (name, val))


def get_state(cur, name):
    cur.execute("SELECT val FROM state WHERE name=%s", (name,))
    row = cur.fetchone()
    return row["val"] if row else None


EVENT_COLUMNS = ("meta_id", "wiki", "server_url", "namespace", "title", "user", "type", "log_type",
                 "log_action", "rev_new", "rev_old", "len_old", "len_new", "minor", "bot", "comment", "ts")


def insert_events(cur, rows):
    cols = ", ".join(EVENT_COLUMNS)
    marks = ", ".join(["%s"] * len(EVENT_COLUMNS))
    verb = "INSERT OR IGNORE" if IS_SQLITE else "INSERT IGNORE"
    cur.executemany(f"{verb} INTO events ({cols}) VALUES ({marks})",
                    [[r[c] for c in EVENT_COLUMNS] for r in rows])
