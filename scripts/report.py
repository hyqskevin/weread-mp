#!/usr/bin/env python3
"""标签日报：汇总某标签下公众号最近 24h 的更新，生成微信友好的 Markdown。

数据源：tags 表里标签的成员号（mps_id 存 JSON 数组），不做关键词过滤。
窗口：默认最近 24h；为空时先自动采集一次再试，仍空则回退到 fallback 天数。

用法：
    ./scripts/run.sh report.py                       # 用 config.yaml 的 report.default_tag
    ./scripts/run.sh report.py --tag AI              # 指定标签
    ./scripts/run.sh report.py --tag AI --days 3     # 自定义窗口（天）
    ./scripts/run.sh report.py --tag AI --no-collect # 不自动采集
    ./scripts/run.sh report.py --list-tags           # 列出所有标签
    ./scripts/run.sh report.py --out /path/x.md      # 指定输出路径
    ./scripts/run.sh report.py --quiet               # 只报文件路径

默认标签、窗口、回退天数来自 config.yaml 的 report 段。
"""
import argparse
import os
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.config import (REPORTS_DIR, REPORT_AUTO_COLLECT,  # noqa: E402
                              REPORT_DEFAULT_TAG, REPORT_FALLBACK_DAYS,
                              REPORT_WINDOW_DAYS)
from weread_mp.db import init_db, query, tag_feed_ids, tag_names  # noqa: E402


def fetch(days, feed_ids):
    """取窗口内该标签成员号的文章，按发布时间倒序。"""
    if not feed_ids:
        return []
    ph = ",".join("?" * len(feed_ids))
    sql = (
        "SELECT f.mp_name, a.title, a.url, a.publish_time "
        "FROM articles a JOIN feeds f ON a.mp_id = f.id "
        f"WHERE a.mp_id IN ({ph}) AND a.publish_time >= ? "
        "ORDER BY a.publish_time DESC")
    return query(sql, feed_ids + [int(time.time()) - days * 86400])


def build(rows, label, tag):
    """生成 Markdown 正文。"""
    mps = {r["mp_name"] for r in rows}
    lines = [
        f"# 📚 {tag}日报 · {datetime.now().strftime('%Y-%m-%d')}",
        "",
        f"> 统计范围：{label} ｜ 共 {len(rows)} 篇更新"
        f"（来自 {len(mps)} 个公众号）",
        "",
    ]
    by_mp = {}
    for r in rows:
        # 有些公众号把正文并进 title 字段，这里取首行做短标题，避免破坏 Markdown 列表格式
        title = (r["title"] or "").split("\n")[0].strip()
        if title:
            r = dict(r, title=title)
        by_mp.setdefault(r["mp_name"], []).append(r)

    for mp in sorted(by_mp, key=lambda m: -by_mp[m][0]["publish_time"]):
        lines.append(f"**{mp}**")
        for r in by_mp[mp]:
            d = datetime.fromtimestamp(r["publish_time"]).strftime("%m-%d")
            url = (r["url"] or "").split("#rd")[0]
            if url:
                lines.append(f"- [{r['title']}]({url})（{d}）")
            else:
                lines.append(f"- {r['title']}（{d}，暂无链接）")
        lines.append("")

    lines.append("---")
    lines.append("*由 weread-mp 自动采集生成，直接复制到微信即支持 Markdown 预览*")
    return "\n".join(lines).rstrip() + "\n"


def run_collect():
    """触发一次增量采集（静默）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        subprocess.run([sys.executable, os.path.join(here, "collect.py")],
                       capture_output=True, timeout=1200)
        return True
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser(description="标签日报生成器")
    ap.add_argument("--tag", default=REPORT_DEFAULT_TAG,
                    help="标签名（默认取 config.yaml 的 report.default_tag）")
    ap.add_argument("--days", type=int, default=REPORT_WINDOW_DAYS,
                    help=f"统计窗口天数（默认 {REPORT_WINDOW_DAYS}）")
    ap.add_argument("--no-collect", action="store_true",
                    help="窗口为空时不自动触发采集")
    ap.add_argument("--out", default="", help="输出文件路径（默认 reports/ 下）")
    ap.add_argument("--list-tags", action="store_true", help="列出所有标签")
    ap.add_argument("--quiet", action="store_true", help="不打印正文，只报文件路径")
    args = ap.parse_args()

    if args.list_tags:
        names = tag_names()
        if not names:
            print("❌ tags 表为空。")
            print("   在 config.yaml 的 subscriptions 里配好订阅列表，"
                  "再跑 ./scripts/run.sh sync.py")
            return 1
        print("可用标签：")
        for n in names:
            ids = tag_feed_ids(n)
            print(f"  - {n}（{len(ids)} 个公众号）")
        return 0

    if not args.tag:
        print("❌ 未指定标签，且 config.yaml 的 report.default_tag 为空。")
        print("   用 --tag 指定，或在 config.yaml 里设 report.default_tag")
        if tag_names():
            print(f"   可用标签：{', '.join(tag_names())}")
        return 1

    init_db()
    feed_ids = tag_feed_ids(args.tag)
    if not feed_ids:
        print(f"❌ tags 表里没有「{args.tag}」标签，或标签下没有公众号")
        print("   在 config.yaml 的 subscriptions 里加上这个标签，"
              "再跑 ./scripts/run.sh sync.py")
        return 1

    days = args.days
    rows = fetch(days, feed_ids)
    is_default_window = days == REPORT_WINDOW_DAYS

    # 窗口为空时，先采集一次再试
    if not rows and is_default_window and REPORT_AUTO_COLLECT and not args.no_collect:
        print(f"[report] {args.tag} {days * 24}h 无更新，先采集一次…")
        run_collect()
        rows = fetch(days, feed_ids)

    # 仍为空 → 回退到更宽的窗口
    if not rows and is_default_window and REPORT_FALLBACK_DAYS > days:
        rows = fetch(REPORT_FALLBACK_DAYS, feed_ids)
        if rows:
            days = REPORT_FALLBACK_DAYS

    if not rows:
        print(f"最近 {max(days, REPORT_FALLBACK_DAYS) * 24}h 无「{args.tag}」相关更新")
        return 0

    now = time.time()
    start = datetime.fromtimestamp(now - days * 86400).strftime("%m-%d %H:%M")
    end = datetime.fromtimestamp(now).strftime("%m-%d %H:%M")
    label = f"最近 {days * 24} 小时（{start} ~ {end}）"

    md = build(rows, label, args.tag)

    if args.out:
        out = args.out
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    else:
        os.makedirs(REPORTS_DIR, exist_ok=True)
        slug = args.tag.replace(" ", "_")
        out = os.path.join(REPORTS_DIR,
                           f"{slug}_daily_{datetime.now().strftime('%Y-%m-%d')}.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)

    if not args.quiet:
        print(md)
    print(f"\n[report] 报告已写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
