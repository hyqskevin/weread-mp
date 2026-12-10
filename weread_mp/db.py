"""SQLite 数据层：自建 schema + 读写helper。

与 we-mp-rss 的区别：不再复用其 SQLAlchemy 模型（那套带 cascade/access_keys
等无关表），这里只保留采集必需的 feeds / articles / tags 三张表，
建表语句内置，首次运行自动创建。
"""
import json
import os
import sqlite3
import time

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id          VARCHAR(255) NOT NULL PRIMARY KEY,
    mp_name     VARCHAR(255),
    mp_cover    VARCHAR(255),
    mp_intro    VARCHAR(255),
    status      INTEGER DEFAULT 1,
    sync_time   INTEGER,
    update_time INTEGER,
    created_at  DATETIME,
    updated_at  DATETIME,
    faker_id    VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS articles (
    id            VARCHAR(255) NOT NULL PRIMARY KEY,
    mp_id         VARCHAR(255),
    title         VARCHAR(1000),
    pic_url       VARCHAR(500),
    url           VARCHAR(500),
    description   TEXT,
    status        INTEGER DEFAULT 1,
    publish_time  INTEGER,
    create_time   INTEGER,
    has_content   INTEGER DEFAULT 0,
    content       TEXT,
    review_id     VARCHAR(255),
    created_at    DATETIME,
    updated_at    BIGINT
);

CREATE INDEX IF NOT EXISTS ix_articles_mp_id       ON articles (mp_id);
CREATE INDEX IF NOT EXISTS ix_articles_publish_time ON articles (publish_time);
CREATE INDEX IF NOT EXISTS ix_articles_create_time  ON articles (create_time);

CREATE TABLE IF NOT EXISTS tags (
    id          VARCHAR(255) NOT NULL PRIMARY KEY,
    name        VARCHAR(255),
    cover       VARCHAR(255),
    intro       VARCHAR(255),
    status      INTEGER DEFAULT 1,
    mps_id      TEXT NOT NULL,
    sync_time   INTEGER,
    update_time INTEGER,
    created_at  DATETIME,
    updated_at  DATETIME
);
"""


def init_db():
    """建表（幂等）。"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(SCHEMA)
        _ensure_columns(conn)
        conn.commit()
    finally:
        conn.close()


def _ensure_columns(conn):
    """给老库补齐后加的列（SQLite 不支持 ADD COLUMN IF NOT EXISTS）。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(articles)")}
    if "review_id" not in cols:
        conn.execute("ALTER TABLE articles ADD COLUMN review_id VARCHAR(255)")


def db():
    """打开连接，返回带 Row 工厂的连接。"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def query(sql, params=()):
    with db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def execute(sql, params=()):
    with db() as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.rowcount


def upsert_feed(feed_id, mp_name, cover="", intro="", faker_id=""):
    """写入/更新订阅关系。"""
    now = int(time.time())
    execute(
        "INSERT INTO feeds (id, mp_name, mp_cover, mp_intro, status, "
        " sync_time, update_time, created_at, updated_at, faker_id) "
        "VALUES (?,?,?,?,1,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET mp_name=excluded.mp_name, "
        "mp_cover=COALESCE(NULLIF(excluded.mp_cover,''), feeds.mp_cover), "
        "mp_intro=COALESCE(NULLIF(excluded.mp_intro,''), feeds.mp_intro), "
        "sync_time=excluded.sync_time, update_time=excluded.update_time, "
        "updated_at=excluded.updated_at",
        (feed_id, mp_name, cover, intro, now, now, now, now, faker_id))
    return feed_id


def tag_feed_ids(tag_name):
    """取某个标签下的公众号 id 列表。

    tags.mps_id 存 JSON：[{"id": "MP_WXS_xxx"}, ...]
    """
    rows = query("SELECT mps_id FROM tags WHERE name=?", (tag_name,))
    ids = []
    for r in rows:
        try:
            for m in json.loads(r["mps_id"] or "[]"):
                if m.get("id"):
                    ids.append(m["id"])
        except (ValueError, TypeError, AttributeError):
            continue
    return ids


def tag_names():
    return [r["name"] for r in query("SELECT name FROM tags ORDER BY name")]
