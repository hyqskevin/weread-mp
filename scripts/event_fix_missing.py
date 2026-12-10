#!/usr/bin/env python3
"""补齐「无 URL / 微信读书返回空壳」文章的字段。

两类情况：
  1. articles.url 为空但库里 description 存了「时间+地点」摘要 → 用摘要回填正文
  2. 微信读书内容页返回空壳（正文很短且无图）→ 同样用 description 摘要替换

用法：
    ./scripts/run.sh event_fix_missing.py library
    ./scripts/run.sh event_fix_missing.py library --src /tmp/raw.json --dst /tmp/fixed.json
默认：<workdir>/<profile>_raw.json → <workdir>/<profile>_raw_fixed.json
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.config import WORK_DIR, ensure_dirs  # noqa: E402
from weread_mp.db import query  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="用 description 摘要补齐缺失字段")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--src", default="")
    ap.add_argument("--dst", default="")
    ap.add_argument("--shell-bytes", type=int, default=40000,
                    help="正文短于多少字节且无图视为「空壳」（默认 40000）")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    mp_id = L.resolve_mp_id(p)
    ensure_dirs()
    src = args.src or os.path.join(WORK_DIR, f"{args.profile}_raw.json")
    dst = args.dst or os.path.join(WORK_DIR, f"{args.profile}_raw_fixed.json")
    if not os.path.exists(src):
        print(f"❌ 找不到 {src}，先跑 event_fetch.py {args.profile}")
        return 1

    data = json.load(open(src, encoding="utf-8"))

    # 库里 url 为空的文章，按标题聚合它们的 description / url
    desc_map = {}
    for r in query("SELECT title, description, url FROM articles "
                   "WHERE mp_id=? AND (url IS NULL OR url='')", (mp_id,)):
        desc_map.setdefault((r["title"] or "").strip(), []).append(
            {"description": r["description"] or "", "url": r["url"] or ""})

    fixed_url = filled_text = 0
    for rec in data:
        t = (rec.get("title") or "").strip()
        entries = desc_map.get(t)
        if not entries:
            continue
        if not rec.get("url"):
            for e in entries:
                if e["url"] and "chksm=" in e["url"]:
                    rec["url"] = e["url"]
                    fixed_url += 1
                    break
        if rec.get("source") == "description":
            continue
        if not rec.get("images") and len(rec.get("text", "")) < args.shell_bytes:
            dtxt = "\n".join(e["description"] for e in entries
                             if e["description"]).strip()
            if dtxt:
                rec["text"] = dtxt
                rec["source"] = "description"
                rec["note"] = "微信读书内容页返回空壳，字段来自 description 摘要"
                filled_text += 1

    with open(dst, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"→ {dst}  (补链接 {fixed_url} 篇 / 用摘要回填正文 {filled_text} 篇)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
