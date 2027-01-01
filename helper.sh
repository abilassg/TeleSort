#!/usr/bin/env bash
# Opens a downloaded file, or its folder, with the programs of this computer.
# It opens only things inside the TeleSort folders the app saved files in, and never programs or scripts.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; URL="${1:-}"; mapfile -t ROOTS < "$HERE/data/download-folder.txt" 2>/dev/null
case "$URL" in telesort://open/*) DO=open; P="${URL#telesort://open/}";; telesort://show/*) DO=show; P="${URL#telesort://show/}";; telesort://show) DO=show; P="";; *) exit 1;; esac
P="$(python3 -c 'import sys, urllib.parse as u; sys.stdout.write(u.unquote(sys.argv[1]))' "$P")" || exit 1
case "$P" in /*) WANT="$P";; *) WANT="${ROOTS[0]:-}/$P";; esac      # a full path, or one inside the present folder
WANT="$(realpath -m -- "$WANT")" || exit 1; FULL=""; ROOT=""
for R in "${ROOTS[@]}"; do
  case "$R" in /*) ;; *) continue;; esac
  [ -d "$R" ] || continue; R="$(realpath -- "$R")"; case "$WANT/" in "$R"/*) ROOT="$R"; FULL="$WANT"; break;; esac
done
if [ -z "$ROOT" ] && [ "$DO$P" = show ] && [ -n "${ROOTS[0]:-}" ] && [ -d "$(dirname -- "${ROOTS[0]}")" ]; then exec xdg-open "$(dirname -- "${ROOTS[0]}")"; fi      # nothing downloaded yet: the place itself
[ -n "$ROOT" ] || exit 1
if [ "$DO" = show ]; then [ -d "$FULL" ] || FULL="$(dirname -- "$FULL")"; [ -d "$FULL" ] || FULL="$ROOT"; exec xdg-open "$FULL"; fi
[ -f "$FULL" ] || exit 1
case "$(head -c 4 -- "$FULL" | od -An -tx1 | tr -d ' \n')" in 7f454c46*|2321*) exec xdg-open "$(dirname -- "$FULL")";; esac      # a program or a script: show the folder only
case "${FULL,,}" in *.desktop|*.sh|*.run|*.appimage|*.deb|*.exe|*.msi|*.bat|*.cmd|*.jar|*.py|*.html|*.htm|*.svg) exec xdg-open "$(dirname -- "$FULL")";; esac
exec xdg-open "$FULL"
