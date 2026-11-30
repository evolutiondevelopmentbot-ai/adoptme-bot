import json
import threading

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot import texts as T
from bot.context import end_of_day
from bot.db import BookingError, Store
from bot.scheduler import tick
from bot.web import make_web_app
from conftest import DAY, TEAM, public_json

HOUR = 3600


async def fill_draft(h, uid, d, phone="067 123 45 67"):
    """Згода + дані + анонімно (для чернетки, яку вже створено)."""
    await h.click(uid, f"d:agree:{d['id']}")
    await h.text(uid, "Олена Петренко")
    await h.text(uid, phone)
    await h.click(uid, f"d:type:{d['id']}:person")
    await h.click(uid, f"d:pub:{d['id']}:anon")


async def test_happy_path_item(h):
    b = await h.book(1, "jack", signature="Оленою з Києва")
    assert b["status"] == "booked"
    assert b["phone"] == "+380671234567" and b["consent_at"]
    assert b["deadline"] == pytest.approx(h.clock() + 3 * DAY)
    msg = h.sent(1)[-1]
    assert "Бажання заброньоване" in msg and "Гостомель" in msg and "ТЕСТ Отримувач" in msg
    assert public_json(h)["jack"]["status"] == "booked"

    h.reset()
    await h.text(1, T.BTN_SENT)
    assert "ТТН" in h.last(1)
    await h.text(1, "12345")
    assert "14 цифр" in h.last(1)
    await h.text(1, "2045 0123 4567 89")
    b = h.store.get_booking(b["id"])
    assert b["status"] == "sent" and b["ttn"] == "20450123456789"
    assert "Дякуємо" in h.sent(1)[-1]

    await h.text(7, f"/received {b['id']}", chat_id=TEAM)
    pub = public_json(h)["jack"]
    assert pub["status"] == "done" and pub["doneBy"] == "Оленою з Києва"


async def test_consent_comes_before_personal_data(h):
    await h.text(1, "/start w_jack")
    await h.click(1, "wish:jack")
    assert "АДОПТМІ ДЕЙС" in h.last(1) and "31.01.2027" in h.last(1)
    d = h.store.current_draft(1)
    assert d["step"] == "consent"
    await h.text(1, "Олена Петренко")          # без згоди ім'я не приймається
    assert h.store.get_booking(d["id"])["full_name"] == ""
    await h.click(1, f"d:agree:{d['id']}")
    assert "ім'я та прізвище" in h.last(1)
    # повторна бронь — згода вже є, одразу пропонуємо збережені дані
    await h.text(1, "Олена Петренко"); await h.text(1, "0671234567")
    await h.click(1, f"d:type:{d['id']}:person"); await h.click(1, f"d:pub:{d['id']}:anon")
    await h.click(1, f"d:confirm:{d['id']}")
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    assert "Використати ваші дані" in h.last(1)


async def test_double_booking_second_gets_refusal(h):
    await h.text(1, "/start w_jack"); await h.click(1, "wish:jack")
    await h.text(2, "/start w_jack"); await h.click(2, "wish:jack")
    d1, d2 = h.store.current_draft(1), h.store.current_draft(2)
    await fill_draft(h, 1, d1)
    await fill_draft(h, 2, d2)
    await h.click(1, f"d:confirm:{d1['id']}")
    h.reset()
    await h.click(2, f"d:confirm:{d2['id']}")
    assert any("таємний чарівник" in t for t in h.sent(2))
    assert h.store.get_booking(d1["id"])["status"] == "booked"
    assert h.store.get_booking(d2["id"])["status"] == "cancelled"
    h.reset()
    await h.text(3, "/start w_jack")
    assert "таємний чарівник" in h.last(3)


def test_double_booking_two_processes(h):
    """20 окремих з'єднань з базою (як 20 процесів) бронюють одне бажання одночасно."""
    now = h.clock()
    drafts = []
    for uid in range(100, 120):
        s = Store(h.cfg.db_path)
        d = s.start_draft(uid, "", "den", now)
        s.update_draft(d["id"], now, full_name="A B", phone="+380500000000", anonymous=1,
                       consent_at=now)
        drafts.append((s, d["id"]))
    ok, taken = [], []
    barrier = threading.Barrier(len(drafts))

    def go(s, bid):
        barrier.wait()
        try:
            s.confirm_booking(bid, now, 3 * DAY, 3)
            ok.append(bid)
        except BookingError as ex:
            taken.append(ex.code)

    th = [threading.Thread(target=go, args=x) for x in drafts]
    [t.start() for t in th]
    [t.join() for t in th]
    assert len(ok) == 1 and len(taken) == 19 and set(taken) == {"taken"}


async def test_draft_does_not_hold_and_reminds(h):
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    d = h.store.current_draft(1)
    await h.click(1, f"d:agree:{d['id']}")
    await h.text(1, "Іван Іваненко")
    assert public_json(h)["den"]["status"] == "available"
    h.clock.t += 3 * HOUR
    h.reset()
    await tick(h.app, h.bot)
    assert "бронь недійсна" in h.last(1)
    await tick(h.app, h.bot)
    assert len(h.sent(1)) == 1
    await h.book(2, "den")
    await h.click(1, f"d:continue:{d['id']}")
    await h.contact(1, "+380501112233")
    await h.click(1, f"d:type:{d['id']}:person")
    await h.click(1, f"d:pub:{d['id']}:anon")
    h.reset()
    await h.click(1, f"d:confirm:{d['id']}")
    assert any("таємний чарівник" in t for t in h.sent(1))
    await h.text(3, "/start w_jack"); await h.click(3, "wish:jack")
    h.clock.t += 49 * HOUR
    await tick(h.app, h.bot)
    assert h.store.current_draft(3) is None


async def test_reminders_and_auto_cancel_3_days(h):
    b = await h.book(1, "jack")
    h.reset()
    h.clock.t += 2 * DAY + 60                 # за добу до дедлайну
    await tick(h.app, h.bot)
    assert "Нагадування" in h.last(1)
    await tick(h.app, h.bot)
    assert len([t for t in h.sent(1) if "Нагадування" in t]) == 1
    h.clock.t += DAY - 3 * HOUR               # за 3 години
    await tick(h.app, h.bot)
    assert len([t for t in h.sent(1) if "Нагадування" in t]) == 2
    h.clock.t += 3 * HOUR                     # дедлайн
    await tick(h.app, h.bot)
    assert h.store.get_booking(b["id"])["status"] == "expired"
    assert "термін броні" in h.last(1)
    assert public_json(h)["jack"]["status"] == "available"
    await h.text(1, T.BTN_SENT)
    assert "немає активних" in h.last(1)


async def test_wish_without_delivery_is_hidden_and_not_bookable(h):
    assert "tom" not in public_json(h)
    await h.text(1, "/start w_tom")
    assert "ще готуємо" in h.last(1)
    await h.click(1, "wish:tom")              # підроблене натискання
    assert h.store.current_draft(1) is None


async def test_species_in_json(h):
    pub = public_json(h)
    assert pub["jack"]["species"] == "dog" and pub["rey"]["species"] == "cat"


async def test_booking_closes(h):
    await h.book(1, "jack")
    h.cfg.booking_closes = "2026-12-15"
    h.clock.t = end_of_day("2026-12-15") + 10
    h.reset()
    await h.text(2, "/start w_den")
    assert h.sent(2)[0] == "Акція завершена, дякуємо! 💛"
    await h.text(2, "/start")
    assert "Акція завершена" in h.last(2)
    # людина з бронню отримує ще й меню, щоб надіслати ТТН
    await h.text(1, "/start")
    assert "ваші броні діють" in h.last(1)


async def test_support_is_a_link(h):
    await h.text(1, T.BTN_TEAM)
    assert "@adoptme_help" in h.last(1)
    rm = h.session.calls[-1].reply_markup
    assert rm.inline_keyboard[0][0].url == "https://t.me/adoptme_help"
    # наступне повідомлення НЕ пересилається в чат команди
    h.reset()
    await h.text(1, "питання")
    assert not [c for c in h.session.calls if getattr(c, "chat_id", None) == TEAM]


async def test_money_wish_requires_screenshot(h):
    b = await h.book(1, "rey")
    assert "Реквізити" in h.sent(1)[-1] and "IBAN" in h.sent(1)[-1]
    await h.text(1, T.BTN_SENT)
    await h.text(1, "20450123456789")
    assert "скріншот" in h.last(1)
    await h.photo(1)
    b = h.store.get_booking(b["id"])
    assert b["status"] == "sent" and b["proof_file_id"] == "PHOTO1"


async def test_multiple_bookings_limit_and_saved_profile(h):
    await h.book(1, "jack", signature="Оленою")
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    assert "Використати ваші дані" in h.last(1)
    d = h.store.current_draft(1)
    await h.click(1, f"d:saved:{d['id']}")
    await h.click(1, f"d:confirm:{d['id']}")
    assert h.store.get_booking(d["id"])["status"] == "booked"
    assert h.store.get_booking(d["id"])["signature"] == "Оленою"
    await h.text(1, T.BTN_MY)
    assert "Джек" in h.last(1) and "Ден" in h.last(1)
    await h.text(1, T.BTN_SENT)
    assert "Для якого" in h.last(1)
    h.cfg.max_active_per_user = 2
    await h.text(1, "/start w_rey"); await h.click(1, "wish:rey")
    assert "максимум" in h.last(1)


async def test_user_cancel(h):
    b = await h.book(1, "jack")
    await h.click(1, f"ucy:{b['id']}")
    assert h.store.get_booking(b["id"])["status"] == "cancelled"
    assert public_json(h)["jack"]["status"] == "available"
    b2 = await h.book(2, "jack")
    await h.click(1, f"ucy:{b2['id']}")
    assert h.store.get_booking(b2["id"])["status"] == "booked"


async def test_bad_payloads(h):
    for p in ("/start w_nope", "/start w_<script>", "/start " + "w_" + "a" * 80, "/start start"):
        h.reset()
        await h.text(1, p)
        assert h.last(1)
    assert h.store.current_draft(1) is None
    await h.text(2, "/start w_jack"); await h.click(2, "wish:jack")
    d = h.store.current_draft(2)
    await h.click(1, f"d:confirm:{d['id']}")
    assert h.store.get_booking(d["id"])["status"] == "draft"


async def test_saved_profile_text_instead_of_button(h):
    await h.book(1, "jack")
    await h.text(1, "/start w_den"); await h.click(1, "wish:den")
    d = h.store.current_draft(1)
    await h.text(1, "привіт")
    assert "Використати ваші дані" in h.last(1)
    await h.click(1, f"d:confirm:{d['id']}")
    assert h.store.get_booking(d["id"])["status"] == "draft"
    with pytest.raises(BookingError):
        h.store.confirm_booking(d["id"], h.clock(), 100, 3)


async def test_ttn_without_button(h):
    b = await h.book(1, "jack")
    await h.text(1, "20450123456789")
    assert h.store.get_booking(b["id"])["status"] == "sent"


async def test_public_json_has_no_private_data(h):
    b = await h.book(1, "jack", signature="Оленою")
    await h.text(1, "20450123456789")
    srv = TestServer(make_web_app(h.app))
    async with TestClient(srv) as c:
        r = await c.get("/wishes.json", headers={"Origin": "https://site.test"})
        assert r.headers["Access-Control-Allow-Origin"] == "https://site.test"
        body = await r.text()
        r2 = await c.get("/wishes.json", headers={"Origin": "https://evil.test"})
        assert "Access-Control-Allow-Origin" not in r2.headers
    data = json.loads(body)
    assert set(data["wishes"][0]) == {"id", "name", "species", "shelter", "img", "gift", "amount",
                                      "price", "priceMax", "type", "short", "letter", "status",
                                      "doneBy"}
    for secret in ("Петренко", "380671234567", "20450123456789", "user1", "ТЕСТ Отримувач",
                   "IBAN"):
        assert secret not in body
    await h.text(7, f"/received {b['id']}", chat_id=TEAM)
    assert public_json(h)["jack"]["doneBy"] == "Оленою"


async def test_thanks_nudge(h):
    b = await h.book(1, "jack")
    await h.text(1, "20450123456789")
    h.clock.t += 6 * DAY + 1
    await tick(h.app, h.bot)
    assert h.store.get_booking(b["id"])["thanks_nudged"] == 1


async def test_purge_after_retention(h):
    b = await h.book(1, "jack", signature="Оленою")
    await h.text(1, "20450123456789")
    await h.text(7, f"/received {b['id']}", chat_id=TEAM)
    await h.book(2, "den")
    h.clock.t = end_of_day("2027-01-31") + 1
    await tick(h.app, h.bot)
    for row in h.store.all_bookings(include_drafts=True):
        assert row["full_name"] == "" and row["phone"] == "" and row["user_id"] == 0
    assert h.store.q("SELECT COUNT(*) n FROM users")[0]["n"] == 0
    # сайт і далі показує «здійснено Оленою» (людина сама погодилась на підпис)
    assert public_json(h)["jack"]["doneBy"] == "Оленою"
    assert h.store.purged()


async def test_export_csv(h):
    await h.book(1, "jack")
    await h.text(7, "/export", chat_id=TEAM)
    doc = [c for c in h.session.calls if type(c).__name__ == "SendDocument"][-1]
    csv = doc.document.data.decode("utf-8")
    assert "Ім'я та прізвище" in csv and "Олена Петренко" in csv and "заброньовано" in csv
