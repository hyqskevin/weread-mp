#!/usr/bin/env python3
"""一次性迁移：给 articles 表补 review_id 列，并回填能从 id 尾段还原的 reviewId。

注意：sn 型 id（24 位 hex 尾段）当初入库时把 reviewId 信息丢掉了，
无法离线还原 —— 这类行 review_id 保持为空，靠后续 collect 重新写入。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.db import init_db, query, execute  # noqa: E402
from weread_mp.review import review_id_of  # noqa: E402

init_db()
rows = query("SELECT id, mp_id, title, url, review_id FROM articles")
filled = skipped = has = 0
for r in rows:
    if (r.get("review_id") or "").strip():
        has += 1
        continue
    rid = review_id_of(r["id"], r["mp_id"])
    if rid:
        execute("UPDATE articles SET review_id=? WHERE id=?", (rid, r["id"]))
        filled += 1
    else:
        skipped += 1

print(f"总文章 {len(rows)} 篇")
print(f"  已有 review_id      : {has}")
print(f"  本次回填成功        : {filled}")
print(f"  无法还原(sn 型 id)  : {skipped}")
