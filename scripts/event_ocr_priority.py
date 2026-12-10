#!/usr/bin/env python3
"""挑出「需要 OCR 重点处理」的文章（海报图承载关键信息 / 文本缺失关键字段）。

判定规则：
  A. 正文缺 时间 / 地点 / 嘉宾 任一关键字段 —— 海报上大概率有
  B. 属于强讲座型活动（strong_keywords）但未解析出嘉宾 —— 海报含嘉宾简介
  C. 图片数很多 —— 多页海报，需逐张 OCR 按顺序拼读

用法：
    ./scripts/run.sh event_ocr_priority.py library
    ./scripts/run.sh event_ocr_priority.py library --src /tmp/export.json
默认：<workdir>/<profile>_export.json → <workdir>/<profile>_ocr_priority.md
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.config import WORK_DIR, ensure_dirs  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="列出需要 OCR 补齐字段的文章")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--src", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--min-images", type=int, default=20,
                    help="图片数达到多少算「多页海报」（默认 20）")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    mp_name = L.resolve_mp_name(p)
    ensure_dirs()
    src = args.src or os.path.join(WORK_DIR, f"{args.profile}_export.json")
    dst = args.out or os.path.join(WORK_DIR, f"{args.profile}_ocr_priority.md")
    if not os.path.exists(src):
        print(f"❌ 找不到 {src}，先跑 event_export.py {args.profile}")
        return 1

    strong = L.strong_keyword_re(p)
    data = json.load(open(src, encoding="utf-8"))

    pri = []
    for o in data:
        reasons = []
        if not o["event_dates"]:
            reasons.append("正文缺时间")
        if not o["venue"]:
            reasons.append("正文缺地点")
        if not o["speakers"]:
            reasons.append("正文缺嘉宾")
        if strong and strong.search(o["title"]) and not o["speakers"]:
            reasons.append("主讲型活动但未解析出嘉宾")
        if o["image_count"] >= args.min_images:
            reasons.append(f"图片多({o['image_count']}张)，多页海报")
        if not o["images"]:
            reasons.append("无图片")
        if reasons:
            pri.append((o, reasons))

    pri.sort(key=lambda x: (-len(x[1]), -x[0]["image_count"]))

    out = [f"# {mp_name} · 需要 OCR 重点处理的文章\n"]
    out.append(f"共 **{len(pri)}** 篇（总活动类 {len(data)} 篇）\n")
    out.append("## 判定说明")
    out.append("- `正文缺时间/地点/嘉宾`：文本里没抓到，但海报图上通常印着，需 OCR 补齐")
    out.append("- `主讲型活动但未解析出嘉宾`：讲座/沙龙类，海报常有嘉宾姓名+单位+照片")
    out.append("- `图片多(N张)`：多页海报，需逐张 OCR 并按顺序拼读\n")

    out.append("## 优先级列表\n")
    out.append("| 优先级 | 发布日期 | 标题 | 缺失/特征 | 图片数 | 链接 |")
    out.append("|---|---|---|---|---|---|")
    for i, (o, rs) in enumerate(pri, 1):
        prio = "P0" if len(rs) >= 3 else ("P1" if len(rs) == 2 else "P2")
        out.append(f"| {prio} | {o['publish_date']} | {o['title']} | {'；'.join(rs)} | "
                   f"{o['image_count']} | [原文]({o['url']}) |")
    out.append("")

    out.append("## 附：全部活动类文章图片 URL（按文章分组）\n")
    for i, o in enumerate(data, 1):
        if not o["images"]:
            continue
        out.append(f"### {i}. {o['title']}")
        out.append(f"- 发布日期：{o['publish_date']} | 栏目：{o['series'] or '其他'} | "
                   f"图片数：{o['image_count']}")
        out.append(f"- 链接：{o['url']}")
        for j, u in enumerate(o["images"], 1):
            out.append(f"  {j}. {u}")
        out.append("")

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    n0 = sum(1 for _, rs in pri if len(rs) >= 3)
    n1 = sum(1 for _, rs in pri if len(rs) == 2)
    n2 = sum(1 for _, rs in pri if len(rs) == 1)
    print(f"→ {dst}  ({len(pri)} 篇需 OCR: P0={n0} P1={n1} P2={n2} / "
          f"总图 {sum(o['image_count'] for o in data)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
