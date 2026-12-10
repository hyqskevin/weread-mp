#!/usr/bin/env python3
"""从抓好的正文里抽取讲座/活动关键字段。

输入 event_fetch.py 的输出（每篇带 text/images），输出结构化字段：
时间 / 地点 / 主讲嘉宾（姓名+单位）/ 报名方式 / 电话 / 图片数。

用法：
    ./scripts/run.sh event_extract.py library
    ./scripts/run.sh event_extract.py library --src /tmp/raw.json --dst /tmp/fields.json
默认：<workdir>/<profile>_raw.json → <workdir>/<profile>_fields.json
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.config import WORK_DIR, ensure_dirs  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="抽取讲座/活动关键字段")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--src", default="", help="输入 json（默认 workdir/<profile>_raw.json）")
    ap.add_argument("--dst", default="", help="输出 json（默认 workdir/<profile>_fields.json）")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    ensure_dirs()
    src = args.src or os.path.join(WORK_DIR, f"{args.profile}_raw.json")
    dst = args.dst or os.path.join(WORK_DIR, f"{args.profile}_fields.json")
    if not os.path.exists(src):
        print(f"❌ 找不到 {src}，先跑 event_fetch.py {args.profile}")
        return 1

    venue = L.venue_re(p)
    online = L.online_re(p)
    vlabel = L.venue_label_re()
    addr = L.addr_re()

    data = json.load(open(src, encoding="utf-8"))
    res = []
    for r in data:
        t = r.get("text", "") or ""
        venues = [L.clip(x, 40) for x in venue.findall(t)][:4] if venue else []
        if not venues and online:
            m = online.search(t)
            if m:
                venues = [m.group(0)]
        m = L.VOL_RE.search(r.get("title") or "")
        res.append({
            "id": r["id"],
            "title": r["title"],
            "url": r["url"],
            "publish_time": r["publish_time"],
            "image_count": len(r.get("images", [])),
            "dates": L.find_dates(t),
            "venues": venues,
            "venue_label": [L.clip(x[1], 60) for x in vlabel.findall(t)][:3],
            "addresses": [L.clip(x, 40) for x in addr.findall(t)][:3],
            "speakers": L.find_speakers(t),
            "signup": L.find_signup(t),
            "phones": L.find_phones(t),
            "has_qr": bool(L.QR_RE.search(t)),
            "text_len": len(t),
            "vol": m.group(1) if m else "",
        })

    with open(dst, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    n_dated = sum(1 for x in res if x["dates"])
    n_venue = sum(1 for x in res if x["venues"])
    n_spk = sum(1 for x in res if x["speakers"])
    print(f"{len(res)} 条 → {dst}")
    print(f"  有时间 {n_dated} / 有地点 {n_venue} / 有嘉宾 {n_spk}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
