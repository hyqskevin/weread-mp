#!/usr/bin/env python3
"""公众号图文留存策略：只保留近 N 年的文章记录。

用法：
    ./scripts/run.sh prune.py            # 删除超过保留期的文章
    ./scripts/run.sh prune.py --days 365 # 自定义保留天数

设计说明：
- 只删 articles 表的过期行，不动 feeds（订阅关系保留）。
- publish_time=0 的记录按 create_time 判断；两者都缺省视为过期。
- 删除前备份（轻量，仅一次/天），删除后 VACUUM 回收空间。
- 被 collect.py 在每次采集完成后自动调用，实现滚动留存。
"""
import argparse
import os
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.config import DB_PATH, RETAIN_DAYS  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=RETAIN_DAYS,
                    help=f"保留最近 N 天（默认 {RETAIN_DAYS}）")
    args = ap.parse_args()

    cutoff = int(time.time()) - args.days * 86400
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    total = cur.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    old = cur.execute(
        "SELECT COUNT(*) FROM articles "
        "WHERE COALESCE(NULLIF(publish_time,0), create_time, 0) < ?",
        (cutoff,)).fetchone()[0]

    if old == 0:
        print(f"[prune] 共 {total} 篇，全部在近 {args.days} 天内，无需清理")
        conn.close()
        return 0

    # 删除前备份（轻量，仅一次/天）
    bak = DB_PATH + f".bak-prune-{time.strftime('%Y%m%d')}"
    if not os.path.exists(bak):
        shutil.copy2(DB_PATH, bak)
        print(f"[prune] 已备份 → {bak}")

    cur.execute(
        "DELETE FROM articles "
        "WHERE COALESCE(NULLIF(publish_time,0), create_time, 0) < ?",
        (cutoff,))
    deleted = cur.rowcount
    conn.commit()
    cur.execute("VACUUM")
    conn.close()

    print(f"[prune] 删除 {deleted} 篇过期文章（> {args.days} 天），"
          f"剩余 {total - deleted} 篇，数据库已 VACUUM")
    return 0


if __name__ == "__main__":
    sys.exit(main())
