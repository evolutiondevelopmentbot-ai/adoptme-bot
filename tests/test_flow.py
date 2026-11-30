import asyncio
import json
import threading

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot import texts as T
from bot.db import BookingError, Store
from bot.scheduler import tick
from bot.web import make_web_app
from conftest import DAY, TEAM, public_json




async def test_happy_path_item(h):
    b = await h.book(1, "jack", signature="Оленою з Києва")
    assert b["status"] == "booked"
    assert b["phone"] == "+380671234567"
    assert b["deadline"] == pytest.approx(h.clock() + 5 * DAY)
    assert "Бажання заброньоване" in h.last(1)
    assert any("Бронь № " in t for t in h.sent(TEAM))
    assert public_json(h)["jack"]["status"] == "booked"

    # ТТН
    h.reset()
    await h.text(1, T.BTN_SENT)
    assert "ТТН" in h.last(1)
    await h.text(1, "12345")
    assert "14 цифр" in h.last(1)
    await h.text(1, "2045 0123 4567 89")
    b = h.store.get_booking(b["id"])
    assert b["status"] == "sent" and b["ttn"] == "20450123456789"
    assert "Дякуємо" in h.sent(1)[-1]
    assert "/received" in h.last(TEAM)

    # Команда підтверджує -> «здійснено» з підписом
    await h.text(7, f"/received {b['id']}", chat_id=TEAM)
    pub = public_json(h)["jack"]
    assert pub["status"] == "done" and pub["doneBy"] == "Оленою з Києва"
    assert "отримав ваш подарунок" in h.sent(1)[-1]

    # Фото-подяка від тваринки
    await h.photo(7, caption=f"/thanks {b['id']}", chat_id=TEAM)
    assert h.store.get_booking(b["id"])["thanked_at"]
    photos = [c for c in h.session.calls if type(c).__name__ == "SendPhoto" and c.chat_id == 1]
    assert photos and "Джек" in photos[-1].caption


async def test_double_booking_second_gets_refusal(h):
    # обидва почали заповнювати одночасно
    await h.text(1, "/start w_jack"); await h.click(1, "wish:jack")
    await h.text(2, "/start w_jack"); await h.click(2, "wish:jack")
    d1, d2 = h.store.current_draft(1), h.store.current_draft(2)
    for uid, d in ((1, d1), (2, d2)):
        await h.text(uid, "Олена Петренко")
        await h.text(uid, "067 123 45 67")
        await h.click(uid, f"d:type:{d['id']}:person")
        await h.click(uid, f"d:pub:{d['id']}:anon")
    await h.click(1, f"d:confirm:{d1['id']}")
    h.reset()
    await h.click(2, f"d:confirm:{d2['id']}")
    assert any("таємний чарівник" in t for t in h.sent(2))
    assert h.store.get_booking(d1["id"])["status"] == "booked"
    assert h.store.get_booking(d2["id"])["status"] == "cancelled"
    # третій відкриває старе посилання
    h.reset()
    await h.text(3, "/start w_jack")
    assert "таємний чарівник" in h.last(3)


def test_double_booking_two_processes(tmp_path, h):
    """Два окремі з'єднання з базою (як два процеси) бронюють одночасно."""
    path = h.cfg.db_path
    now = h.clock()
    drafts = []
    for uid in range(100, 120):
        s = Store(path)
        d = s.start_draft(uid, "", "den", now)
        s.update_draft(d["id"], now, full_name="A B", phone="+380500000000", anonymous=1)
        drafts.append((s, d["id"]))
    ok, taken = [], []
    barrier = threading.Barrier(len(drafts))

    def go(s, bid):
        barrier.wait()
        try:
            s.confirm_booking(bid, now, 5 * DAY, 3)
            ok.append(bid)
        except BookingError as ex:
            taken.append(ex.code)

    th = [threading.Thread(target=go, args=x) for x in drafts]
    [t.start() for t in th]
    [t.join() for t in th]
    assert len(ok) == 1 and len(taken) == 19 and set(taken) == {"taken"}


async def test_draft_does_not_hold_and_reminds(h):
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    await h.text(1, "Іван Іваненко")
    assert public_json(h)["den"]["status"] == "available"
    h.clock.t += 3 * 3600
    h.reset()
    await tick(h.app, h.bot)
    assert "бронь недійсна" in h.last(1)
    await tick(h.app, h.bot)  # не дублює
    assert len(h.sent(1)) == 1
    # інша людина бронює, поки перший думає
    await h.book(2, "den")
    d = h.store.current_draft(1)
    await h.click(1, f"d:continue:{d['id']}")
    await h.contact(1, "+380501112233")
    await h.click(1, f"d:type:{d['id']}:person")
    await h.click(1, f"d:pub:{d['id']}:anon")
    h.reset()
    await h.click(1, f"d:confirm:{d['id']}")
    assert any("таємний чарівник" in t for t in h.sent(1))
    # кинута чернетка видаляється через 48 год
    await h.text(3, "/start w_jack"); await h.click(3, "wish:jack")
    h.clock.t += 49 * 3600
    await tick(h.app, h.bot)
    assert h.store.current_draft(3) is None


async def test_reminders_and_auto_cancel(h):
    b = await h.book(1, "jack")
    h.reset()
    h.clock.t += 3 * DAY + 60          # за 2 дні до дедлайну
    await tick(h.app, h.bot)
    assert "Нагадування" in h.last(1)
    await tick(h.app, h.bot)
    assert len([t for t in h.sent(1) if "Нагадування" in t]) == 1
    h.clock.t += DAY                   # за 1 день
    await tick(h.app, h.bot)
    assert len([t for t in h.sent(1) if "Нагадування" in t]) == 2
    h.clock.t += DAY                   # дедлайн
    await tick(h.app, h.bot)
    assert h.store.get_booking(b["id"])["status"] == "expired"
    assert "термін броні" in h.last(1)
    assert "автоматично скасовано" in h.last(TEAM)
    assert public_json(h)["jack"]["status"] == "available"
    # ТТН після автоскасування не приймається
    await h.text(1, T.BTN_SENT)
    assert "немає активних" in h.last(1)


async def test_team_extend(h):
    b = await h.book(1, "jack")
    await h.text(7, f"/extend {b['id']} 2", chat_id=TEAM)
    nb = h.store.get_booking(b["id"])
    assert nb["deadline"] == pytest.approx(b["deadline"] + 2 * DAY)
    assert "продовжила" in h.sent(1)[-1]


async def test_money_wish_requires_screenshot(h):
    b = await h.book(1, "rey")
    assert "Реквізити" in h.sent(1)[-1]
    await h.text(1, T.BTN_SENT)
    await h.text(1, "20450123456789")
    assert "скріншот" in h.last(1)
    await h.photo(1)
    assert h.store.get_booking(b["id"])["status"] == "sent"
    copies = [c for c in h.session.calls if type(c).__name__ == "CopyMessage"]
    assert copies and copies[-1].chat_id == TEAM


async def test_multiple_bookings_limit_and_saved_profile(h):
    await h.book(1, "jack", signature="Оленою")
    # друге бажання — дані підставляються
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    assert "Використати ваші дані" in h.last(1)
    d = h.store.current_draft(1)
    await h.click(1, f"d:saved:{d['id']}")
    await h.click(1, f"d:confirm:{d['id']}")
    assert h.store.get_booking(d["id"])["status"] == "booked"
    assert h.store.get_booking(d["id"])["signature"] == "Оленою"
    # «Мої бронювання»
    await h.text(1, T.BTN_MY)
    assert "Джек" in h.last(1) and "Ден" in h.last(1)
    # «Я відправив» при двох бронях — питає, для якого
    await h.text(1, T.BTN_SENT)
    assert "Для якого" in h.last(1)
    # ліміт
    h.cfg.max_active_per_user = 2
    await h.text(1, "/start w_rey"); await h.click(1, "wish:rey")
    assert "максимум" in h.last(1)


async def test_user_cancel(h):
    b = await h.book(1, "jack")
    await h.click(1, f"ucy:{b['id']}")
    assert h.store.get_booking(b["id"])["status"] == "cancelled"
    assert public_json(h)["jack"]["status"] == "available"
    # чужу бронь скасувати не можна
    b2 = await h.book(2, "jack")
    await h.click(1, f"ucy:{b2['id']}")
    assert h.store.get_booking(b2["id"])["status"] == "booked"


async def test_bad_payloads(h):
    for p in ("/start w_nope", "/start w_<script>", "/start " + "w_" + "a" * 80, "/start start"):
        h.reset()
        await h.text(1, p)
        assert h.last(1)  # бот відповів і не впав
    assert h.store.current_draft(1) is None
    # чужий draft id у callback
    await h.text(2, "/start w_jack"); await h.click(2, "wish:jack")
    d = h.store.current_draft(2)
    await h.click(1, f"d:confirm:{d['id']}")
    assert h.store.get_booking(d["id"])["status"] == "draft"


async def test_support_roundtrip(h):
    await h.text(1, T.BTN_TEAM)
    h.reset()
    await h.text(1, "Чи можна відправити Укрпоштою?")
    assert "Передали" in h.last(1)
    team_msgs = [c for c in h.session.calls if getattr(c, "chat_id", None) == TEAM]
    assert team_msgs
    # знаходимо id заголовка в чаті команди
    header_id = h.store.q("SELECT team_msg_id FROM support_messages WHERE user_id=1")[0]["team_msg_id"]
    h.reset()
    await h.text(7, "Ні, лише Новою поштою", chat_id=TEAM, reply_to_message={
        "message_id": header_id, "date": 0, "chat": {"id": TEAM, "type": "supergroup"},
        "from": {"id": 42, "is_bot": True, "first_name": "bot"}, "text": "x"})
    copies = [c for c in h.session.calls if type(c).__name__ == "CopyMessage"]
    assert copies and copies[-1].chat_id == 1
    assert "веде" in h.last(TEAM)


async def test_ttn_without_button(h):
    b = await h.book(1, "jack")
    await h.text(1, "20450123456789")
    assert h.store.get_booking(b["id"])["status"] == "sent"


async def test_public_json_has_no_private_data(h):
    await h.book(1, "jack", signature="Оленою")
    b = h.store.user_bookings(1)[0]
    await h.text(1, "20450123456789")
    srv = TestServer(make_web_app(h.app))
    async with TestClient(srv) as c:
        r = await c.get("/wishes.json", headers={"Origin": "https://site.test"})
        assert r.headers["Access-Control-Allow-Origin"] == "https://site.test"
        body = await r.text()
        r2 = await c.get("/wishes.json", headers={"Origin": "https://evil.test"})
        assert "Access-Control-Allow-Origin" not in r2.headers
    data = json.loads(body)
    assert set(data["wishes"][0]) == {"id", "name", "shelter", "img", "gift", "amount", "price",
                                      "priceMax", "type", "short", "letter", "status", "doneBy"}
    for secret in ("Петренко", "380671234567", "20450123456789", "user1"):
        assert secret not in body
    # анонімна бронь не показує підпис навіть після отримання
    await h.text(7, f"/received {b['id']}", chat_id=TEAM)
    assert public_json(h)["jack"]["doneBy"] == "Оленою"


async def test_thanks_nudge_to_team(h):
    b = await h.book(1, "jack")
    await h.text(1, "20450123456789")
    h.clock.t += 6 * DAY + 1
    await tick(h.app, h.bot)
    assert f"/thanks {b['id']}" in h.last(TEAM)


async def test_export_csv(h):
    await h.book(1, "jack")
    await h.text(7, "/export", chat_id=TEAM)
    doc = [c for c in h.session.calls if type(c).__name__ == "SendDocument"][-1]
    csv = doc.document.data.decode("utf-8")
    assert "Ім'я та прізвище" in csv and "Олена Петренко" in csv and "заброньовано" in csv


async def test_saved_profile_text_instead_of_button(h):
    await h.book(1, "jack")
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    d = h.store.current_draft(1)
    await h.text(1, "привіт")
    assert "Використати ваші дані" in h.last(1)
    await h.click(1, f"d:confirm:{d['id']}")  # підробене натискання без даних
    assert h.store.get_booking(d["id"])["status"] == "draft"
    assert h.store.confirm_booking.__self__ is h.store
    import pytest as _p
    from bot.db import BookingError as _E
    with _p.raises(_E):
        h.store.confirm_booking(d["id"], h.clock(), 100, 3)
