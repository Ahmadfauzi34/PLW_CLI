#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BUILD_PYTHON="${PLW_BUILD_PYTHON:-python}"
"$BUILD_PYTHON" scripts/check_binary_safety.py

if [[ ! -f plw_cli.py ]]; then
  echo "plw_cli.py is missing; build from a full PLW checkout (tracked runtime source)." >&2
  exit 2
fi

"$BUILD_PYTHON" -m pip install --upgrade pip
"$BUILD_PYTHON" -m pip install "pyinstaller>=6.10,<7"

rm -rf build dist
rm -f plw.spec

ARGS=(--noconfirm --clean --onefile --name plw --paths "$ROOT")
if [[ -d skills ]]; then
  rm -rf build/skills
  mkdir -p build/skills
  cp -a skills/*.md build/skills/
  ARGS+=(--add-data "build/skills:skills")
fi
if [[ -f VERSION ]]; then
  ARGS+=(--add-data "VERSION:.")
fi

"$BUILD_PYTHON" -m PyInstaller "${ARGS[@]}" plw_cli.py

mkdir -p artifacts
cp dist/plw artifacts/plw-linux-x86_64
chmod +x artifacts/plw-linux-x86_64
(cd artifacts && sha256sum plw-linux-x86_64 | tee plw-linux-x86_64.sha256)
