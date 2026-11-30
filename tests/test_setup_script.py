"""Схема з scripts/airtable_setup.py збігається з колонками, які читає/пише бот."""
from aiohttp import web
from aiohttp.test_utils import TestServer

from bot import airtable as A
from bot.catalog import AT
from scripts import airtable_setup as S

SAMPLE = {"id": 1, "full_name": "", "phone": "", "username": "", "user_id": 1,
          "person_type": "", "org_name": "", "anonymous": 1, "signature": "", "wish_id": "x",
          "wish_name": "", "gift": "", "shelter": "", "booked_at": 1, "deadline": 1, "ttn": "",
          "sent_at": None, "status": "booked", "thanked_at": None, "thanks_nudged": 0,
          "purged_at": 1}


def test_column_names_match():
    wishes = {f["name"] for f in S.WISHES}
    bookings = {f["name"] for f in S.BOOKINGS}
    assert set(AT.values()) <= wishes
    assert set(A.to_fields(SAMPLE)) <= bookings
    assert {A.F_RECEIVED, A.F_THANKS_PHOTO, A.F_CANCEL, A.F_EXTEND, A.F_SIGN_EDIT,
            A.F_PROOF} <= bookings
    status_choices = {c["name"] for f in S.BOOKINGS if f["name"] == "Статус"
                      for c in f["options"]["choices"]}
    assert set(A.STATUS_UA.values()) == status_choices


async def test_setup_creates_missing(monkeypatch):
    created, added = [], []

    async def tables(req):
        return web.json_response({"tables": [{"id": "tbl1", "name": "Бажання",
                                              "fields": [{"name": "id"}]}]})

    async def new_table(req):
        created.append((await req.json())["name"])
        return web.json_response({})

    async def new_field(req):
        added.append((await req.json())["name"])
        return web.json_response({})

    app = web.Application()
    app.router.add_get("/v0/meta/bases/b/tables", tables)
    app.router.add_post("/v0/meta/bases/b/tables", new_table)
    app.router.add_post("/v0/meta/bases/b/tables/tbl1/fields", new_field)
    async with TestServer(app) as srv:
        monkeypatch.setattr(S, "API", str(srv.make_url("/v0")))
        await S.setup("b", "t")
    assert created == ["Учасники"]
    assert len(added) == len(S.WISHES) - 1 and "id" not in added
