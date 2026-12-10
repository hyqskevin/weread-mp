#!/usr/bin/env python3
"""从本地文章库直接列专题讲座清单（不抓正文，快）。

识别规则来自 config.yaml 的 profiles.<name>：标题或摘要命中 keywords
即视为讲座，然后从标题+摘要+（已有的）正文里解析时间/地点/主讲人。

适合「先看看有哪些讲座」的快速浏览；要完整字段请走
event_fetch.py → event_extract.py → event_report.py。

用法：
    ./scripts/run.sh event_list.py library
    ./scripts/run.sh event_list.py library --limit 50
    ./scripts/run.sh event_list.py library --out /tmp/x.md
"""
import argparse
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.config import REPORT_TIMEZONE  # noqa: E402
from weread_mp.db import query  # noqa: E402

SPEAKER_PATS = [
    r"(?:嘉宾简介|主讲人简介|主讲嘉宾简介)[：:\s]*([^\s，。、；,;（(]{2,8})(?:[，,、\s]|$)",
    r"(?:主讲人|主讲嘉宾|主讲|嘉宾|分享人|领读人|对谈|导读)[：:]\s*([^\s，。、；,;（(]{2,8})",
    r"(?:主讲人|主讲嘉宾|分享人)[：:\s]*([^\s，。、；,;（(]{2,8})\s*[，,]",
    r"(?:邀请到|特别邀请)\s*([^\s，。、；,;（(]{2,8})\s*(?:教授|老师|博士|研究员|作家|诗人|学者)",
    r"(?:和|与)([^\s，。、；,;（(]{2,8})(?:教授|老师|博士|一起)",
]
TITLE_NOISE_RE = re.compile(r"(预告|\|)")


def parse_one(row, kw, title_kw, venue, online):
    """单篇文章 → 讲座 dict，非讲座返回 None。"""
    title = row["title"] or ""
    digest = row["description"] or ""
    body = L.flat_text(row["content"] or "")
    haystack = f"{title} {digest} {body}"

    hit = (title_kw and title_kw.search(title)) or (kw and kw.search(digest))
    if not hit and body:
        hit = kw and kw.search(body[:500])
    if not hit:
        return None

    lec = {
        "article_id": row["id"],
        "title": title,
        "url": row["url"] or "",
        "publish_date": (datetime.fromtimestamp(row["publish_time"]).strftime("%Y-%m-%d")
                         if row["publish_time"] else ""),
        "date": "", "time": "", "venue": "", "speaker": "", "speaker_bio": "",
    }

    m = L.DATE_FULL_RE.search(haystack)
    if m:
        y, mo, d = m.group(1), m.group(2), m.group(3)
        lec["date"] = f"{y}-{int(mo):02d}-{int(d):02d}"
        if m.group(5):
            lec["time"] = f"{m.group(5)}:{m.group(6)}"
            if m.group(7):
                lec["time"] += f"-{m.group(7)}:{m.group(8)}"

    vm = venue.search(haystack) if venue else None
    if vm:
        lec["venue"] = vm.group(1)
    elif online and online.search(haystack):
        lec["venue"] = online.search(haystack).group(0)

    for pat in SPEAKER_PATS:
        sm = re.search(pat, haystack)
        if sm:
            cand = sm.group(1).strip()
            if (L.NAME_OK_RE.match(cand) and cand not in L.NAME_STOPWORDS):
                lec["speaker"] = cand
            break

    if lec["speaker"]:
        bm = re.search(re.escape(lec["speaker"]) + r"\s*[，,]?\s*([^。]{50,240}?[。])",
                       haystack)
        if bm:
            lec["speaker_bio"] = bm.group(1).strip()[:220]

    lec["topic"] = TITLE_NOISE_RE.sub(" ", title).strip()
    return lec


def main():
    ap = argparse.ArgumentParser(description="从本地库列专题讲座清单")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--limit", type=int, default=20, help="最多列多少场")
    ap.add_argument("--out", default="", help="写 Markdown 到该路径")
    ap.add_argument("--quiet", action="store_true", help="不打印正文")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    mp_id = L.resolve_mp_id(p)
    mp_name = L.resolve_mp_name(p)
    kw = L.keyword_re(p)
    title_kw = L.title_keyword_re(p)
    if not kw and not title_kw:
        print("❌ profile 缺少 keywords，无法判定讲座")
        return 1
    venue = L.venue_re(p)
    online = L.online_re(p)

    rows = query(
        "SELECT id, title, COALESCE(description,'') AS description, "
        "COALESCE(content,'') AS content, url, publish_time "
        "FROM articles WHERE mp_id=? ORDER BY publish_time DESC LIMIT ?",
        (mp_id, args.limit * 5))

    lectures = []
    seen_titles = set()
    for r in rows:
        # 同名文章在库里有多种 id 形态（长链/短链各一条），按标题去重
        t = (r["title"] or "").strip()
        if t in seen_titles:
            continue
        lec = parse_one(r, kw, title_kw, venue, online)
        if lec:
            seen_titles.add(t)
            lectures.append(lec)
        if len(lectures) >= args.limit:
            break

    print(f"扫描 {len(rows)} 篇，识别出 {len(lectures)} 场\n")

    heading = p.get("report_title") or f"{mp_name} · 讲座信息"
    lines = [f"# {heading}", "",
             f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} "
             f"| 共 {len(lectures)} 场", ""]
    for i, l in enumerate(lectures, 1):
        lines.append(f"## {i}. {l['topic']}")
        meta = []
        if l["date"]:
            meta.append(f"**时间**：{l['date']}" + (f" {l['time']}" if l["time"] else ""))
        if l["venue"]:
            meta.append(f"**地点**：{l['venue']}")
        if l["speaker"]:
            meta.append(f"**主讲人**：{l['speaker']}")
        if meta:
            lines.append(" | ".join(meta))
        if l["speaker_bio"]:
            lines.append("")
            lines.append(f"**嘉宾简介**：{l['speaker_bio']}")
        lines.append("")
        lines.append(f"来源：{l['publish_date']} 发布 [原文]({l['url']})" if l["url"]
                     else f"来源：{l['publish_date']} 发布（无链接，见公众号）")
        lines.append("")
    report = "\n".join(lines)

    if not args.quiet:
        print(report[:4000])
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"\n已写入 {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
