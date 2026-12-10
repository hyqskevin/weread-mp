#!/usr/bin/env python3
"""公众号增量采集：拉取微信读书最新文章，写入本地 SQLite。

模式：
  默认              只采集标题+链接（快、低风控）
  --fetch-content  同时抓正文（慢，易触发风控，建议低频）

用法：
    ./scripts/run.sh collect.py                    # 全部号
    ./scripts/run.sh collect.py MP_WXS_xxx         # 指定号
    ./scripts/run.sh collect.py --fetch-content    # 带正文
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.client import Weread  # noqa: E402
from weread_mp.config import DB_PATH, INTERVAL_COLLECT  # noqa: E402
from weread_mp.db import execute, init_db, query  # noqa: E402
from weread_mp.extract import extract_content, extract_link  # noqa: E402
from weread_mp.review import short_url_from_review_id  # noqa: E402


def all_feeds():
    return query("SELECT id, mp_name FROM feeds ORDER BY created_at")


def url_key(url):
    """从原文链接提取稳定的文章唯一键。

    历史 bug：url.rsplit('/',1)[-1].split('?')[0] 对长链
    https://mp.weixin.qq.com/s?__biz=..&mid=..&sn=.. 取到的是 's'，
    导致同一公众号下所有长链文章 id 相同、互相覆盖。
    现在统一用 sn（文章摘要哈希）做键；短链用末段 token。
    """
    if not url:
        return ""
    if "sn=" in url:
        m = re.search(r"[?&]sn=([0-9a-fA-F]+)", url)
        if m:
            return m.group(1)[:24]
    tail = url.rsplit("/", 1)[-1].split("?")[0].split("#")[0]
    return tail or url[:32]


def upsert_article(book_id, title, url, content="", publish_ts=0, cover="",
                   review_id=""):
    fake = book_id.replace("MP_WXS_", "")
    key = url_key(url) or (review_id.split("_", 2)[-1] if review_id else "")
    if key:
        aid = f"{fake}-{book_id}_{key}"
    else:
        aid = f"{fake}-{book_id}_{int(time.time())}"
    now = int(time.time())
    has_content = 1 if len(content) > 500 else 0
    execute(
        "INSERT OR REPLACE INTO articles "
        "(id, mp_id, title, url, pic_url, content, has_content, publish_time, "
        " create_time, created_at, updated_at, status, review_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)",
        (aid, book_id, title, url, cover, content, has_content,
         publish_ts or now, publish_ts or now, now, now, review_id or ""))
    execute("UPDATE feeds SET sync_time=?, update_time=?, updated_at=? WHERE id=?",
            (now, now, now, book_id))
    return aid


def main():
    args = [a for a in sys.argv[1:] if a.startswith("MP_WXS_")]
    fetch_content = "--fetch-content" in sys.argv

    print(f"[collect] 数据库: {DB_PATH}")
    init_db()
    wr = Weread()
    print("[collect] ✅ 登录态有效")

    feeds = all_feeds()
    if args:
        feeds = [f for f in feeds if f["id"] in args]
    print(f"[collect] 目标 {len(feeds)} 个号 | 模式: "
          f"{'标题+正文' if fetch_content else '仅标题链接'}\n")

    ok = skip = fail = 0
    for f in feeds:
        book_id, name = f["id"], f["mp_name"]
        try:
            cov = wr.cover(book_id)
            if not cov:
                print(f"  ⚠️  {name:16s} 无最新文章")
                fail += 1
                continue
            rid = cov["reviewId"]
            title = cov.get("title", "")
            cover = cov.get("pic", "")

            # 去重：reviewId 末段是微信读书内部 ID，可直接精确比对
            token = rid.split("_", 2)[-1]
            exists = query("SELECT id FROM articles WHERE mp_id=? AND id LIKE ?",
                           (book_id, f"%_{token}"))
            if exists and not fetch_content:
                skip += 1
                continue

            html = wr.content(rid)
            link = extract_link(html, book_id)
            content = extract_content(html) if fetch_content else ""
            if not link:
                # 内容页拿不到链接时，退而用 reviewId 尾段推导短链
                # （剥 fakeid 前缀 + ~ 还原为 _），并校验标题匹配。
                short = short_url_from_review_id(rid, book_id)
                if short:
                    ok, _pt = wr.verify_short_url(short, title)
                    if ok:
                        link = short
            if not link:
                # 不能伪造 mp.weixin.qq.com/s/<内部ID> —— 那是微信读书内部
                # ID 拼出来的假短链，打开只会「参数错误」。留空等后续补链。
                print(f"  ⚠️  {name:16s} | {title[:28]} 未提取到原文链接，留空待补")
            upsert_article(book_id, title, link, content, 0, cover, rid)
            mark = "✅" if content else ("·" if link else "○")
            print(f"  {mark} {name:16s} | {title[:34]}")
            ok += 1
            time.sleep(INTERVAL_COLLECT)
        except Exception as e:
            print(f"  ❌ {name:16s} {str(e)[:70]}")
            fail += 1

    print(f"\n完成：新增/更新 {ok}，跳过 {skip}，失败 {fail}")

    # 滚动留存：每次采集后清理过期图文
    try:
        import subprocess
        subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(os.path.abspath(__file__)), "prune.py")],
            check=False, timeout=120)
    except Exception as e:
        print(f"[prune] 清理异常（不影响采集结果）: {str(e)[:60]}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
