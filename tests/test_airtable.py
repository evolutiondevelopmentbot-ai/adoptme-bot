"""Airtable проти локального фейкового API: каталог, дзеркало броней, дії команди."""
import base64

from aiohttp import web
from aiohttp.test_utils import TestServer

from bot.airtable import AirtableSync
from conftest import DAY

from conftest import public_json as pj

WISHES = [
    {"id": "recW1", "fields": {"id": "jack", "Ім'я тваринки": "Джек", "Вид": "собака",
                               "Притулок": "Gostomel Shelter", "Фото (шлях на сайті)": "img/jack.jpg",
                               "Подарунок": "Дрова", "Кількість": "2 м³", "Ціна, грн": 2500,
                               "Тип": "річ", "НП місто": "Гостомель", "НП відділення": "№1",
                               "НП отримувач": "Іван", "НП телефон": "+380501112233",
                               "Опубліковано": True}},
    {"id": "recW2", "fields": {"id": "murka", "Ім'я тваринки": "Мурка", "Вид": "кішка",
                               "Притулок": "Котодім", "Подарунок": "Корм", "Тип": "річ",
                               "Опубліковано": True}},  # без НП -> не публікується
    {"id": "recW3", "fields": {"id": "bad id!", "Ім'я тваринки": "X", "Притулок": "Y",
                               "Подарунок": "Z", "Опубліковано": True}},  # помилка
    {"id": "recW4", "fields": {}},  # порожній рядок
]


class FakeAirtable:
    def __init__(self):
        self.rows = {}        # ID броні -> {"id": rec, "fields": {...}}
        self.uploads = []
        app = web.Application()
        app.router.add_get("/v0/base/Бажання", self.wishes)
        app.router.add_patch("/v0/base/Учасники", self.patch)
        app.router.add_get("/v0/base/Учасники", self.list)
        app.router.add_post("/content/base/{rec}/{field}/uploadAttachment", self.upload)
        app.router.add_get("/files/thanks.jpg", self.photo)
        self.app = app

    async def wishes(self, req):
        assert req.headers["Authorization"] == "Bearer tok"
        return web.json_response({"records": WISHES})

    async def patch(self, req):
        body = await req.json()
        assert body["performUpsert"]["fieldsToMergeOn"] == ["ID броні"]
        out = []
        for r in body["records"]:
            f = r["fields"]
            row = self.rows.setdefault(f["ID броні"], {"id": f"rec{f['ID броні']}", "fields": {}})
            row["fields"].update(f)          # upsert = merge: колонки команди не чіпаються
            out.append(row)
        return web.json_response({"records": out})

    async def list(self, req):
        assert "filterByFormula" in req.query
        team = ("Отримано", "Скасувати", "Продовжити до", "Підпис (правка)", "Фото подяки")
        recs = [r for r in self.rows.values() if any(r["fields"].get(k) for k in team)]
        return web.json_response({"records": recs})

    async def upload(self, req):
        body = await req.json()
        self.uploads.append((req.match_info["rec"], req.match_info["field"],
                             base64.b64decode(body["file"])))
        return web.json_response({"id": req.match_info["rec"], "fields": {}})

    async def photo(self, req):
        return web.Response(body=b"JPEGDATA", content_type="image/jpeg")


async def make(h, srv):
    h.cfg.airtable_token, h.cfg.airtable_base = "tok", "base"
    return AirtableSync(h.app, h.bot, base_url=str(srv.make_url("/v0")),
                        content_url=str(srv.make_url("/content")))


async def test_catalog_from_airtable(h):
    fake = FakeAirtable()
    async with TestServer(fake.app) as srv:
        sync = await make(h, srv)
        async with sync.session() as s:
            n, errors = await sync.load_wishes(s)
    assert n == 2 and len(errors) == 1 and "bad id" in errors[0]
    pub = pj(h)
    assert set(pub) == {"jack"}                 # rey/den/tom з файлу вимкнено, murka без НП
    assert pub["jack"]["species"] == "dog"
    assert "Помилк" in h.last(-100500) or "помилками" in h.last(-100500)


async def test_bookings_mirror_and_team_actions(h):
    fake = FakeAirtable()
    async with TestServer(fake.app) as srv:
        sync = await make(h, srv)
        b = await h.book(1, "jack")
        await sync.run_once()
        f = fake.rows[b["id"]]["fields"]
        assert f["Статус"] == "заброньовано" and f["Телефон"] == "+380671234567"
        assert f["Дедлайн"].endswith("Z")
        assert not h.store.dirty_bookings()

        # Команда продовжує бронь на дату
        fake.rows[b["id"]]["fields"]["Продовжити до"] = "2030-01-01"
        await sync.run_once()
        nb = h.store.get_booking(b["id"])
        assert nb["deadline"] > b["deadline"] + DAY
        assert "продовжила" in h.sent(1)[-1]
        await sync.run_once()  # повторно не продовжує й не пише людині
        assert sum("продовжила" in t for t in h.sent(1)) == 1

        await h.text(1, "20450123456789")
        await sync.run_once()
        assert fake.rows[b["id"]]["fields"]["ТТН"] == "20450123456789"

        # Отримано -> «здійснено», людині повідомлення
        fake.rows[b["id"]]["fields"]["Отримано"] = True
        await sync.run_once()
        assert h.store.get_booking(b["id"])["status"] == "received"
        assert pj(h)["jack"]["status"] == "done"
        assert "отримав ваш подарунок" in h.sent(1)[-1]

        # Фото подяки -> фото людині від імені тваринки, рівно один раз
        fake.rows[b["id"]]["fields"]["Фото подяки"] = [
            {"url": str(srv.make_url("/files/thanks.jpg")), "filename": "thanks.jpg"}]
        await sync.run_once()
        await sync.run_once()
        photos = [c for c in h.session.calls if type(c).__name__ == "SendPhoto" and c.chat_id == 1
                  and "Привіт" in (c.caption or "")]
        assert len(photos) == 1 and "Джек" in photos[0].caption
        assert photos[0].photo.data == b"JPEGDATA"
        assert fake.rows[b["id"]]["fields"]["Подяку надіслано"]

        # Правка підпису командою
        fake.rows[b["id"]]["fields"]["Підпис (правка)"] = "родиною Петренків"
        await sync.run_once()
        assert pj(h)["jack"]["doneBy"] == "родиною Петренків"


async def test_team_cancel_and_screenshot_upload(h):
    fake = FakeAirtable()
    async with TestServer(fake.app) as srv:
        sync = await make(h, srv)
        h.cfg.airtable_wishes_enabled = False      # каталог із файлу (там є грошове бажання)
        b = await h.book(1, "rey")
        await h.text(1, "📦 Я відправив(-ла) подарунок")
        await h.photo(1)
        await sync.run_once()
        assert fake.uploads == [(f"rec{b['id']}", "Скрін переказу", b"SCREENSHOT-BYTES")]
        await sync.run_once()
        assert len(fake.uploads) == 1               # не дублюється

        b2 = await h.book(2, "jack")
        await sync.run_once()
        fake.rows[b2["id"]]["fields"]["Скасувати"] = True
        await sync.run_once()
        assert h.store.get_booking(b2["id"])["status"] == "cancelled"
        assert "скасовано командою" in h.sent(2)[-1]
        assert pj(h)["jack"]["status"] == "available"
        await sync.run_once()
        assert fake.rows[b2["id"]]["fields"]["Статус"] == "скасовано"
