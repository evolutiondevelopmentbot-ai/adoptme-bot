"""Тестовий стенд: справжній Dispatcher + підроблена сесія Telegram (без мережі)."""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import pytest
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.types import Chat, File, Message, MessageId, Update, User

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.config import Config  # noqa: E402
from bot.context import App  # noqa: E402
from bot.catalog import from_file  # noqa: E402
from bot.db import Store  # noqa: E402
from bot.main import build_dispatcher  # noqa: E402

TEAM = -100500
DAY = 86400


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.ids = itertools.count(1000)

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        ret = method.__returning__
        chat_id = getattr(method, "chat_id", None) or 1
        if ret is Message or (ret is not bool and "Message" in str(ret) and "Id" not in str(ret)):
            return Message(message_id=next(self.ids), date=0,
                           chat=Chat(id=chat_id, type="private" if chat_id > 0 else "supergroup"),
                           from_user=User(id=42, is_bot=True, first_name="bot"),
                           text=getattr(method, "text", None) or getattr(method, "caption", None))
        if ret is MessageId:
            return MessageId(message_id=next(self.ids))
        if ret is File:
            return File(file_id=method.file_id, file_unique_id="u", file_path="photos/file_1.jpg")
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **kw):
        yield b"SCREENSHOT-BYTES"


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class Harness:
    def __init__(self, tmp: Path):
        self.clock = Clock()
        self.cfg = Config(
            bot_token="1:x", team_chat_id=TEAM, team_admin_ids=set(), support_username="adoptme_help",
            site_url="https://site.test", privacy_url="", db_path=tmp / "db.sqlite3",
            wishes_path=ROOT / "data" / "wishes.json",
            day_seconds=DAY, hold_days=3, remind_before_days=[1, 0.125], draft_remind_hours=2,
            draft_drop_hours=48, thanks_due_days=6, max_active_per_user=3, tick_seconds=1,
            http_host="127.0.0.1", http_port=0, cors_origins=["https://site.test"],
            booking_closes="")
        self.store = Store(self.cfg.db_path)
        self.store.load_wishes(from_file(self.cfg.wishes_path))
        self.app = App(cfg=self.cfg, store=self.store, clock=self.clock)
        self.session = FakeSession()
        self.bot = Bot("1:x", session=self.session, default=DefaultBotProperties(parse_mode="HTML"))
        from bot import handlers_team, handlers_user
        for r in (handlers_team.router, handlers_user.router):  # роутери модульні — відв'язуємо
            r._parent_router = None
        self.dp = build_dispatcher(self.app)
        self.upd = itertools.count(1)
        self.mid = itertools.count(1)

    # --- надсилання апдейтів ---
    async def feed(self, kind: str, payload: dict):
        await self.dp.feed_update(self.bot, Update.model_validate(
            {"update_id": next(self.upd), kind: payload}, context={"bot": self.bot}))

    def _msg(self, uid: int, chat_id: int | None = None, **kw) -> dict:
        chat_id = chat_id or uid
        return {"message_id": next(self.mid), "date": int(self.clock()),
                "chat": {"id": chat_id, "type": "private" if chat_id > 0 else "supergroup"},
                "from": {"id": uid, "is_bot": False, "first_name": f"U{uid}",
                         "username": f"user{uid}"}, **kw}

    async def text(self, uid: int, text: str, chat_id: int | None = None, **kw):
        ents = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}] \
            if text.startswith("/") else None
        m = self._msg(uid, chat_id, text=text, **kw)
        if ents:
            m["entities"] = ents
        await self.feed("message", m)
        return m

    async def contact(self, uid: int, phone: str):
        await self.feed("message", self._msg(uid, contact={"phone_number": phone,
                                                           "first_name": "X", "user_id": uid}))

    async def photo(self, uid: int, caption: str | None = None, chat_id: int | None = None):
        m = self._msg(uid, chat_id, photo=[{"file_id": "PHOTO1", "file_unique_id": "u1",
                                            "width": 10, "height": 10}])
        if caption:
            m["caption"] = caption
            if caption.startswith("/"):
                m["caption_entities"] = [{"type": "bot_command", "offset": 0,
                                          "length": len(caption.split()[0])}]
        await self.feed("message", m)

    async def click(self, uid: int, data: str):
        await self.feed("callback_query", {
            "id": str(next(self.upd)), "chat_instance": "c", "data": data,
            "from": {"id": uid, "is_bot": False, "first_name": f"U{uid}", "username": f"user{uid}"},
            "message": {"message_id": 1, "date": 0, "chat": {"id": uid, "type": "private"},
                        "from": {"id": 42, "is_bot": True, "first_name": "bot"}, "text": "x"}})

    # --- що бот відповів ---
    def sent(self, chat_id: int | None = None) -> list[str]:
        out = []
        for c in self.session.calls:
            if chat_id is not None and getattr(c, "chat_id", None) != chat_id:
                continue
            t = getattr(c, "text", None) or getattr(c, "caption", None)
            if t:
                out.append(t)
        return out

    def last(self, chat_id: int | None = None) -> str:
        s = self.sent(chat_id)
        return s[-1] if s else ""

    def buttons(self) -> list[str]:
        """callback_data усіх inline-кнопок з останніх відповідей."""
        out = []
        for c in self.session.calls:
            rm = getattr(c, "reply_markup", None)
            if rm is not None and hasattr(rm, "inline_keyboard"):
                for row in rm.inline_keyboard:
                    out += [b.callback_data for b in row if b.callback_data]
        return out

    def reset(self):
        self.session.calls.clear()

    async def book(self, uid: int, wish: str = "jack", signature: str | None = None):
        """Повний сценарій бронювання до підтвердження включно."""
        await self.text(uid, f"/start w_{wish}")
        await self.click(uid, f"wish:{wish}")
        d = self.store.current_draft(uid)
        if d["step"] == "consent":
            await self.click(uid, f"d:agree:{d['id']}")
            d = self.store.current_draft(uid)
        if d["step"] == "saved":
            await self.click(uid, f"d:saved:{d['id']}")
        else:
            await self.text(uid, "Олена Петренко")
            await self.contact(uid, "380671234567")
            await self.click(uid, f"d:type:{d['id']}:person")
            if signature:
                await self.click(uid, f"d:pub:{d['id']}:named")
                await self.text(uid, signature)
            else:
                await self.click(uid, f"d:pub:{d['id']}:anon")
        await self.click(uid, f"d:confirm:{d['id']}")
        return self.store.get_booking(d["id"])


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


def public_json(h: Harness) -> dict:
    return {w["id"]: w for w in json.loads(json.dumps(h.store.public_wishes()))}
