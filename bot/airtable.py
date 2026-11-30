"""Airtable — робоче місце команди.

Таблиця «Бажання» (веде команда) -> бот читає каталог кожні TICK_SECONDS.
Таблиця «Учасники»:
  - колонки, які заповнює БОТ (команда їх не править): дані людини, статус, дедлайн, ТТН,
    скрін переказу, «Подяку надіслано», «Нагадати про фото»;
  - колонки, які заповнює КОМАНДА (бот їх лише читає):
      «Отримано» ✓        -> бажання «здійснено», людині повідомлення;
      «Фото подяки» 📎    -> бот надсилає людині подяку від тваринки з цим фото;
      «Скасувати» ✓       -> бронь скасовано, бажання знову вільне;
      «Продовжити до» 📅  -> новий дедлайн;
      «Підпис (правка)»   -> новий підпис на сайті («-» = анонімно).

Джерело правди для броней — база бота (атомарність). Airtable — дзеркало + пульт команди.
"""
from __future__ import annotations

import base64
import io
import logging
import mimetypes
from datetime import datetime, timezone

import aiohttp
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile

from . import texts as T
from .catalog import from_airtable_records
from .context import App

log = logging.getLogger(__name__)
API = "https://api.airtable.com/v0"
CONTENT_API = "https://content.airtable.com/v0"

# Колонки таблиці «Учасники»
F_ID = "ID броні"
F_RECEIVED = "Отримано"
F_THANKS_PHOTO = "Фото подяки"
F_CANCEL = "Скасувати"
F_EXTEND = "Продовжити до"
F_SIGN_EDIT = "Підпис (правка)"
F_PROOF = "Скрін переказу"
F_STATUS = "Статус"

STATUS_UA = {"booked": "заброньовано", "sent": "відправлено", "received": "отримано (здійснено)",
             "cancelled": "скасовано", "expired": "скасовано (термін)"}


def iso(ts: float | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_dt(v: str) -> float | None:
    """Дата з Airtable: '2026-12-10' (кінець дня за Києвом) або ISO з часом."""
    if not v:
        return None
    try:
        if len(v) == 10:
            from .context import end_of_day
            return end_of_day(v) - 60
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def to_fields(b: dict) -> dict:
    f = {
        F_ID: b["id"],
        "Ім'я та прізвище": b["full_name"],
        "Телефон": b["phone"],
        "Telegram": ((f"@{b['username']} " if b["username"] else "")
                     + (f"id {b['user_id']}" if b["user_id"] else "")).strip(),
        "Тип": "юрособа" if b["person_type"] == "company" else "фізособа",
        "Організація": b["org_name"] or "",
        "Формат": "анонімно" if b["anonymous"] else "з ім'ям",
        "Підпис для сайту": b["signature"] or "",
        "Бажання (id)": b["wish_id"],
        "Тваринка й подарунок": f"{b['wish_name']} — {b['gift']}",
        "Притулок": b["shelter"],
        "Дата броні": iso(b["booked_at"]),
        "Дедлайн": iso(b["deadline"]),
        "ТТН": b["ttn"] or "",
        "Відправлено": iso(b["sent_at"]),
        F_STATUS: STATUS_UA.get(b["status"], b["status"]),
        "Подяку надіслано": iso(b["thanked_at"]),
        "Нагадати про фото": bool(b["thanks_nudged"]) and not b["thanked_at"],
    }
    if b.get("purged_at"):
        f[F_PROOF] = []
    return f


class AirtableSync:
    def __init__(self, app: App, bot, base_url: str = API, content_url: str = CONTENT_API):
        self.app, self.bot = app, bot
        cfg = app.cfg
        self.base = cfg.airtable_base
        self.url = f"{base_url}/{cfg.airtable_base}/{cfg.airtable_bookings_table}"
        self.wishes_url = f"{base_url}/{cfg.airtable_base}/{cfg.airtable_wishes_table}"
        self.content_url = content_url
        self.headers = {"Authorization": f"Bearer {cfg.airtable_token}"}
        self.last_catalog_errors: list[str] = []

    def session(self) -> aiohttp.ClientSession:
        return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))

    async def _list(self, s: aiohttp.ClientSession, url: str, params: dict) -> list[dict] | None:
        out, offset = [], None
        while True:
            p = dict(params, pageSize="100")
            if offset:
                p["offset"] = offset
            async with s.get(url, params=p, headers=self.headers) as r:
                if r.status >= 300:
                    log.error("airtable list %s %s: %s", url, r.status, (await r.text())[:300])
                    return None
                data = await r.json()
            out += data.get("records", [])
            offset = data.get("offset")
            if not offset:
                return out

    # ---------- каталог ----------
    async def load_wishes(self, s: aiohttp.ClientSession) -> tuple[int, list[str]]:
        recs = await self._list(s, self.wishes_url, {})
        if recs is None:
            return 0, ["не вдалося прочитати таблицю «Бажання»"]
        wishes, errors = from_airtable_records(recs)
        n = self.app.store.load_wishes(wishes)
        if errors != self.last_catalog_errors:
            self.last_catalog_errors = errors
            if errors:
                log.warning("catalog errors: %s", errors)
                await self._team("⚠️ У таблиці «Бажання» є рядки з помилками (їх не видно на "
                                 "сайті):\n" + "\n".join(T.e(x) for x in errors[:20]))
        return n, errors

    # ---------- бот -> Airtable ----------
    async def push(self, s: aiohttp.ClientSession) -> int:
        rows = self.app.store.dirty_bookings(limit=10)  # ліміт Airtable — 10 записів за запит
        if not rows:
            return 0
        payload = {"performUpsert": {"fieldsToMergeOn": [F_ID]}, "typecast": True,
                   "records": [{"fields": to_fields(b)} for b in rows]}
        async with s.patch(self.url, json=payload, headers=self.headers) as r:
            if r.status >= 300:
                log.error("airtable push %s: %s", r.status, (await r.text())[:500])
                return 0
            data = await r.json()
        by_id = {rec["fields"].get(F_ID): rec["id"] for rec in data.get("records", [])}
        for b in rows:
            self.app.store.mark_synced(b["id"], by_id.get(b["id"], ""), b["updated_at"])
        return len(rows)

    async def upload_proofs(self, s: aiohttp.ClientSession) -> int:
        """Скріни переказів -> вкладення в Airtable (через content API, без публічних URL)."""
        n = 0
        for b in self.app.store.proofs_to_upload():
            try:
                tg_file = await self.bot.get_file(b["proof_file_id"])
                buf = io.BytesIO()
                await self.bot.download_file(tg_file.file_path, buf)
            except TelegramAPIError as ex:
                log.error("proof download %s failed: %s", b["id"], ex)
                continue
            ctype = mimetypes.guess_type(tg_file.file_path or "")[0] or "image/jpeg"
            ext = mimetypes.guess_extension(ctype) or ".jpg"
            body = {"contentType": ctype, "filename": f"bron-{b['id']}{ext}",
                    "file": base64.b64encode(buf.getvalue()).decode()}
            url = f"{self.content_url}/{self.base}/{b['airtable_id']}/{F_PROOF}/uploadAttachment"
            async with s.post(url, json=body, headers=self.headers) as r:
                if r.status >= 300:
                    log.error("proof upload %s: %s", r.status, (await r.text())[:300])
                    continue
            self.app.store.set_proof_uploaded(b["id"])
            n += 1
        return n

    # ---------- Airtable -> бот (дії команди) ----------
    async def pull(self, s: aiohttp.ClientSession) -> int:
        formula = (f"OR({{{F_RECEIVED}}}, {{{F_CANCEL}}}, {{{F_EXTEND}}}, "
                   f"{{{F_SIGN_EDIT}}}, {{{F_THANKS_PHOTO}}})")
        recs = await self._list(s, self.url, {"filterByFormula": formula})
        if recs is None:
            return 0
        n = 0
        for rec in recs:
            try:
                n += await self._apply(s, rec.get("fields", {}))
            except Exception:  # noqa: BLE001 — один зламаний рядок не зупиняє інші
                log.exception("apply airtable record failed")
        return n

    async def _apply(self, s: aiohttp.ClientSession, f: dict) -> int:
        store, now = self.app.store, self.app.now()
        bid = f.get(F_ID)
        b = store.get_booking(int(bid)) if isinstance(bid, (int, float)) else None
        if not b or b["purged_at"]:
            return 0
        w = store.get_wish(b["wish_id"]) or {"name": b["wish_id"], "gift": "",
                                             "shelter": ""}
        done = 0
        if f.get(F_CANCEL) and b["status"] in ("booked", "sent"):
            store.cancel_booking(b["id"], now, "team")
            await self._tell(b["user_id"], f"Бронь № {b['id']} ({T.e(w['name'])}, "
                                           f"«{T.e(w['gift'])}») скасовано командою. "
                                           "Якщо це помилка — напишіть нам.")
            return 1
        if f.get(F_RECEIVED) and b["status"] in ("booked", "sent"):
            b = store.mark_received(b["id"], now)
            await self._tell(b["user_id"], T.received(w))
            done += 1
        photos = f.get(F_THANKS_PHOTO) or []
        if photos and b["status"] == "received" and not b["thanked_at"]:
            if await self._send_thanks(s, b, w, photos[0]):
                done += 1
        ext = parse_dt(f.get(F_EXTEND) or "")
        if ext and b["status"] == "booked" and ext > (b["deadline"] or 0) + 60 and ext > now:
            store.set_deadline(b["id"], ext, now)
            await self._tell(b["user_id"], f"⏳ Команда продовжила бронь № {b['id']} "
                                           f"({T.e(w['name'])}). Новий дедлайн: "
                                           f"<b>{T.fmt_dt(ext)}</b>.")
            done += 1
        sign = (f.get(F_SIGN_EDIT) or "").strip()
        if sign:
            new = "" if sign == "-" else sign[:60]
            if new != (b["signature"] or "") or bool(new) == bool(b["anonymous"]):
                store.set_signature(b["id"], new, now)
                done += 1
        return done

    async def _send_thanks(self, s, b: dict, w: dict, att: dict) -> bool:
        if not b["user_id"]:
            return False
        try:
            async with s.get(att["url"]) as r:
                if r.status >= 300:
                    log.error("thanks photo download %s", r.status)
                    return False
                data = await r.read()
            await self.bot.send_photo(
                b["user_id"], BufferedInputFile(data, filename=att.get("filename") or "photo.jpg"),
                caption=T.animal_thanks(w)[:1024])
        except TelegramAPIError as ex:
            log.warning("thanks to %s failed: %s", b["user_id"], ex)
            return False
        self.app.store.mark_thanked(b["id"], self.app.now())
        return True

    async def _tell(self, user_id: int, text: str) -> None:
        if not user_id:
            return
        try:
            await self.bot.send_message(user_id, text)
        except TelegramAPIError as ex:
            log.warning("notify %s failed: %s", user_id, ex)

    async def _team(self, text: str) -> None:
        if self.app.cfg.team_chat_id:
            try:
                await self.bot.send_message(self.app.cfg.team_chat_id, text)
            except TelegramAPIError:
                pass

    # ---------- цикл ----------
    async def run_once(self) -> None:
        async with self.session() as s:
            if self.app.cfg.airtable_wishes_enabled:
                await self.load_wishes(s)
            await self.pull(s)
            while await self.push(s) == 10:
                pass
            await self.upload_proofs(s)
