#!/usr/bin/env bash
# Повністю прибрати бота акції з сервера (інші проєкти не зачіпаються).
#   bash /opt/adoptme-bot/deploy/remove.sh adoptme-bot 8190
#   bash /opt/adoptme-bot-test/deploy/remove.sh adoptme-bot-test 8191
# УВАГА: видаляє базу броней (data/). Якщо дані ще потрібні — спершу backup.sh і скопіюйте файл.
set -euo pipefail
NAME="${1:?назва: adoptme-bot або adoptme-bot-test}"
PORT="${2:?порт}"
case "$NAME" in adoptme-bot|adoptme-bot-test) ;; *) echo "Невідома назва"; exit 1;; esac
if [ -d "/opt/$NAME" ]; then
  (cd "/opt/$NAME" && docker compose -p "$NAME" down --rmi all) || true
  rm -rf "/opt/$NAME"
fi
if command -v ufw >/dev/null 2>&1; then ufw delete allow "${PORT}/tcp" >/dev/null 2>&1 || true; fi
echo "Готово: $NAME прибрано. Якщо ключ adoptme-deploy більше не потрібен — видаліть його рядок з ~/.ssh/authorized_keys."
