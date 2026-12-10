#!/usr/bin/env python3
"""按关键词/提示词检索本地文章库。

这是「用户输入提示词 → 获取对应文章」的核心入口。

用法：
    ./scripts/run.sh weread_query.py "AI Agent"          # 标题+摘要全文匹配
    ./scripts/run.sh weread_query.py "大模型" --days 7    # 限定最近7天
    ./scripts/run.sh weread_query.py "Claude" --mp 公众号A # 限定公众号
    ./scripts/run.sh weread_query.py "开源" --full        # 返回正文前 500 字
    ./scripts/run.sh weread_query.py "AI" --limit 50 --json
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from weread_mp.db import query  # noqa: E402


def strip_html(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("keyword", nargs="+", help="关键词（空格分隔视为 OR）")
    ap.add_argument("--days", type=int, default=0, help="限定最近 N 天（0=不限）")
    ap.add_argument("--mp", default="", help="限定公众号名（模糊匹配）")
    ap.add_argument("--limit", type=int, default=30, help="返回条数上限")
    ap.add_argument("--full", action="store_true", help="返回正文前 500 字")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args()

    # argparse 的 nargs="+" 会把 "Agent 智能体" 当成一个元素，这里再按空格/逗号拆开
    raw = args.keyword if isinstance(args.keyword, list) else [args.keyword]
    kws = []
    for item in raw:
        for k in re.split(r"[\s,，、]+", item):
            if k:
                kws.append(k)
    if not kws:
        print("请提供至少一个关键词")
        return 1

    sql = ("SELECT f.mp_name, a.title, a.url, a.publish_time, "
           "COALESCE(a.description,'') AS description, "
           "COALESCE(a.content,'') AS content "
           "FROM articles a JOIN feeds f ON a.mp_id=f.id")
    params = []
    where = []
    if args.days:
        where.append("a.publish_time >= ?")
        params.append(int(time.time()) - args.days * 86400)
    if args.mp:
        where.append("f.mp_name LIKE ?")
        params.append(f"%{args.mp}%")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY a.publish_time DESC"

    rows = query(sql, params)

    # 关键词打分匹配：标题命中权重高，摘要/正文次之
    hits = []
    for r in rows:
        title = r["title"] or ""
        desc = strip_html(r["description"])
        body = strip_html(r["content"])
        score = 0
        matched = []
        for k in kws:
            kl = k.lower()
            if kl in title.lower():
                score += 10
                matched.append(k)
            elif kl in desc.lower():
                score += 4
                matched.append(k)
            elif kl in body.lower():
                score += 1
                matched.append(k)
        if score > 0:
            hits.append({
                "score": score,
                "mp_name": r["mp_name"],
                "title": title,
                "url": r["url"],
                "publish_time": r["publish_time"],
                "publish_date": (time.strftime("%Y-%m-%d", time.localtime(r["publish_time"]))
                                 if r["publish_time"] else ""),
                "digest": desc[:200],
                "content_preview": body[:500] if args.full else "",
                "matched": matched,
            })

    hits.sort(key=lambda x: (-x["score"], -(x["publish_time"] or 0)))
    hits = hits[:args.limit]

    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0

    if not hits:
        print(f"没有匹配「{' '.join(kws)}」的文章")
        if args.days:
            print(f"（限定最近 {args.days} 天，可放宽或先跑采集脚本）")
        return 0

    print(f"匹配「{' '.join(kws)}」共 {len(hits)} 篇\n")
    for h in hits:
        print(f"【{h['mp_name']}】{h['title']}")
        print(f"  {h['publish_date']}  匹配:{','.join(h['matched'])}")
        if h["digest"]:
            print(f"  {h['digest'][:110]}")
        if h["content_preview"]:
            print(f"  正文: {h['content_preview'][:150]}…")
        print(f"  {h['url']}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
