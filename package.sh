#!/usr/bin/env bash
# Makes the Ubuntu package: dist/TeleSort-<version>-Ubuntu.tar.gz
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"; VER="$(sed -n "s/^VER = '\(.*\)'.*/\1/p" app/tg.py | head -1)"; T="$(mktemp -d)"; mkdir -p dist "$T/telesort"
[ -f .dockerignore ] || printf 'data\n.env\n*.tar.gz\n' > .dockerignore
cp -r app Dockerfile compose.yaml requirements.txt .dockerignore install.sh helper.sh MANUAL.txt LICENSE NOTICE THIRD-PARTY.md "$T/telesort/"
find "$T" -name __pycache__ -prune -exec rm -rf {} +
tar czf "dist/TeleSort-$VER-Ubuntu.tar.gz" --owner=0 --group=0 -C "$T" telesort; rm -rf "$T"; ls -la dist
