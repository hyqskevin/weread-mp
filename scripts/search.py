#!/usr/bin/env python3
"""搜索并订阅微信读书上的公众号。

⚠️ 2026-12 实测：搜索接口已失效。
    /api/store/search 不再返回公众号条目（只剩「电子书/书单/网络小说/待上架」
    四个分组），/web/search/global 也一直只有电子书。
    所以「按名称搜号」这条路目前走不通，搜索结果会是空的。

仍然可用的能力：
- `--list`：列出书架里已订阅的公众号（/web/shelf/sync）
- `--sub <MP_WXS_xxx>`：已知 bookId 时直接加书架（POST /mp/shelf/addToShelf）
- `--biz <__biz>`：由微信文章链接里的 __biz 反查 bookId 并订阅

怎么拿到 bookId：
1. 在微信里打开该号任意一篇文章 → 复制链接，形如
   https://mp.weixin.qq.com/s?__biz=MTIzNDU2Nzg5&mid=...&sn=...
   其中 __biz=MTIzNDU2Nzg5 就是。bookId = "MP_WXS_" + base64decode(__biz)。
2. 或者在微信读书 App / 网页版把号加进书架，再用 sync.py 同步（推荐）。

实测结论：
- 订阅走 POST /mp/shelf/addToShelf，body {"bookIds": ["MP_WXS_xxx"]}，
  返回 {"status":200,"succ":1,"errCode":0} 即成功。
  注意：shelf/sync 有缓存，刚订阅完立刻查可能看不到，等 2 秒再查。
- 微信读书没有退订接口（前端只有 addToShelf），订阅后想撤回只能
  由用户在 App 内手动移除。

用法：
    ./scripts/run.sh search.py --list                      # 列出已订阅
    ./scripts/run.sh search.py --biz MTIzNDU2Nzg5      # 由 __biz 反查
    ./scripts/run.sh search.py --sub MP_WXS_1234567890     # 直接加书架
    ./scripts/run.sh search.py "公众号名"                    # 搜索（当前失效）
"""
import argparse
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.client import BASE, Weread, hdrs  # noqa: E402
from weread_mp.config import SEARCH_COUNT  # noqa: E402
from weread_mp.db import init_db, upsert_feed  # noqa: E402
from weread_mp.extract import extract_link  # noqa: E402


def search_mps(wr, keyword, count=SEARCH_COUNT):
    """搜索公众号。递归遍历响应，收集所有 MP_WXS_* 条目。"""
    r = wr._get("/api/store/search",
                {"keyword": keyword, "maxIdx": 0, "count": count})
    try:
        data = r.json()
    except Exception:
        return {}

    found = {}

    def walk(node):
        if isinstance(node, dict):
            bi = node.get("bookInfo")
            if isinstance(bi, dict):
                bid = str(bi.get("bookId", ""))
                if bid.startswith("MP_WXS_"):
                    found[bid] = {
                        "bookId": bid,
                        "title": bi.get("title", ""),
                        "author": bi.get("author", ""),
                        "intro": (bi.get("intro") or "")[:200],
                        "cover": bi.get("cover", ""),
                    }
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return found


def peek_latest(wr, book_id):
    """取该公众号最新一篇的标题、时间、原文链接。"""
    try:
        cov = wr.cover(book_id)
    except Exception:
        return None
    if not cov:
        return None
    out = {"title": cov.get("title", ""), "name": cov.get("name", ""),
           "date": None, "link": ""}
    try:
        html = wr.content(cov["reviewId"])
        if html:
            import re
            m = re.search(r"(?:publishTime|publish_time|createTime)\D{0,10}(\d{10})",
                          html)
            if m:
                out["date"] = int(m.group(1))
            out["link"] = extract_link(html, book_id)
    except Exception:
        pass
    return out


def subscribe(wr, book_ids):
    """加入微信读书书架。返回 (成功列表, 失败列表)。"""
    ok, fail = [], []
    for bid in book_ids:
        try:
            r = requests.post(BASE + "/mp/shelf/addToShelf",
                              json={"bookIds": [bid]},
                              headers=hdrs(wr.cookies), timeout=20)
            j = r.json()
            if j.get("succ") == 1 or j.get("errCode") == 0:
                ok.append(bid)
            else:
                fail.append((bid, r.text[:80]))
        except Exception as e:
            fail.append((bid, str(e)[:80]))
        time.sleep(0.4)
    return ok, fail


def cmd_search(wr, keywords, do_subscribe):
    subscribed = set()
    r = requests.get(BASE + "/web/shelf/sync",
                     params={"userVid": "", "synckey": 0},
                     headers=hdrs(wr.cookies), timeout=20)
    for b in (r.json().get("books") or []):
        subscribed.add(str(b.get("bookId", "")))

    picks = {}
    for kw in keywords:
        for bid, info in search_mps(wr, kw).items():
            picks.setdefault(bid, info)
        time.sleep(0.3)

    new = {b: i for b, i in picks.items() if b not in subscribed}
    print(f"搜索 {len(keywords)} 个关键词，命中 {len(picks)} 个公众号，"
          f"其中 {len(new)} 个未订阅\n")

    rows = []
    for bid, info in new.items():
        rows.append((bid, info, peek_latest(wr, bid) or {}))
        time.sleep(0.3)

    for bid, info, latest in rows:
        mark = "已订阅" if bid in subscribed else "可订阅"
        print(f"[{mark}] {info['title']}  ({bid})")
        print(f"    最新: {(latest.get('title') or '')[:56]}")
        if latest.get("date"):
            d = time.strftime("%Y-%m-%d", time.localtime(latest["date"]))
            print(f"    时间: {d}")
        if info.get("intro"):
            print(f"    简介: {info['intro'][:100]}")
        if latest.get("link"):
            print(f"    链接: {latest['link'][:120]}")
        print()

    if do_subscribe and new:
        ids = list(new.keys())
        print("⚠️  注意：微信读书没有退订接口，订阅后只能由用户在 App 内手动移除。")
        ans = input(f"确认订阅以上 {len(ids)} 个公众号？输入 yes 继续: ").strip().lower()
        if ans != "yes":
            print("已取消订阅。")
            return 0
        ok, fail = subscribe(wr, ids)
        print(f"订阅完成：成功 {len(ok)}，失败 {len(fail)}")
        for bid, err in fail:
            print(f"  ❌ {bid}: {err}")
        for bid in ok:
            info = picks.get(bid, {})
            upsert_feed(bid, info.get("title", bid), info.get("cover", ""),
                        info.get("intro", ""), info.get("author", ""))
        if ok:
            print(f"已同步进本地 feeds：{len(ok)} 个")
    return 0


def cmd_biz(wr, biz_list, do_subscribe):
    """由 __biz 反查 bookId，可选加书架。"""
    import base64
    rows = []
    for biz in biz_list:
        biz = biz.strip()
        try:
            bid = "MP_WXS_" + base64.b64decode(biz).decode()
        except Exception:
            print(f"  ✗ {biz}  不是合法的 __biz（base64 解码失败）")
            continue
        cov = None
        try:
            cov = wr.cover(bid)
        except Exception:
            pass
        if not cov:
            print(f"  ✗ {biz} → {bid}  书架/接口里查不到这个号")
            continue
        name = cov.get("name", "")
        print(f"  → {biz} = {bid}  「{name}」")
        print(f"     最新: {(cov.get('title') or '')[:56]}")
        rows.append((bid, name, cov))

    if do_subscribe and rows:
        ids = [r[0] for r in rows]
        print("\n⚠️  注意：微信读书没有退订接口，订阅后只能由用户在 App 内手动移除。")
        ans = input(f"确认订阅以上 {len(ids)} 个公众号？输入 yes 继续: ").strip().lower()
        if ans != "yes":
            print("已取消订阅。")
            return 0
        ok, fail = subscribe(wr, ids)
        print(f"订阅完成：成功 {len(ok)}，失败 {len(fail)}")
        for bid, err in fail:
            print(f"  ❌ {bid}: {err}")
        for bid, name, _cov in rows:
            if bid in ok:
                upsert_feed(bid, name or bid)
        if ok:
            print(f"已同步进本地 feeds：{len(ok)} 个")
            print("提示：把名称写进 config.yaml 的 subscriptions，再跑 sync.py 归入标签")
    return 0


def cmd_list(wr):
    books = wr.shelf_mps()
    print(f"已订阅公众号 {len(books)} 个：")
    for b in books:
        print(f"  {b.get('bookId'):22s} {b.get('title')}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="搜索/订阅公众号")
    ap.add_argument("keywords", nargs="*", help="公众号名关键词（搜索接口当前已失效）")
    ap.add_argument("--sub", action="store_true", help="找到后直接订阅（需输入 yes 确认）")
    ap.add_argument("--list", action="store_true", help="列出已订阅公众号")
    ap.add_argument("--biz", nargs="*", metavar="__biz",
                    help="由微信文章链接里的 __biz 反查 bookId")
    args = ap.parse_args()

    init_db()
    wr = Weread()
    if args.list:
        return cmd_list(wr)
    if args.biz:
        return cmd_biz(wr, args.biz, args.sub)
    if not args.keywords:
        ap.print_help()
        return 1
    print("⚠️  按名称搜索的接口已失效（/api/store/search 不再返回公众号）。")
    print("   改用：--list 看书架、--biz 由 __biz 反查，或直接传 MP_WXS_xxx。")
    return cmd_search(wr, args.keywords, args.sub)


if __name__ == "__main__":
    sys.exit(main())
