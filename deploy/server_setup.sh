#!/usr/bin/env bash
# Підготовка сервера для бота акції. Безпечно запускати повторно.
# Змінює на сервері ЛИШЕ: (1) ставить Docker, якщо його немає; (2) якщо ufw увімкнено —
# відкриває один порт бота. Більше нічого спільного з іншими проєктами.
set -euo pipefail
PORT="${1:?порт}"

if ! command -v docker >/dev/null 2>&1; then
  echo "Встановлюю Docker…"
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow "${PORT}/tcp" comment "adoptme-bot" >/dev/null
  echo "ufw: відкрито порт ${PORT}"
fi
echo "Сервер готовий."
