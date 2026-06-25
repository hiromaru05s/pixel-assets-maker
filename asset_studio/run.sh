#!/usr/bin/env bash
# Asset Studio — local launcher (macOS / Linux). Idempotent: safe to re-run.
set -euo pipefail
cd "$(dirname "$0")"

VENV=".venv"

# --- pick a Python with broad wheel availability ---------------------------
# Python 3.14 is so new that some deps lack prebuilt wheels and try to compile
# from source (needs Rust). Prefer a settled 3.11–3.13 if present; otherwise
# fall back to whatever python3 is, with a heads-up.
pick_python() {
  if [ -n "${PYTHON:-}" ]; then echo "$PYTHON"; return; fi
  for c in python3.13 python3.12 python3.11 python3.10; do
    if command -v "$c" >/dev/null 2>&1; then echo "$c"; return; fi
  done
  echo "python3"
}
PY="$(pick_python)"
PYVER="$("$PY" -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
echo "▶ 使用するPython: $PY ($PYVER)"
case "$PYVER" in
  3.14|3.15)
    echo "⚠ Python $PYVER は新しすぎて一部の依存がwheel未提供のことがあります。"
    echo "   失敗する場合は 3.12 か 3.13 を入れてください: brew install python@3.12"
    ;;
esac

# --- (re)create venv if missing, broken, or built with a different Python ---
need_create=1
if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  cur="$("$VENV/bin/python" -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
  [ "$cur" = "$PYVER" ] && need_create=0
fi
if [ "$need_create" = 1 ]; then
  echo "▶ venv を作成中（既存が壊れている/別Python版なら作り直します）…"
  rm -rf "$VENV"
  "$PY" -m venv "$VENV"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"

echo "▶ 依存をインストール中…"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
echo "▶ http://${HOST}:${PORT} で起動します（Ctrl+C で停止）"
exec python -m uvicorn backend.app:app --host "$HOST" --port "$PORT" --reload
