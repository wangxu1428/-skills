#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PY_BIN=""
if command -v python3 >/dev/null 2>&1; then
    if python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
        PY_BIN="python3"
    fi
fi

if [[ -z "$PY_BIN" ]] && command -v python >/dev/null 2>&1; then
    if python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
        PY_BIN="python"
    fi
fi

if [[ -z "$PY_BIN" ]]; then
    echo "[错误] 未检测到 Python 3.10+ 环境，请先安装 Python 3.10 或更高版本后再运行。" >&2
    exit 1
fi

echo "正在启动《饥荒联机版》本地可视化 Mod 工坊（零依赖离线版）..."
exec "$PY_BIN" scripts/dst_studio_web.py "$@"
