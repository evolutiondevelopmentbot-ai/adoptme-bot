"""Необов'язкове дзеркало в Airtable для команди.

- Бот -> Airtable: кожна бронь (крім чернеток) upsert-иться в таблицю «Учасники»
  за полем «ID броні». Джерело правди — база бота; ручні зміни інших колонок
  перезапишуться при наступній зміні броні.
- Airtable -> бот: якщо команда ставить галочку «Отримано» у рядку зі статусом
  «відправлено», бот позначає бажання здійсненим і повідомляє людину.

Скріни переказів у таблицю НЕ вантажимо (посилання на файли Telegram містять
токен бота) — вони лежать у чаті команди, у таблиці лише позначка.
"""
from __future__ import annotations

import logging

import aiohttp

from . import texts as T
from .context import App
from .handlers_team import STATUS_UA

log = logging.getLogger(__name__)
API = "https://api.airtable.com/v0"


def to_fields(b: dict) -> dict:
    return {
        "ID броні": b["id"],
        "Ім'я та прізвище": b["full_name"],
        "Телефон": b["phone"],
        "Telegram": (f"@{b['username']} " if b["username"] else "") + f"id {b['user_id']}",
        "Тип": "юрособа" if b["person_type"] == "company" else "фізособа",
        "Організація": b["org_name"] or "",
        "Формат": "анонімно" if b["anonymous"] else "з ім'ям",
        "Підпис для сайту": b["signature"] or "",
        "Бажання (id)": b["wish_id"],
        "Тваринка й подарунок": f"{b['wish_name']} — {b['gift']}",
        "Притулок": b["shelter"],
        "Дата броні": T.fmt_dt(b["booked_at"]) if b["booked_at"] else "",
        "Дедлайн": T.fmt_dt(b["deadline"]) if b["deadline"] else "",
        "ТТН / скрін": b["ttn"] or ("скрін у чаті команди" if b["proof_file_id"] else ""),
        "Статус": STATUS_UA.get(b["status"], b["status"]),
        "Отримано": b["status"] == "received",
    }


class AirtableSync:
    def __init__(self, app: App, bot, base_url: str = API):
        self.app, self.bot = app, bot
        cfg = app.cfg
        self.url = f"{base_url}/{cfg.airtable_base}/{cfg.airtable_bookings_table}"
        self.headers = {"Authorization": f"Bearer {cfg.airtable_token}"}

    async def push(self, session: aiohttp.ClientSession) -> int:
        rows = self.app.store.dirty_bookings(limit=10)  # ліміт Airtable — 10 записів за запит
        if not rows:
            return 0
        payload = {"performUpsert": {"fieldsToMergeOn": ["ID броні"]}, "typecast": True,
                   "records": [{"fields": to_fields(b)} for b in rows]}
        async with session.patch(self.url, json=payload, headers=self.headers) as r:
            if r.status >= 300:
                log.error("airtable push %s: %s", r.status, (await r.text())[:500])
                return 0
            data = await r.json()
        by_id = {rec["fields"].get("ID броні"): rec["id"] for rec in data.get("records", [])}
        for b in rows:
            self.app.store.mark_synced(b["id"], by_id.get(b["id"], ""), b["updated_at"])
        return len(rows)

    async def pull(self, session: aiohttp.ClientSession) -> int:
        params = {"filterByFormula": "AND({Отримано}, {Статус}='відправлено')",
                  "fields[]": "ID броні", "pageSize": "100"}
        async with session.get(self.url, params=params, headers=self.headers) as r:
            if r.status >= 300:
                log.error("airtable pull %s: %s", r.status, (await r.text())[:500])
                return 0
            data = await r.json()
        n = 0
        for rec in data.get("records", []):
            bid = rec["fields"].get("ID броні")
            b = self.app.store.get_booking(int(bid)) if bid else None
            if not b or b["status"] != "sent":
                continue
            self.app.store.mark_received(b["id"], self.app.now())
            w = self.app.store.get_wish(b["wish_id"])
            try:
                await self.bot.send_message(b["user_id"], T.received(w))
            except Exception as ex:  # noqa: BLE001
                log.warning("notify received failed: %s", ex)
            if self.app.cfg.team_chat_id:
                try:
                    await self.bot.send_message(
                        self.app.cfg.team_chat_id,
                        f"✅ Бронь № {b['id']} позначено «отримано» в Airtable. "
                        f"Фото-подяка: надішліть фото з підписом /thanks {b['id']}")
                except Exception:  # noqa: BLE001
                    pass
            n += 1
        return n

    async def run_once(self) -> None:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            await self.pull(s)
            while await self.push(s) == 10:
                pass
