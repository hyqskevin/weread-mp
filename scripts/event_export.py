#!/usr/bin/env python3
"""导出结构化 JSON：讲座清单 + 每篇的海报图片 URL（供下游 OCR / 其他系统）。

用法：
    ./scripts/run.sh event_export.py library
    ./scripts/run.sh event_export.py library --src /tmp/raw.json --dst /tmp/export.json
默认：<workdir>/<profile>_raw.json → <workdir>/<profile>_export.json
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


def _tz(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(timedelta(hours=8))


def dstr(ts, tz):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")


def main():
    ap = argparse.ArgumentParser(description="导出结构化讲座 JSON")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--src", default="")
    ap.add_argument("--dst", default="")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    ensure_dirs()
    src = args.src or os.path.join(WORK_DIR, f"{args.profile}_raw.json")
    dst = args.dst or os.path.join(WORK_DIR, f"{args.profile}_export.json")
    if not os.path.exists(src):
        print(f"❌ 找不到 {src}，先跑 event_fetch.py {args.profile}")
        return 1

    title_kw = L.title_keyword_re(p)
    series = L.series_rules(p)
    venue = L.venue_re(p)
    online = L.online_re(p)
    tz = _tz(p.get("timezone") or "Asia/Shanghai")

    data = json.load(open(src, encoding="utf-8"))

    # 按标题去重（同一篇文章可能有多种 id 形态，保留正文最全的）
    by_title = {}
    for r in data:
        t = (r["title"] or "").strip()
        if t not in by_title or len(r.get("text", "")) > len(by_title[t].get("text", "")):
            by_title[t] = r
    rows = sorted(by_title.values(), key=lambda x: -(x["publish_time"] or 0))

    out = []
    for r in rows:
        title = L.clean(r["title"])
        if title_kw and not title_kw.search(title):
            continue
        t = r.get("text", "") or ""
        dset = []
        for d in L.find_dates(t):
            if d not in dset:
                dset.append(d)
        v = venue.search(t) if venue else None
        if not v and online:
            om = online.search(t)
            v = om
        sign = ""
        m = L.SIGNUP_COLON_RE.search(t)
        if m:
            sign = L.clip(m.group(1), 60)
        phones = L.find_phones(t, 1)
        out.append({
            "title": title,
            "publish_date": dstr(r["publish_time"], tz),
            "series": L.classify_series(series, title),
            "url": (r.get("url") or "").split("#rd")[0],
            "event_dates": dset[:5],
            "venue": L.clip(v.group(1) if v and v.groups() else (v.group(0) if v else ""), 40),
            "speakers": L.find_speakers(t, 4),
            "signup": sign,
            "phone": phones[0] if phones else "",
            "image_count": len(r.get("images", [])),
            "images": r.get("images", []),
        })

    with open(dst, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"{len(out)} 篇 → {dst}")
    c = Counter(o["series"] or "其他" for o in out)
    for k, v in c.most_common():
        print(f"  {v:4d}  {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
