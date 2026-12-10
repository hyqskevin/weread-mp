#!/usr/bin/env python3
"""修复文章原文链接。

为什么需要：微信读书 reviewId 末段（~pFcV15fut...）是微信读书内部 ID，
不是 mp.weixin.qq.com/s/ 的短链 token，直接拼会得到「参数错误」。

三条路径（按优先级）：
  A. review/single  —— 轻量（~2.5 KB），直接给 doc_url，**首选**
  B. 内容页 HTML    —— 3-4 MB，从 msg_link / og:url 提取，链接最完整
  C. 短链推导       —— 由 id 尾段推导 + og:title 校验，兜底

用法：
    ./scripts/run.sh fix_links.py            # 只修仍是短链/缺失形式的
    ./scripts/run.sh fix_links.py --all      # 修所有缺链接/占位链接的
    ./scripts/run.sh fix_links.py --all --force  # 强制重取全部
    ./scripts/run.sh fix_links.py MP_WXS_xxx # 指定号
    ./scripts/run.sh fix_links.py --no-light # 跳过路径 A，只用内容页（慢）
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.client import Weread  # noqa: E402
from weread_mp.config import INTERVAL_FIXLINK  # noqa: E402
from weread_mp.db import execute, query  # noqa: E402
from weread_mp.extract import extract_link  # noqa: E402
from weread_mp.review import review_id_of, short_url_of  # noqa: E402


def resolve_review_id(row):
    """决定用哪个 reviewId 去请求内容页。

    优先用 articles.review_id（真实内部 ID），否则从 id 尾段还原。

    注意：id 尾段若是 sn 摘要哈希（24 位 hex），**无法**还原 reviewId，
    此时必须依赖 review_id 列。这种情况下若 review_id 也为空，则这条
    文章永久无法回补链接（当初入库时信息就已丢失）。
    """
    rid = (row.get("review_id") or "").strip()
    if rid:
        return rid, "stored"
    return review_id_of(row["id"], row["mp_id"]), "derived"


def repair_one(wr, row, use_light=True):
    """尝试为一条文章补出真实原文链接。

    返回 (url, method) ；都失败返回 (None, reason)。

    use_light=False 时跳过路径 A（review/single），只用内容页。
    """
    aid, mp_id, title = row["id"], row["mp_id"], row["title"]
    rid, _src = resolve_review_id(row)

    # 路径 A：review/single（轻量，直接给 doc_url）
    if rid and use_light:
        try:
            mp, reason = wr.review_single(rid)
        except Exception as e:
            mp, reason = None, f"异常 {str(e)[:30]}"
        if mp and mp.get("doc_url"):
            return mp["doc_url"].split("#rd")[0], "review/single"
        # err_-2003 = 文章已被删除/下架，后面两条路也救不回来，直接返回
        if reason == "err_-2003":
            return None, "文章已删除/下架(-2003)"

    # 路径 B：内容页 HTML
    if rid:
        try:
            html, reason = wr.content_detail(rid)
        except Exception as e:
            html, reason = "", f"异常 {str(e)[:30]}"
        if reason == "ok":
            link = extract_link(html, mp_id)
            if link:
                return link, "内容页"

    # 路径 C：短链推导 + 校验
    short = short_url_of(aid, mp_id)
    if short:
        ok, page_title = wr.verify_short_url(short, title)
        if ok:
            return short, "短链推导"
        return None, "短链已失效" if not page_title else "短链标题不符"

    return None, "无法推导"


def main():
    args = [a for a in sys.argv[1:] if a.startswith("MP_WXS_")]
    force_all = "--all" in sys.argv
    force = "--force" in sys.argv
    use_light = "--no-light" not in sys.argv

    if force_all and not args:
        if force:
            rows = query("SELECT a.id, a.mp_id, a.title, a.url, a.review_id "
                         "FROM articles a "
                         "ORDER BY (a.publish_time=0), a.publish_time DESC")
        else:
            rows = query(
                "SELECT a.id, a.mp_id, a.title, a.url, a.review_id FROM articles a "
                "WHERE a.url IS NULL OR a.url='' OR a.url LIKE '%/s/_%' "
                "OR a.url LIKE '%~%' "
                "ORDER BY (a.publish_time=0), a.publish_time DESC")
    else:
        where = "(a.url LIKE '%/s/_%' OR a.url LIKE '%~%' OR a.url IS NULL)"
        if args:
            where += f" AND a.mp_id IN ({','.join(repr(b) for b in args)})"
        rows = query(
            f"SELECT a.id, a.mp_id, a.title, a.url, a.review_id FROM articles a "
            f"WHERE {where} "
            "ORDER BY (a.publish_time=0), a.publish_time DESC LIMIT 600")

    print(f"待修复 {len(rows)} 篇"
          f"（{'含 review/single 快速路径' if use_light else '仅内容页'}）")
    if not rows:
        return 0

    wr = Weread()
    fixed = 0
    reasons = {}
    methods = {}
    for i, r in enumerate(rows, 1):
        aid, title = r["id"], r["title"]
        url, why = repair_one(wr, r, use_light=use_light)
        if url:
            execute("UPDATE articles SET url=? WHERE id=?", (url, aid))
            fixed += 1
            methods[why] = methods.get(why, 0) + 1
            if fixed <= 8 or fixed % 50 == 0:
                print(f"  ✅ [{i}/{len(rows)}] {title[:30]}\n     → {url[:96]}")
        else:
            reasons[why] = reasons.get(why, 0) + 1
            if reasons[why] <= 5:
                print(f"  ⚠️  {title[:34]} {why}")
        if i % 20 == 0:
            print(f"  … 进度 {i}/{len(rows)}，已修复 {fixed} 篇")
        time.sleep(INTERVAL_FIXLINK)

    print(f"\n完成：修复 {fixed} 篇")
    if methods:
        print("修复来源：" + "，".join(f"{k} {v} 篇" for k, v in methods.items()))
    if reasons:
        print("失败原因分布：")
        for k, v in sorted(reasons.items(), key=lambda x: -x[1]):
            print(f"  · {k}: {v} 篇")
    return 0


if __name__ == "__main__":
    sys.exit(main())
