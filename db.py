"""MariaDB (ToolsDB) access for xwiki.

Credentials come from the TOOL_TOOLSDB_USER / TOOL_TOOLSDB_PASSWORD variables Toolforge
provides, or from ~/replica.my.cnf. For a local MariaDB, set those two variables and
TOOLSDB_HOST.
"""
import configparser
import os
from contextlib import contextmanager

# PyMySQL reads the OS user at import time; Toolforge containers have none, which
# newer Pythons turn into an OSError. Any value works: credentials are passed explicitly.
os.environ.setdefault("USER", "xwiki")

import pymysql  # noqa: E402

SCHEMA = [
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
    # access: someone without access asks to become a viewer (reviewed by admins)
    # track:  a viewer asks for an account to be tracked (reviewed by admins)
    # admin:  a viewer asks to become an admin (reviewed by super admins)
    """CREATE TABLE IF NOT EXISTS user_requests (
      id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
      kind ENUM('access','track','admin') NOT NULL,
      requester VARCHAR(255) NOT NULL,
      target VARCHAR(255) NOT NULL,
      reason TEXT NOT NULL,
      status ENUM('pending','approved','declined','withdrawn') NOT NULL DEFAULT 'pending',
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      reviewed_by VARCHAR(255) NULL,
      reviewed_at DATETIME NULL,
      KEY idx_status (status, kind, created_at),
      KEY idx_requester (requester, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin""",
]


def _credentials():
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
    return os.getenv("TOOLSDB_DATABASE") or f"{_credentials()[0]}__xwiki"


def connect(with_database=True):
    user, password = _credentials()
    return pymysql.connect(
        host=os.getenv("TOOLSDB_HOST", "tools.db.svc.wikimedia.cloud"),
        port=int(os.getenv("TOOLSDB_PORT", "3306")),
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


def ensure_schema():
    """Create the database and tables if they are missing. Safe to run repeatedly."""
    conn = connect(with_database=False)
    try:
        with conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{database_name()}` CHARACTER SET utf8mb4")
    finally:
        conn.close()
    with connection() as conn, conn.cursor() as cur:
        for stmt in SCHEMA:
            cur.execute(stmt)


def upsert_allowed(cur, username, role, added_by):
    cur.execute("INSERT INTO allowed_users (username, role, added_by) VALUES (%s, %s, %s) "
                "ON DUPLICATE KEY UPDATE role = VALUES(role)", (username, role, added_by))


def upsert_tracked(cur, username, note, added_by):
    cur.execute("INSERT INTO tracked_users (username, note, added_by) VALUES (%s, %s, %s) "
                "ON DUPLICATE KEY UPDATE note = VALUES(note)", (username, note, added_by))


def set_state(cur, name, val):
    cur.execute("INSERT INTO state (name, val) VALUES (%s, %s) ON DUPLICATE KEY UPDATE val = VALUES(val)",
                (name, val))


def get_state(cur, name):
    cur.execute("SELECT val FROM state WHERE name = %s", (name,))
    row = cur.fetchone()
    return row["val"] if row else None


EVENT_COLUMNS = ("meta_id", "wiki", "server_url", "namespace", "title", "user", "type", "log_type",
                 "log_action", "rev_new", "rev_old", "len_old", "len_new", "minor", "bot", "comment", "ts")


def insert_events(cur, rows):
    cols = ", ".join(EVENT_COLUMNS)
    marks = ", ".join(["%s"] * len(EVENT_COLUMNS))
    cur.executemany(f"INSERT IGNORE INTO events ({cols}) VALUES ({marks})",
                    [[r[c] for c in EVENT_COLUMNS] for r in rows])
