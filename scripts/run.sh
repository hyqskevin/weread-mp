#!/bin/bash
# 解释器自举包装器：自动挑选一个装了 requests/pyyaml 的 Python 解释器。
#
# 背景：系统自带的 python3 环境可能不完整（缺 requests / pyyaml），
# 直接跑脚本会 ImportError。所以这里做一次候选探测，谁能用就用谁。
#
# 用法：
#   ./scripts/run.sh collect.py
#   ./scripts/run.sh fix_links.py --all
#   ./scripts/run.sh login.py
#
# 强制指定解释器：
#   PYTHON_BIN=/path/to/python3 ./scripts/run.sh collect.py
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

if [ $# -eq 0 ]; then
  echo "用法: $0 <脚本名> [参数...]" >&2
  echo "示例: $0 collect.py" >&2
  exit 2
fi

# 已显式指定就别探测了
if [ -n "${PYTHON_BIN:-}" ]; then
  if [ ! -x "$PYTHON_BIN" ]; then
    echo "❌ PYTHON_BIN 指向的解释器不可执行: $PYTHON_BIN" >&2
    exit 1
  fi
  cd "$REPO_ROOT"
  exec "$PYTHON_BIN" "$SCRIPT_DIR/$@"
fi

# 候选解释器，按优先级探测。仓库内的虚拟环境排最前。
CANDIDATES=(
  "$REPO_ROOT/.venv/bin/python3"
  "$REPO_ROOT/venv/bin/python3"
  "$(command -v python3 || true)"
  "/opt/homebrew/bin/python3"
  "/usr/local/bin/python3"
  "/usr/bin/python3"
)

PY=""
for c in "${CANDIDATES[@]}"; do
  [ -n "$c" ] && [ -x "$c" ] || continue
  if "$c" -c "import requests, yaml" >/dev/null 2>&1; then
    PY="$c"
    break
  fi
done

if [ -z "$PY" ]; then
  echo "❌ 未找到带 requests / pyyaml 的 Python 解释器。" >&2
  echo "   建议建个虚拟环境：" >&2
  echo "     python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  echo "   或手动指定：" >&2
  echo "     PYTHON_BIN=/path/to/python3 $0 $*" >&2
  exit 1
fi

cd "$REPO_ROOT"
exec "$PY" "$SCRIPT_DIR/$@"
