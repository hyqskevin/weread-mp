#!/usr/bin/env python3
"""抓取专题公众号的文章正文 HTML + 海报图片 URL。

数据源优先微信读书 API（/web/mp/content），带 reviewId 的文章能直接拿到
完整正文 HTML（含 data-src 图片地址），不受微信「环境异常」风控影响；
拿不到时回退到直接抓 mp.weixin.qq.com 原文链接。

目标公众号来自 config.yaml 的 profiles.<name>（mp_id 或 mp_name）。

用法：
    ./scripts/run.sh event_fetch.py library --limit 30    # 小批量试
    ./scripts/run.sh event_fetch.py library --all         # 全量
    ./scripts/run.sh event_fetch.py library --only-event  # 只抓讲座/活动类
    ./scripts/run.sh event_fetch.py library --all --resume
输出：<storage.workdir>/<profile>_raw.json
      [{id,title,url,publish_time,images[],text,source,error}]
"""
import argparse
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.client import Weread  # noqa: E402
from weread_mp.config import UA, WORK_DIR, ensure_dirs  # noqa: E402
from weread_mp.db import query  # noqa: E402
from weread_mp.review import review_id_of  # noqa: E402


def fetch_via_wechat(url):
    """直接抓微信原文页。带 weread 的 Origin 头会触发「环境异常」，所以不带。"""
    h = {
        "User-Agent": UA,
        "Referer": "https://mp.weixin.qq.com/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    req = urllib.request.Request(url.split("#rd")[0], headers=h)
    html = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "ignore")
    if "环境异常" in html:
        return ""
    return html


def main():
    ap = argparse.ArgumentParser(description="抓取专题公众号正文与图片")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--limit", type=int, default=0, help="只抓最近 N 篇")
    ap.add_argument("--all", action="store_true", help="全量")
    ap.add_argument("--only-event", action="store_true",
                    help="只抓标题命中讲座关键词的")
    ap.add_argument("--ids", default="", help="指定文章 id（逗号分隔）")
    ap.add_argument("--delay", type=float, default=0.8, help="请求间隔（秒）")
    ap.add_argument("--out", default="", help="输出路径（默认 workdir/<profile>_raw.json）")
    ap.add_argument("--resume", action="store_true", help="跳过已有记录")
    ap.add_argument("--no-wechat", action="store_true",
                    help="不回落抓微信原文（只用微信读书接口）")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    mp_id = L.resolve_mp_id(p)
    mp_name = L.resolve_mp_name(p)
    ensure_dirs()
    out_path = args.out or os.path.join(WORK_DIR, f"{args.profile}_raw.json")

    kw = L.keyword_re(p)

    if args.ids:
        ids = [i.strip() for i in args.ids.split(",") if i.strip()]
        ph = ",".join("?" * len(ids))
        rows = query(f"SELECT id,title,url,publish_time,review_id FROM articles "
                     f"WHERE id IN ({ph})", ids)
    else:
        rows = query("SELECT id,title,url,publish_time,review_id FROM articles "
                     "WHERE mp_id=? ORDER BY publish_time DESC", (mp_id,))
    if args.only_event and kw:
        rows = [r for r in rows if kw.search(r["title"] or "")]
    if args.limit:
        rows = rows[:args.limit]

    done = {}
    if args.resume and os.path.exists(out_path):
        try:
            for rec in json.load(open(out_path, encoding="utf-8")):
                done[rec["id"]] = rec
        except Exception:
            done = {}

    print(f"[event_fetch] profile={args.profile} 目标={mp_name} ({mp_id})")
    print(f"[event_fetch] 待抓 {len(rows)} 篇，已有 {len(done)} 篇 → {out_path}\n")

    wr = Weread()
    results = list(done.values())
    ok = fail = 0
    for i, r in enumerate(rows):
        if r["id"] in done:
            continue
        rec = {"id": r["id"], "title": r["title"], "url": r["url"],
               "publish_time": r["publish_time"], "images": [], "text": "",
               "source": "", "error": ""}
        rid = (r.get("review_id") or "").strip() or review_id_of(r["id"], mp_id)
        html = ""
        if rid:
            try:
                html, reason = wr.content_detail(rid)
                if html:
                    rec["source"] = "weread"
                else:
                    # 空壳 / reviewId 失效 / 文章已删除，都记下来方便排查
                    rec["error"] = f"weread:{reason}"
            except Exception as e:
                rec["error"] = f"weread:{type(e).__name__}"
        if not html and r["url"] and not args.no_wechat:
            try:
                html = fetch_via_wechat(r["url"])
                if html:
                    rec["source"] = "wechat"
                    rec["error"] = ""
                elif not rec["error"]:
                    rec["error"] = "wechat:环境异常拦截"
            except Exception as e:
                rec["error"] = f"wechat:{type(e).__name__}"
        if html:
            imgs = []
            for u in L.IMG_RE.findall(html):
                u = L.norm_img(u)
                if "mmbiz.qpic.cn" in u and u not in imgs:
                    imgs.append(u)
            rec["images"] = imgs
            rec["text"] = L.strip_html(html)
            ok += 1
        else:
            fail += 1
            if not rec["error"]:
                rec["error"] = "no_html"
        results.append(rec)
        if (i + 1) % 25 == 0 or i == len(rows) - 1:
            print(f"[{i+1}/{len(rows)}] ok={ok} fail={fail} "
                  f"{(r['title'] or '')[:34]}", flush=True)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(results, f, ensure_ascii=False, indent=1)
        time.sleep(args.delay)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print(f"\n完成 ok={ok} fail={fail} → {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
