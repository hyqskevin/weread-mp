#!/usr/bin/env python3
"""公众号分类标签管理（直接改库，不走 config.yaml）。

推荐用 config.yaml + sync.py 管理订阅列表；本脚本用于临时调整。

mps_id 存 JSON：[{"id": "MP_WXS_xxx"}, ...]

用法：
    ./scripts/run.sh tags.py show                    # 列出所有标签及成员
    ./scripts/run.sh tags.py set "人文" 公众号A 公众号B   # 创建/覆盖标签
    ./scripts/run.sh tags.py add "AI" 公众号C          # 追加成员
    ./scripts/run.sh tags.py rm "AI"                 # 删除标签

注意：这里的改动会被下一次 sync.py 覆盖（sync 以 config.yaml 为准）。
"""
import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weread_mp.db import execute, init_db, query  # noqa: E402


def find_feed(name):
    """按名称模糊匹配公众号，返回 (id, mp_name) 或 None。"""
    rows = query("SELECT id, mp_name FROM feeds WHERE mp_name LIKE ?",
                 (f"%{name}%",))
    if not rows:
        return None
    exact = [r for r in rows if r["mp_name"] == name]
    return (exact or rows)[0]


def resolve_names(names):
    """名称列表 → feed id 列表，打印未匹配项。"""
    ids, missing = [], []
    for n in names:
        f = find_feed(n)
        if f:
            ids.append(f["id"])
            print(f"  + {f['mp_name']} ({f['id']})")
        else:
            missing.append(n)
            print(f"  ? 未找到公众号: {n}")
    return ids, missing


def set_tag(name, members, append=False):
    exist = query("SELECT id, mps_id FROM tags WHERE name=?", (name,))
    ids, _ = resolve_names(members)
    now = int(time.time())

    if append and exist:
        old = json.loads(exist[0]["mps_id"] or "[]")
        have = {m["id"] for m in old}
        merged = old + [{"id": i} for i in ids if i not in have]
        execute("UPDATE tags SET mps_id=?, updated_at=? WHERE id=?",
                (json.dumps(merged, ensure_ascii=False), now, exist[0]["id"]))
        tag_id = exist[0]["id"]
    elif exist:
        tag_id = exist[0]["id"]
        execute("UPDATE tags SET mps_id=?, updated_at=? WHERE id=?",
                (json.dumps([{"id": i} for i in ids], ensure_ascii=False),
                 now, tag_id))
    else:
        tag_id = str(uuid.uuid4())
        execute(
            "INSERT INTO tags (id, name, cover, intro, status, mps_id, "
            "sync_time, update_time, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tag_id, name, "", f"{name}分类", 1,
             json.dumps([{"id": i} for i in ids], ensure_ascii=False),
             now, now, now, now))
    return tag_id


def show():
    for t in query("SELECT id, name, mps_id, intro FROM tags ORDER BY name"):
        try:
            mps = json.loads(t["mps_id"] or "[]")
            names = []
            for m in mps:
                r = query("SELECT mp_name FROM feeds WHERE id=?", (m["id"],))
                names.append(r[0]["mp_name"] if r else m["id"])
        except Exception:
            names = ["<解析失败>"]
        print(f"[{t['name']}] {len(names)} 个")
        for n in names:
            print(f"    - {n}")


def main():
    args = sys.argv[1:]
    init_db()
    if not args or args[0] == "show":
        show()
        return 0
    cmd = args[0]
    if cmd == "rm" and len(args) >= 2:
        execute("DELETE FROM tags WHERE name=?", (args[1],))
        print(f"已删除标签: {args[1]}")
        return 0
    if cmd in ("set", "add") and len(args) >= 3:
        set_tag(args[1], args[2:], append=(cmd == "add"))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
