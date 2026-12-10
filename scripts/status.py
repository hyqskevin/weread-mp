#!/usr/bin/env python3
"""状态检查：配置、数据库、登录态、订阅量、标签、各标签最近更新时间。

用法：
    ./scripts/run.sh status.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import config as C  # noqa: E402
from weread_mp.client import cookie_dict, read_lic, verify  # noqa: E402
from weread_mp.db import init_db, query, tag_feed_ids, tag_names  # noqa: E402


def main():
    init_db()
    s = C.summary()
    print("=" * 62)
    print("weread-mp · 状态检查")
    print("=" * 62)
    print(f"配置文件 : {s['config']}")
    print(f"数据根   : {s['home']}")
    print(f"数据库   : {s['database']} "
          f"{'✅ 存在' if os.path.exists(s['database']) else '❌ 不存在'}")
    print(f"凭据文件 : {s['credentials']} "
          f"{'✅ 存在' if os.path.exists(s['credentials']) else '❌ 不存在'}")

    lic = read_lic()
    cookies = cookie_dict((lic.get("weread_data") or {}).get("cookie", ""))
    has_rt = bool(cookies.get("wr_rt"))
    print(f"\nwr_rt 凭据 : {'✅ 已获取' if has_rt else '❌ 缺失（需 ./scripts/run.sh login.py 扫码）'}")
    if has_rt:
        print(f"登录态验证 : {'✅ 有效' if verify(cookies) else '⚠️  已过期（采集脚本会自动续期）'}")

    feeds = query("SELECT COUNT(*) c FROM feeds")[0]["c"]
    arts = query("SELECT COUNT(*) c FROM articles")[0]["c"]
    print(f"\n订阅公众号 : {feeds} 个")
    print(f"已采集文章 : {arts} 篇")

    names = tag_names()
    if names:
        print("\n标签与最近更新：")
        for n in names:
            ids = tag_feed_ids(n)
            if not ids:
                print(f"  [{n}] 0 个公众号")
                continue
            ph = ",".join("?" * len(ids))
            r = query(
                f"SELECT MAX(a.publish_time) t, COUNT(*) c FROM articles a "
                f"WHERE a.mp_id IN ({ph})", ids)[0]
            last = time.strftime("%Y-%m-%d %H:%M",
                                 time.localtime(r["t"])) if r["t"] else "无"
            print(f"  [{n}] {len(ids)} 个公众号 ｜ {r['c']} 篇 ｜ 最近 {last}")
    else:
        print("\n⚠️  还没有任何标签。")
        print("   在 config.yaml 的 subscriptions 里配好订阅列表，"
              "再跑 ./scripts/run.sh sync.py")

    # yaml 里配了但库里没有的标签
    missing = [t for t in s["tags"] if t not in names]
    if missing:
        print(f"\n⚠️  config.yaml 里有 {len(missing)} 个标签还没同步进库："
              f"{', '.join(missing)}")
        print("   跑 ./scripts/run.sh sync.py 同步")

    if s["profiles"]:
        print(f"\n专题流水线 : {', '.join(s['profiles'])}")
    print("=" * 62)
    return 0


if __name__ == "__main__":
    sys.exit(main())
