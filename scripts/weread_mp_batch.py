#!/usr/bin/env python3
"""批量定位公众号：store/search + __biz 反查双路径。

用法：
    ./scripts/run.sh weread_mp_batch.py 关键词1 关键词2 ...   # 只查不订阅
    ./scripts/run.sh weread_mp_batch.py --sub 关键词1 ...  # 查完交互确认后订阅

定位优先级：
  1. store/search 直接搜到 → 立即用（但要核对 name 与目标一致）
  2. store/search 搜不到 → WebSearch 找该号文章链接取 __biz → base64decode 反查

反查公式：bookId = "MP_WXS_" + base64decode(__biz)
"""
import argparse
import base64
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from weread_mp.client import BASE, Weread, hdrs  # noqa: E402
from weread_mp.db import execute, query  # noqa: E402
from weread_mp.extract import extract_link  # noqa: E402

import requests  # noqa: E402

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def search_store(wr, keyword):
    """store/search 搜索，返回 {bookId: info}。"""
    try:
        r = wr._get("/api/store/search",
                    {"keyword": keyword, "maxIdx": 0, "count": 20})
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
                    found[bid] = {"title": bi.get("title", ""),
                                  "author": bi.get("author", ""),
                                  "intro": (bi.get("intro") or "")[:200]}
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return found


def cover_info(wr, book_id):
    """取最新文章标题与发布时间。"""
    try:
        c = wr.cover(book_id)
    except Exception:
        return None
    if not c:
        return None
    out = {"title": c.get("title", ""), "name": c.get("name", ""),
           "date": None, "link": ""}
    try:
        html = wr.content(c["reviewId"])
        if html:
            m = re.search(r"(?:publishTime|publish_time|createTime)\D{0,10}(\d{10})", html)
            if m:
                out["date"] = int(m.group(1))
            out["link"] = extract_link(html, book_id)
    except Exception:
        pass
    return out


def biz_to_bid(biz_b64):
    """__biz → MP_WXS_ bookId。"""
    try:
        return "MP_WXS_" + base64.b64decode(biz_b64).decode()
    except Exception:
        return None


def find_biz_on_page(url, keyword):
    """从网页里找 __biz 参数（该页面若含目标号文章）。"""
    try:
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
        r = s.get(url, timeout=25)
        if r.status_code != 200:
            return []
        return list(dict.fromkeys(re.findall(r"__biz=([A-Za-z0-9+/=]{12,})", r.text)))
    except Exception:
        return []


def sync_feeds(name, book_id):
    have = {r["id"] for r in query("SELECT id FROM feeds")}
    if book_id in have:
        return False
    fake = book_id.replace("MP_WXS_", "")
    faker = base64.b64encode(fake.encode()).decode()
    now = int(time.time())
    execute(
        "INSERT OR IGNORE INTO feeds (id, mp_name, mp_cover, faker_id, status, "
        "sync_time, update_time, created_at, updated_at) VALUES (?,?,?,?,1,?,?,?,?)",
        (book_id, name, "", faker, now, now, now, now))
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("keywords", nargs="+")
    ap.add_argument("--sub", action="store_true", help="定位后订阅（需输入 yes 确认）")
    ap.add_argument("--out", default="", help="解析结果落盘路径（默认只打印）")
    args = ap.parse_args()

    wr = Weread()
    shelf = set()
    try:
        r = requests.get(BASE + "/web/shelf/sync", params={"userVid": "", "synckey": 0},
                         headers=hdrs(wr.cookies), timeout=20)
        shelf = {str(b.get("bookId", "")) for b in (r.json().get("books") or [])}
    except Exception:
        pass

    results = {}
    unresolved = []
    for kw in args.keywords:
        hits = search_store(wr, kw)
        # 优先取 title 与关键词最接近的
        best, best_score = None, -1
        for bid, info in hits.items():
            t = info.get("title", "")
            score = 2 if t == kw else (1 if kw in t or t in kw else 0)
            if score > best_score:
                best, best_score = (bid, info), score
        if best:
            bid, info = best
            ck = cover_info(wr, bid)
            results[kw] = {"bid": bid, "title": info.get("title", ""),
                           "name": (ck or {}).get("name", ""),
                           "date": (ck or {}).get("date"),
                           "link": (ck or {}).get("link", ""),
                           "via": "store"}
            print(f"✅ [{kw}] {info.get('title')} ({bid}) "
                  f"name={(ck or {}).get('name','')}")
        else:
            unresolved.append(kw)
            print(f"❌ [{kw}] store/search 未命中")
        time.sleep(0.9)

    print("\n=== 需要用 __biz 反查的 ===")
    for kw in unresolved:
        print(f"  {kw}")

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        json.dump(results, open(args.out, "w"), ensure_ascii=False, indent=1)
        print(f"\n解析结果已写入 {args.out}")

    if args.sub:
        todo = {k: v for k, v in results.items() if v["bid"] not in shelf}
        if not todo:
            print("\n全部已订阅，无需操作。")
            return 0
        print(f"\n待订阅 {len(todo)} 个：")
        for k, v in todo.items():
            print(f"  {k} → {v['name'] or v['title']} ({v['bid']})")
        ans = input("输入 yes 确认订阅（微信读书无退订接口）: ").strip().lower()
        if ans != "yes":
            print("已取消。")
            return 0
        ids = [v["bid"] for v in todo.values()]
        r = requests.post(BASE + "/mp/shelf/addToShelf", json={"bookIds": ids},
                          headers=hdrs(wr.cookies), timeout=25)
        print("订阅:", r.text[:80])
        time.sleep(2)
        for k, v in todo.items():
            if sync_feeds(k, v["bid"]):
                print(f"  + feeds: {k} → {v['name'] or v['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
