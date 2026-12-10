#!/usr/bin/env python3
"""微信读书历史文章回补：/web/mp/articles 翻页拉取公众号历史推文入库。

⚠️ 2026-12 实测：该接口对所有公众号返回 {"errCode":-2041}，上游疑似改版。
    此时本脚本会明确报错退出，而不是假装「没有更多历史」。
    增量采集（collect.py）走的是 /api/mp/cover，不受影响。

用法：
    ./scripts/run.sh backfill.py MP_WXS_1234567890            # 回补全部历史
    ./scripts/run.sh backfill.py MP_WXS_1234567890 --pages 15 # 限页数
    ./scripts/run.sh backfill.py --all                        # 回补库里所有号
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.client import Weread  # noqa: E402
from weread_mp.config import INTERVAL_BACKFILL  # noqa: E402
from weread_mp.db import execute, query  # noqa: E402


def save_item(book_id, rid, title, digest, ts, pic=""):
    """写入一条文章（幂等：已存在则跳过）。

    id 格式与 collect.py 一致：{fake}-{book_id}_{reviewId末段}，
    末段是微信读书内部 ID（唯一且稳定）。
    url 先留空，由 fix_links.py 从内容页补真实原文链接。
    """
    fake = book_id.replace("MP_WXS_", "")
    token = rid.split("_", 2)[-1]
    aid = f"{fake}-{book_id}_{token}"
    if query("SELECT id FROM articles WHERE id=?", (aid,)):
        # 已存在则补上 review_id（老库可能没有这一列的信息）
        execute("UPDATE articles SET review_id=? WHERE id=? AND "
                "(review_id IS NULL OR review_id='')", (rid, aid))
        return 0
    now = int(time.time())
    execute(
        "INSERT INTO articles (id, mp_id, title, url, pic_url, content, "
        "has_content, description, publish_time, create_time, created_at, "
        "updated_at, status, review_id) VALUES (?,?,?,?,?,\"\",0,?,?,?,?,0,1,?)",
        (aid, book_id, title, "", pic, digest or "", ts or now, ts or now,
         now, now, rid))
    return 1


def main():
    args = [a for a in sys.argv[1:] if a.startswith("MP_WXS_")]
    max_pages = 30
    if "--pages" in sys.argv:
        max_pages = int(sys.argv[sys.argv.index("--pages") + 1])
    if "--all" in sys.argv:
        args = [r["id"] for r in query("SELECT id FROM feeds ORDER BY created_at")]
    if not args:
        print(__doc__)
        return 1

    wr = Weread()
    total = 0
    for book_id in args:
        name = (query("SELECT mp_name FROM feeds WHERE id=?", (book_id,)) or
                [{"mp_name": book_id}])[0]["mp_name"]
        print(f"=== 回补 {name} ({book_id}) ===")
        offset, page, seen = 0, 0, set()
        while page < max_pages:
            try:
                reviews = wr.articles_page(book_id, offset)
            except RuntimeError as e:
                # 接口明确不可用（errCode），不是网络抖动 —— 直接失败，别装成功
                print(f"  ❌ {e}")
                return 2
            except Exception as e:
                print(f"  请求异常: {str(e)[:70]}")
                break
            if not reviews:
                print(f"  第{page + 1}页无数据，结束")
                break

            items = []
            for rev in reviews:
                for sub in (rev.get("subReviews") or []):
                    rd = sub.get("review") or {}
                    rid = sub.get("reviewId") or rd.get("reviewId") or ""
                    mp = rd.get("mpInfo") or {}
                    if rid and rid not in seen:
                        seen.add(rid)
                        items.append((rid, (mp.get("title") or "").strip(),
                                      (mp.get("content") or "").strip(),
                                      rev.get("createTime") or
                                      rd.get("createTime") or 0,
                                      mp.get("pic_url") or ""))
            if not items:
                print(f"  第{page + 1}页无可入库条目，结束")
                break

            new = 0
            for rid, title, digest, ts, pic in items:
                new += save_item(book_id, rid, title, digest, ts, pic)
            total += new
            print(f"  第{page + 1}页(offset={offset}): {len(items)} 条，"
                  f"新入库 {new}")
            offset += 20
            page += 1
            time.sleep(INTERVAL_BACKFILL)

        now = int(time.time())
        execute("UPDATE feeds SET sync_time=?, update_time=? WHERE id=?",
                (now, now, book_id))

    print(f"\n回补完成：共新增 {total} 篇")
    return 0


if __name__ == "__main__":
    sys.exit(main())
