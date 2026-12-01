#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[TabDroid] 설치된 파일 및 가상환경을 제거합니다..."

rm -f "${HOME}/.local/bin/tabdroid"
rm -f "${HOME}/.local/share/applications/tabdroid.desktop"
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/tabdroid.svg"
rm -rf "${HOME}/.local/share/tabdroid"
rm -rf "${HOME}/.cache/tabdroid"
rm -rf "${SCRIPT_DIR}/.venv"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${HOME}/.local/share/applications" >/dev/null 2>&1 || true
fi

echo "[TabDroid] 제거가 완료되었습니다. (소스 디렉터리는 유지됩니다: ${SCRIPT_DIR})"
