#!/usr/bin/env bash
# Makes the two Windows files on a Linux computer: the installer, and the portable version.
# Needs: python3 with pip, and NSIS (makensis). Everything is downloaded and built inside windows/build.
#   bash windows/build.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; ROOT="$(dirname "$HERE")"; B="${BUILD_DIR:-$HERE/build}"; VER="$(sed -n "s/^VER = '\(.*\)'.*/\1/p" "$ROOT/app/tg.py" | head -1)"
command -v makensis >/dev/null || { echo "NSIS is missing:  sudo apt install nsis"; exit 1; }
mkdir -p "$B"; [ -x "$B/venv/bin/python" ] || python3 -m venv "$B/venv"; PY="$B/venv/bin/python"; "$PY" -m pip install -q --disable-pip-version-check zstandard ziglang==0.17.1 wheel setuptools
[ -f "$B/runtime/python.exe" ] || "$PY" "$HERE/get_python.py" "$B" "$ROOT/requirements.txt"
# the small program near the clock
( cd "$HERE"; "$PY" -m ziglang rc /:auto-includes gnu /fo "$B/launcher.res" launcher.rc; "$PY" -m ziglang cc -target x86_64-windows-gnu -O2 -s -municode -Wl,--subsystem,windows -o "$B/TeleSort.exe" launcher.c "$B/launcher.res" -lws2_32 -lshell32 -lshlwapi -lole32 -luuid -luser32 -ladvapi32 -lgdi32 )
IN="$B/in"; rm -rf "$IN"; mkdir -p "$IN"; cp "$B/TeleSort.exe" "$IN/"; cp -r "$B/runtime" "$IN/runtime"; cp -r "$ROOT/app" "$IN/app"; cp -r "$B/licences" "$IN/licences"; cp "$ROOT/LICENSE" "$IN/licences/TeleSort LICENSE.txt"; cp "$ROOT/NOTICE" "$IN/licences/TeleSort NOTICE.txt"; cp "$ROOT/THIRD-PARTY.md" "$IN/licences/"
find "$IN/app" -name __pycache__ -prune -exec rm -rf {} +
( cd "$IN"; "$PY" -c 'import sys; assert sys.version_info[:2] == (3, 13)' 2>/dev/null && "$PY" -m compileall -q --invalidation-mode unchecked-hash app/*.py || true )      # only a speed-up, and only with the same Python
OUT="$ROOT/dist"; mkdir -p "$OUT"; cd "$HERE"
makensis -V2 -NOCD "-DVER=$VER" "-DIN=$IN" "-DOUT=$OUT/TeleSort-$VER-Setup.exe" setup.nsi
makensis -V2 -NOCD "-DVER=$VER" "-DIN=$IN" "-DOUT=$OUT/TeleSort-$VER-Portable.exe" portable.nsi
ls -la "$OUT"
