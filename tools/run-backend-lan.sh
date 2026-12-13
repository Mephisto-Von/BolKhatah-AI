#!/usr/bin/env bash
# Starts the BolKhata API so a phone on the same Wi-Fi can reach it.
#
# It listens on all interfaces (0.0.0.0) and uses the uv-managed Python, because
# this PC already has a Windows Firewall "Allow" rule for that python.exe on the
# Private profile. The project venv runs on the Microsoft Store Python, which has
# no such rule, so phones stay blocked.
#
# Usage: bash tools/run-backend-lan.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../backend"
# Not "PORT": some shells export PORT for other tools, which would move the API.
PORT="${BOLKHATA_PORT:-8000}"

APPDATA_UNIX="$(cygpath -u "${APPDATA:-$HOME/AppData/Roaming}")"
UVPY="$(ls -d "$APPDATA_UNIX"/uv/python/cpython-3.13*-windows-*/python.exe 2>/dev/null | head -1 || true)"

if [ -n "$UVPY" ] && [ -x "$UVPY" ]; then
  echo "[api] using $UVPY (covered by the existing firewall rule)"
  export PYTHONPATH="${PYTHONPATH:-}.venv/Lib/site-packages"
  exec "$UVPY" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
fi

echo "[api] uv python not found, using the venv (a firewall rule may be needed)"
exec .venv/Scripts/python.exe -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
