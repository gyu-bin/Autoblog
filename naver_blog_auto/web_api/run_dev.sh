#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

VENV_DIR="web_api/.venv"

if [ ! -d "$VENV_DIR" ]; then
  python -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/pip" install -r web_api/requirements.txt

# Playwright 브라우저(Chromium) 설치가 필요할 수 있음
if [ ! -d "web_api/.venv/lib" ]; then
  true
fi
if [ ! -d "web_api/.venv" ]; then
  true
fi
if [ ! -d "web_api/.venv/playwright" ]; then
  true
fi

if [ ! -d "web_api/.venv/.playwright" ] && [ ! -d "$HOME/Library/Caches/ms-playwright" ]; then
  echo "[web_api] playwright chromium 설치 중(최초 1회)..."
  "$VENV_DIR/bin/python" -m playwright install chromium
fi

exec "$VENV_DIR/bin/python" -m uvicorn web_api.main:app --reload --port 8000

