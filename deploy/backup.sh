#!/bin/sh
# Щоденний бекап бази (cron: 15 3 * * * /opt/adoptme-bot/deploy/backup.sh)
set -e
DIR=/var/backups/adoptme-bot
mkdir -p "$DIR"
sqlite3 /opt/adoptme-bot/data/bot.sqlite3 ".backup '$DIR/bot-$(date +%F).sqlite3'"
find "$DIR" -name 'bot-*.sqlite3' -mtime +14 -delete
