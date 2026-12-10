#!/usr/bin/env python3
"""把 config.yaml 的 subscriptions 同步进本地库（feeds + tags）。

订阅列表的唯一来源是 config.yaml 的 subscriptions 段：

    subscriptions:
      科技:
        - 某某科技媒体
        - MP_WXS_1234567890      # 直接给 ID，跳过名称解析
      人文:
        - 某某读书

本脚本做两件事：
  1. 名称 → bookId：从你的微信读书书架里按名称匹配（见下方「名称解析」）
  2. 写库：feeds 表记订阅关系，tags 表记标签分组（覆盖式，与 yaml 保持一致）

## 名称解析

⚠️ 2026-12 实测：`/api/store/search` 已不再返回公众号条目（只剩电子书/书单/
网络小说分组），`/web/mp/articles` 也对所有号返回 errCode=-2041。
所以名称解析改走**书架**：

    GET /web/shelf/sync?userVid=&synckey=0  →  books[] 里 bookId 以 MP_WXS_ 开头的

这意味着：**要同步的公众号必须已经在你的微信读书书架里**。
先在 App / 网页版把它们加进书架，再跑本脚本。
书架里没有的名字会报错，并提示你用 `search.py --sub`（书架外加号）或
直接写 MP_WXS_xxx。

`__biz` 反查仍是有效的兜底：bookId = "MP_WXS_" + base64decode(__biz)，
__biz 取自该号任意一篇微信文章的 mp.weixin.qq.com 链接。

**不会**自动把公众号加进微信读书书架 —— 那是 search.py --sub 的活。
加书架是外部副作用且微信读书没有退订接口，所以这里只做本地同步。

用法：
    ./scripts/run.sh sync.py                 # 同步全部标签
    ./scripts/run.sh sync.py --tag 人文       # 只同步一个标签
    ./scripts/run.sh sync.py --dry-run        # 只解析打印，不写库
    ./scripts/run.sh sync.py --prune          # 同步后删掉库里已不在 yaml 的号
"""
import argparse
import base64
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.client import Weread  # noqa: E402
from weread_mp.config import SUBSCRIPTIONS  # noqa: E402
from weread_mp.db import execute, init_db, query, upsert_feed  # noqa: E402

MP_PREFIX = "MP_WXS_"


def is_book_id(s):
    return isinstance(s, str) and s.startswith(MP_PREFIX) and s[len(MP_PREFIX):].isdigit()


def is_biz(s):
    """看起来像 base64 编码的 __biz。"""
    if not isinstance(s, str) or len(s) < 12:
        return False
    try:
        dec = base64.b64decode(s, validate=True).decode()
    except Exception:
        return False
    return dec.isdigit() and len(dec) >= 8


def biz_to_book_id(biz):
    """__biz(base64) → MP_WXS_{fakeid}。"""
    return MP_PREFIX + base64.b64decode(biz).decode()


def shelf_index(wr):
    """拉书架，返回 {名称: (bookId, info)} 与 {bookId: 名称}。"""
    mps = wr.shelf_mps()
    by_name, by_id = {}, {}
    for b in mps:
        bid = str(b.get("bookId", ""))
        name = (b.get("title") or "").strip()
        if not bid.startswith(MP_PREFIX):
            continue
        info = {"title": name, "author": b.get("author", "") or "",
                "intro": (b.get("intro") or "")[:200],
                "cover": b.get("cover", "") or ""}
        by_id[bid] = info
        if name:
            by_name.setdefault(name, (bid, info))
    return by_name, by_id


def resolve_name(name, by_name):
    """书架里按名称匹配 → (bookId, info, note) 或 (None, None, 原因)。"""
    if name in by_name:
        return by_name[name][0], by_name[name][1], ""

    cands = [(b, i) for n, (b, i) in by_name.items()
             if name in n or n in name]
    if cands:
        cands.sort(key=lambda x: abs(len(x[1]["title"]) - len(name)))
        bid, info = cands[0]
        return bid, info, f"模糊匹配到「{info['title']}」，建议核对"

    return None, None, "书架里没有这个号"


def resolve_all(wr, names, verbose=True):
    """批量解析，返回 (resolved, missing)。resolved: [(name, bookId, info, note)]"""
    by_name, by_id = shelf_index(wr)
    resolved, missing = [], []
    for n in names:
        n = (n or "").strip()
        if not n:
            continue
        if is_book_id(n):
            resolved.append((n, n, by_id.get(n, {"title": "", "author": "",
                                                 "intro": "", "cover": ""}), ""))
            if verbose:
                tag = "" if n in by_id else "  ⚠️ 不在书架里，采集可能失败"
                print(f"  = {n}  (直接指定 ID){tag}")
            continue
        if is_biz(n):
            bid = biz_to_book_id(n)
            resolved.append((n, bid, by_id.get(bid, {"title": "", "author": "",
                                                     "intro": "", "cover": ""}), ""))
            if verbose:
                print(f"  = {n} → {bid}  (__biz 反查)")
            continue
        bid, info, note = resolve_name(n, by_name)
        if bid:
            resolved.append((n, bid, info, note))
            if verbose:
                mark = "≈" if note else "→"
                print(f"  {mark} {n} → {info['title']} ({bid})"
                      + (f"  ⚠️ {note}" if note else ""))
        else:
            missing.append((n, note))
            if verbose:
                print(f"  ✗ {n}  ({note})")
    return resolved, missing


def write_feeds(resolved):
    """写 feeds 表（幂等 upsert）。"""
    for name, bid, info, _note in resolved:
        upsert_feed(bid, info.get("title") or name,
                    info.get("cover", ""), info.get("intro", ""),
                    info.get("author", ""))


def write_tag(tag, book_ids):
    """覆盖写 tags 表（与 yaml 保持一致）。"""
    import json
    import uuid
    now = int(time.time())
    payload = json.dumps([{"id": b} for b in book_ids], ensure_ascii=False)
    exist = query("SELECT id FROM tags WHERE name=?", (tag,))
    if exist:
        execute("UPDATE tags SET mps_id=?, sync_time=?, update_time=?, "
                "updated_at=? WHERE id=?",
                (payload, now, now, now, exist[0]["id"]))
    else:
        execute(
            "INSERT INTO tags (id, name, cover, intro, status, mps_id, "
            "sync_time, update_time, created_at, updated_at) "
            "VALUES (?,?,?,?,1,?,?,?,?,?)",
            (str(uuid.uuid4()), tag, "", f"{tag}分类", payload,
             now, now, now, now))


def prune_orphans(keep_ids):
    """删掉库里已不在 yaml 的订阅号（连带它的文章）。"""
    have = {r["id"] for r in query("SELECT id FROM feeds")}
    drop = have - set(keep_ids)
    if not drop:
        print("\n[prune] 库里没有多余的订阅号")
        return 0
    print(f"\n[prune] 将删除 {len(drop)} 个不在 config.yaml 里的号：")
    for d in sorted(drop):
        r = query("SELECT mp_name FROM feeds WHERE id=?", (d,))
        n = query("SELECT COUNT(*) c FROM articles WHERE mp_id=?", (d,))
        print(f"  - {r[0]['mp_name'] if r else d} ({d})，{n[0]['c']} 篇文章")
    ans = input("确认删除？输入 yes 继续: ").strip().lower()
    if ans != "yes":
        print("已取消。")
        return 0
    for d in drop:
        execute("DELETE FROM articles WHERE mp_id=?", (d,))
        execute("DELETE FROM feeds WHERE id=?", (d,))
    print(f"[prune] 已删除 {len(drop)} 个号及其文章")
    return len(drop)


def main():
    ap = argparse.ArgumentParser(description="config.yaml 订阅列表 → 本地库")
    ap.add_argument("--tag", default="", help="只同步指定标签")
    ap.add_argument("--dry-run", action="store_true", help="只解析打印，不写库")
    ap.add_argument("--prune", action="store_true",
                    help="同步后删除库里已不在 yaml 的号（需输入 yes 确认）")
    args = ap.parse_args()

    if not SUBSCRIPTIONS:
        print("❌ config.yaml 的 subscriptions 是空的。")
        print("   复制 config.example.yaml 为 config.yaml，填好 subscriptions 再跑。")
        print(f"   配置文件：{os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config.yaml')}")
        return 1

    tags = {args.tag: SUBSCRIPTIONS[args.tag]} if args.tag else dict(SUBSCRIPTIONS)
    if args.tag and args.tag not in SUBSCRIPTIONS:
        print(f"❌ config.yaml 里没有标签「{args.tag}」，可选：{', '.join(sorted(SUBSCRIPTIONS))}")
        return 1

    init_db()
    # 名称解析要读书架，dry-run 也需要登录态
    wr = Weread()
    by_name, by_id = shelf_index(wr)
    print(f"书架内公众号：{len(by_id)} 个\n")

    all_ids, all_missing = [], []
    for tag, names in tags.items():
        print(f"=== 标签「{tag}」({len(names)} 个) ===")
        resolved, missing = resolve_all(wr, names)
        all_missing.extend((tag, n, why) for n, why in missing)
        ids = [bid for _n, bid, _i, _note in resolved]
        all_ids.extend(ids)
        if not args.dry_run:
            write_feeds(resolved)
            write_tag(tag, ids)
            print(f"  ✅ 已写入 {len(ids)} 个号")
        else:
            print(f"  (dry-run) 将写入 {len(ids)} 个号")

    if all_missing:
        print(f"\n⚠️  {len(all_missing)} 个名称解析失败：")
        for tag, n, why in all_missing:
            print(f"  [{tag}] {n} —— {why}")
        print("   这些号还不在你的微信读书书架里。处理办法：")
        print("     1. 在微信读书 App / 网页版把它们加进书架，再重跑 sync.py")
        print("     2. 或在 config.yaml 里直接写 MP_WXS_xxx / __biz 值")

    if args.prune and not args.dry_run:
        prune_orphans(all_ids)
    elif args.prune:
        print("\n(dry-run 模式跳过 prune)")

    print(f"\n完成：{len(all_ids)} 个号已同步，{len(all_missing)} 个待处理")
    return 1 if all_missing else 0


if __name__ == "__main__":
    sys.exit(main())
