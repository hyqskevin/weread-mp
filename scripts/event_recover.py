#!/usr/bin/env python3
"""用人工补录数据填充「微信读书内容页返回空壳」的文章。

有些文章微信读书 /web/mp/content 只返回空壳（无正文、无图片、无 msg_link），
无法自动抓取。这类文章需要人工从官方镜像渠道（官网转载、镜像站等）核实后
补录正文与链接。补录数据放在 profile 指定的 JSON 文件里，**不入库**。

补录文件格式（标题 → 字段）：

    {
      "文章标题": {
        "text": "正文全文",
        "url": "https://example.com/article/123",
        "link_type": "官网镜像",
        "source_ref": "https://example.com/article/123"
      }
    }

用法：
    ./scripts/run.sh event_recover.py library
    ./scripts/run.sh event_recover.py library --src /tmp/raw.json --dst /tmp/final.json
    ./scripts/run.sh event_recover.py library --show-missing   # 列出还没抓到的文章
默认：<workdir>/<profile>_raw.json → <workdir>/<profile>_raw_recovered.json

也可以把补录数据写在 profile 的 recovered_inline 里（小量时省一个文件）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp import lecture as L  # noqa: E402
from weread_mp.config import WORK_DIR, _p, ensure_dirs  # noqa: E402


def load_recovered(p):
    """从 profile 读补录数据：recovered_inline 优先，再 recovered_file。"""
    data = {}
    inline = p.get("recovered_inline")
    if isinstance(inline, dict):
        data.update(inline)
    path = (p.get("recovered_file") or "").strip()
    if path:
        full = _p(path)
        if os.path.isfile(full):
            try:
                data.update(json.load(open(full, encoding="utf-8")))
            except Exception as e:
                print(f"⚠️  读取 {full} 失败：{str(e)[:80]}")
        else:
            print(f"ℹ️  补录文件不存在：{full}（跳过）")
    return data


def main():
    ap = argparse.ArgumentParser(description="应用人工补录数据")
    ap.add_argument("profile", help="config.yaml profiles 里的名字")
    ap.add_argument("--src", default="")
    ap.add_argument("--dst", default="")
    ap.add_argument("--show-missing", action="store_true",
                    help="只列出尚未抓到正文、且没有补录数据的文章标题")
    args = ap.parse_args()

    p = L.load_profile(args.profile)
    ensure_dirs()
    src = args.src or os.path.join(WORK_DIR, f"{args.profile}_raw.json")
    dst = args.dst or os.path.join(WORK_DIR, f"{args.profile}_raw_recovered.json")
    if not os.path.exists(src):
        print(f"❌ 找不到 {src}，先跑 event_fetch.py {args.profile}")
        return 1

    data = json.load(open(src, encoding="utf-8"))
    recovered = load_recovered(p)

    if args.show_missing:
        missing = [r for r in data
                   if not r.get("text") and (r.get("title") or "").strip() not in recovered]
        print(f"未抓到正文且无补录：{len(missing)} 篇\n")
        for r in missing:
            print(f"  - {(r.get('title') or '').strip()}")
        if missing:
            print(f"\n把这些标题写进 {p.get('recovered_file') or 'profile.recovered_inline'}"
                  f"（格式见本脚本 docstring）")
        return 0

    hit = 0
    for rec in data:
        t = (rec.get("title") or "").strip()
        r = recovered.get(t)
        if not r:
            continue
        rec["text"] = r.get("text", "")
        if r.get("url"):
            rec["url"] = r["url"]
            rec["link_type"] = r.get("link_type", "")
        rec["source"] = "manual_recovered"
        rec["source_ref"] = r.get("source_ref", "")
        rec["note"] = "微信读书内容页返回空壳，正文由人工从镜像渠道补录"
        hit += 1

    with open(dst, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    unused = [t for t in recovered if t not in {(r.get("title") or "").strip() for r in data}]
    print(f"→ {dst}  (补录 {hit} 篇)")
    if unused:
        print(f"ℹ️  补录数据里有 {len(unused)} 条标题在本次抓取结果中不存在：")
        for t in unused[:10]:
            print(f"    {t}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
