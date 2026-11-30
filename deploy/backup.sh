#!/usr/bin/env bash
# Копія бази броней (можна на живому боті). Результат: /opt/<назва>/data/backups/
#   bash /opt/adoptme-bot/deploy/backup.sh adoptme-bot
set -euo pipefail
NAME="${1:-adoptme-bot}"
cd "/opt/$NAME"
docker compose -p "$NAME" exec -T bot python -c "
import sqlite3, time, os
os.makedirs('/app/data/backups', exist_ok=True)
dst = '/app/data/backups/bot-' + time.strftime('%Y%m%d-%H%M') + '.sqlite3'
src = sqlite3.connect('/app/data/bot.sqlite3'); out = sqlite3.connect(dst)
src.backup(out); out.close(); print(dst)
"
find data/backups -name 'bot-*.sqlite3' -mtime +14 -delete
