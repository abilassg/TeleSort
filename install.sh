#!/usr/bin/env bash
# Installs or updates TeleSort in ~/docker/telesort.
# It adds one new container. It does not stop, change or remove any other container,
# except its own earlier version, which had another name until 2.7: its list and sign-in move over.
set -euo pipefail
say(){ printf '\n%s\n' "$*"; }; stop(){ printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || stop "Run this without sudo:  bash install.sh"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; TO="${TELESORT_DIR:-$HOME/docker/telesort}"; WAS="$HOME/docker/telegram-drive"
command -v docker >/dev/null || stop "Docker is not installed on this computer."
if docker info >/dev/null 2>&1; then D=(docker); else say "Docker needs your Ubuntu password."; D=(sudo docker); "${D[@]}" info >/dev/null 2>&1 || stop "Docker is not running."; fi
"${D[@]}" compose version >/dev/null 2>&1 || stop "The Docker compose plugin is missing. Install it with:  sudo apt install docker-compose-plugin"
FREE=$(df -Pm "$HOME" | awk 'NR==2{print $4}'); [ "$FREE" -ge 1500 ] || stop "Less than 1.5 GB free on this disk."
BEFORE="$("${D[@]}" ps --format '{{.Names}}' | grep -vxE 'telesort|telegram-drive' | sort || true)"
MOVE=0; if [ -z "${TELESORT_DIR:-}" ] && [ -f "$WAS/data/list.db" ] && [ -f "$WAS/compose.yaml" ] && [ ! -e "$TO/data/list.db" ] && grep -q 'container_name: telegram-drive' "$WAS/compose.yaml"; then MOVE=1; fi
mkdir -p "$TO"; [ "$MOVE" = 1 ] || mkdir -p "$TO/data"; [ "$MOVE" = 0 ] || [ -f "$TO/.env" ] || sed "s#^SELF=.*#SELF=$TO#" "$WAS/.env" > "$TO/.env"; [ ! -d "$TO/data" ] || chmod 700 "$TO/data"
[ -f "$HERE/.dockerignore" ] || printf 'data\n.env\n*.tar.gz\n' > "$HERE/.dockerignore"      # a file with a dot is easily lost when copying
if [ "$HERE" != "$TO" ]; then
  rm -rf "$TO/app.new"; cp -r "$HERE/app" "$TO/app.new"; rm -rf "$TO/app"; mv "$TO/app.new" "$TO/app"
  cp "$HERE/Dockerfile" "$HERE/compose.yaml" "$HERE/requirements.txt" "$HERE/.dockerignore" "$HERE/install.sh" "$HERE/helper.sh" "$HERE/MANUAL.txt" "$HERE/LICENSE" "$HERE/NOTICE" "$HERE/THIRD-PARTY.md" "$TO/"
fi
cd "$TO"
used(){ (ss -ltnH 2>/dev/null || true) | awk '{print $4}' | grep -Eq "[:.]$1\$"; }
if [ ! -f .env ]; then
  S=8095; while used "$S"; do S=$((S+2)); done; A=8098; while used "$A" || [ "$A" = "$S" ]; do A=$((A+2)); done || true
  Z="$(timedatectl show -p Timezone --value 2>/dev/null || true)"; [ -n "$Z" ] || Z="$(cat /etc/timezone 2>/dev/null || echo Asia/Kolkata)"
  printf 'APP_UID=%s\nAPP_GID=%s\nTZ=%s\nSITE_PORT=%s\nAPP_PORT=%s\n' "$(id -u)" "$(id -g)" "$Z" "$S" "$A" > .env
fi
# since 2.0: where downloads go, and whether drives connected later are seen
DOWN="$(xdg-user-dir DOWNLOAD 2>/dev/null || true)"; { [ -n "$DOWN" ] && [ "$DOWN" != "$HOME" ] && [ "$DOWN" != "$HOME/" ]; } || DOWN="$HOME/Downloads"; mkdir -p "$DOWN"
grep -q '^DOWNLOADS=' .env || printf 'DOWNLOADS=%s\n' "$DOWN" >> .env
if findmnt -no PROPAGATION / 2>/dev/null | grep -q shared; then SH=rslave; else SH=rprivate; fi
grep -q '^SHARE=' .env && sed -i "s/^SHARE=.*/SHARE=$SH/" .env || printf 'SHARE=%s\n' "$SH" >> .env
for V in "HOMEDIR=$HOME" "SELF=$TO"; do grep -q "^${V%%=*}=" .env || printf '%s\n' "$V" >> .env; done      # since 2.5: folders for backup, only read
grep -q '^NAME=' .env || printf 'NAME=%s\n' "$(hostname -s 2>/dev/null | tr -cd 'A-Za-z0-9._-')" >> .env
S=$(sed -n 's/^SITE_PORT=//p' .env); A=$(sed -n 's/^APP_PORT=//p' .env)
say "Building TeleSort. The first time takes a few minutes."
"${D[@]}" compose build || stop "The build did not finish. Check the internet connection and run this again."
back(){      # the new one did not start: the earlier version gets its data back and goes on
  "${D[@]}" compose stop >/dev/null 2>&1 || true; "${D[@]}" compose rm -f >/dev/null 2>&1 || true
  [ -e "$WAS/data" ] || mv "$TO/data" "$WAS/data"; "${D[@]}" start telegram-drive >/dev/null 2>&1 || true; say "The earlier version is running again. Nothing was lost."
}
if [ "$MOVE" = 1 ]; then
  say "Moving your list and sign-in from the earlier version to TeleSort."
  "${D[@]}" stop -t 30 telegram-drive >/dev/null 2>&1 || true
  rmdir "$TO/data" 2>/dev/null || true; mv "$WAS/data" "$TO/data" || { "${D[@]}" start telegram-drive >/dev/null 2>&1 || true; stop "The data could not be moved. The earlier version is running again."; }
fi
"${D[@]}" compose up -d || { [ "$MOVE" = 0 ] || back; stop "The container did not start."; }
printf 'Starting'; OK=0; for _ in $(seq 1 45); do if "${D[@]}" exec telesort python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8096/health', timeout=2)" >/dev/null 2>&1; then OK=1; break; fi; printf '.'; sleep 1; done; echo
[ "$OK" = 1 ] || { "${D[@]}" logs --tail 30 telesort; [ "$MOVE" = 0 ] || back; stop "TeleSort did not start. The lines above say why."; }
if [ "$MOVE" = 1 ]; then      # only what the earlier version put there itself
  "${D[@]}" rm telegram-drive >/dev/null 2>&1 || true; "${D[@]}" network rm telegram-drive_default >/dev/null 2>&1 || true
  "${D[@]}" image ls --format '{{.Repository}}:{{.Tag}}' telegram-drive 2>/dev/null | while read -r I; do "${D[@]}" image rm "$I" >/dev/null 2>&1 || true; done || true
  rm -rf "$WAS/app"; rm -f "$WAS"/{Dockerfile,compose.yaml,requirements.txt,.dockerignore,install.sh,helper.sh,README.txt,open.sh,.env}; rmdir "$WAS" 2>/dev/null || say "Something of yours is still in $WAS, so that folder stays."
  rm -f "$HOME/.local/share/applications/telegram-drive.desktop" "$HOME/.local/share/applications/telegram-drive-files.desktop"
  L="$HOME/.config/mimeapps.list"; [ ! -f "$L" ] || sed -i '/^x-scheme-handler\/telegram-drive=/d' "$L"
fi
cat > open.sh <<X
#!/bin/sh
for b in google-chrome google-chrome-stable chromium chromium-browser brave-browser microsoft-edge; do command -v "\$b" >/dev/null && exec "\$b" --app=http://localhost:$A; done || true
exec xdg-open http://localhost:$A
X
chmod +x open.sh; mkdir -p "$HOME/.local/share/applications"
printf '[Desktop Entry]\nType=Application\nName=TeleSort\nComment=Sort your Telegram files\nExec="%s/open.sh"\nIcon=%s/app/site/icon.png\nTerminal=false\nCategories=Utility;\n' "$TO" "$TO" > "$HOME/.local/share/applications/telesort.desktop"
chmod +x helper.sh; printf '[Desktop Entry]\nType=Application\nName=TeleSort files\nExec="%s/helper.sh" %%u\nIcon=%s/app/site/icon.png\nNoDisplay=true\nTerminal=false\nMimeType=x-scheme-handler/telesort;\n' "$TO" "$TO" > "$HOME/.local/share/applications/telesort-files.desktop"
xdg-mime default telesort-files.desktop x-scheme-handler/telesort 2>/dev/null || true; update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
AFTER="$("${D[@]}" ps --format '{{.Names}}' | grep -vxE 'telesort|telegram-drive' | sort || true)"; GONE="$(comm -23 <(printf '%s\n' "$BEFORE") <(printf '%s\n' "$AFTER") || true)"
if [ -n "$GONE" ]; then say "CHECK THIS: these containers were running before and are not running now: $GONE"; elif [ -n "$BEFORE" ]; then say "Your other containers are still running: $(echo $BEFORE)"; fi
systemctl is-enabled docker >/dev/null 2>&1 || say "Note: Docker does not start with the computer. To change that:  sudo systemctl enable docker"
say "TeleSort is ready."
echo "1. Open it on this computer: http://localhost:$A   (or TeleSort in the app list)"
echo "2. After the setup there, share the web page with your Tailscale devices:"
echo "     sudo tailscale serve --bg --http=$S http://127.0.0.1:$S"
echo "   Then open on your phone:  http://$(hostname -s | tr '[:upper:]' '[:lower:]'):$S"
