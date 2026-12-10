#!/usr/bin/env python3
"""生成专题讲座/活动清单报告（Markdown）+ 海报图片 URL 清单。

用法：
    ./scripts/run.sh event_report.py library
    ./scripts/run.sh event_report.py library --src /tmp/raw.json --out /tmp/report.md
默认：<workdir>/<profile>_raw.json → <workdir>/<profile>_report.md
"""
import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.config import WORK_DIR, ensure_dirs  # noqa: E402
from weread_mp.db import query  # noqa: E402


def _tz(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(timedelta(hours=8))


def main():
    ap = argparse.ArgumentParser(description="生成专题讲座清单报告")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--src", default="", help="输入 json（默认 workdir/<profile>_raw.json）")
    ap.add_argument("--out", default="", help="输出 md（默认 workdir/<profile>_report.md）")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    mp_id = L.resolve_mp_id(p)
    mp_name = L.resolve_mp_name(p)
    ensure_dirs()
    src = args.src or os.path.join(WORK_DIR, f"{args.profile}_raw.json")
    dst = args.out or os.path.join(WORK_DIR, f"{args.profile}_report.md")
    if not os.path.exists(src):
        print(f"❌ 找不到 {src}，先跑 event_fetch.py {args.profile}")
        return 1

    title_kw = L.title_keyword_re(p)
    series = L.series_rules(p)
    venue = L.venue_re(p)
    online = L.online_re(p)
    tz = _tz(p.get("timezone") or "Asia/Shanghai")

    data = json.load(open(src, encoding="utf-8"))

    by_title = {}
    for r in data:
        t = (r["title"] or "").strip()
        if t not in by_title or len(r.get("text", "")) > len(by_title[t].get("text", "")):
            by_title[t] = r
    rows = sorted(by_title.values(), key=lambda x: -(x["publish_time"] or 0))

    events = [r for r in rows
              if not title_kw or title_kw.search(r["title"] or "")]

    total_in_db = query("SELECT COUNT(*) c FROM articles WHERE mp_id=?", (mp_id,))
    n_db = total_in_db[0]["c"] if total_in_db else 0

    heading = p.get("report_title") or f"{mp_name} · 讲座/活动清单"
    out = [f"# {heading}\n"]
    out.append(f"- 数据源：本地微信读书文章库 → `feeds.mp_name='{mp_name}'`（id=`{mp_id}`）")
    out.append(f"- 库内文章总数：{n_db} 篇")
    out.append(f"- 标题去重后：**{len(rows)}** 篇；"
               f"其中判定为讲座/活动类：**{len(events)}** 篇")
    out.append(f"- 本次已抓到正文 HTML：**{sum(1 for r in rows if r.get('text'))}** 篇\n")

    # 一、栏目分布
    c = Counter()
    for r in events:
        c[L.classify_series(series, r["title"] or "") or "（未归类·其他）"] += 1
    out.append("## 一、栏目（系列）分布\n")
    out.append("| 栏目 | 篇数 |")
    out.append("|---|---|")
    for k, v in c.most_common():
        out.append(f"| {k} | {v} |")
    out.append("")

    # 二、明细表
    out.append("## 二、文章清单\n")
    out.append("| # | 发布日期 | 标题 | 栏目 | 时间 | 地点 | 主讲/嘉宾 | 报名方式 | 电话 | 图片数 | 链接 |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(events, 1):
        t = r.get("text", "") or ""
        title = L.clean(r["title"])
        dstr = (datetime.fromtimestamp(r["publish_time"], tz).strftime("%Y-%m-%d")
                if r["publish_time"] else "未获取到")
        dates = []
        for d in L.find_dates(t):
            if d not in dates:
                dates.append(d)
        dset = " / ".join(dates[:3]) or "未获取到"
        v = venue.search(t) if venue else None
        if not v and online:
            v = online.search(t)
        venue_s = L.clip(v.group(1) if v and v.groups() else (v.group(0) if v else ""), 26) \
            if v else "未获取到"
        sp = L.find_speakers(t, 3)
        sps = "；".join(f"{s['name']}" + (f"（{s['unit']}）" if s["unit"] else "")
                        for s in sp) if sp else "未获取到"
        sign = ""
        m = L.SIGNUP_COLON_RE.search(t)
        if m:
            sign = L.clip(m.group(1), 40)
        phones = L.find_phones(t, 1)
        phs = phones[0] if phones else "未获取到"
        ni = len(r.get("images", []))
        link = (r.get("url") or "").split("#rd")[0]
        ltype = r.get("link_type") or ""
        if not link:
            link = "未获取到"
        elif ltype:
            link = f"{link} ({ltype})"
        out.append(f"| {i} | {dstr} | {title} | "
                   f"{L.classify_series(series, title) or '—'} | {dset} | "
                   f"{venue_s} | {sps} | {sign or '未获取到'} | {phs} | {ni} | {link} |")
    out.append("")

    # 三、海报图片清单
    out.append("## 三、海报图片 URL 清单（按文章分组）\n")
    n_with = total_img = 0
    for i, r in enumerate(events, 1):
        imgs = r.get("images", [])
        if not imgs:
            continue
        n_with += 1
        total_img += len(imgs)
        out.append(f"### {i}. {L.clean(r['title'])}")
        pub = (datetime.fromtimestamp(r["publish_time"], tz).strftime("%Y-%m-%d")
               if r["publish_time"] else "未获取到")
        out.append(f"- 发布日期：{pub} | 图片数：{len(imgs)}")
        out.append(f"- 链接：{(r.get('url') or '').split('#rd')[0]}")
        for j, u in enumerate(imgs, 1):
            out.append(f"  {j}. {u}")
        out.append("")
    out.append(f"**合计：{n_with} 篇文章共 {total_img} 张图片 URL**\n")

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print(f"→ {dst}  ({len(events)} 篇活动类 / {n_with} 篇有图 / {total_img} 张图)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
