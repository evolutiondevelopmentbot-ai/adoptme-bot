"""Синхронізація з Airtable проти локального фейкового API."""
from aiohttp import web
from aiohttp.test_utils import TestServer

from bot.airtable import AirtableSync
from conftest import TEAM


async def test_push_and_pull(h):
    store = {}

    async def patch(req):
        body = await req.json()
        assert req.headers["Authorization"] == "Bearer tok"
        assert body["performUpsert"]["fieldsToMergeOn"] == ["ID броні"]
        out = []
        for r in body["records"]:
            f = r["fields"]
            store.setdefault(f["ID броні"], {"id": f"rec{f['ID броні']}", "fields": {}})
            store[f["ID броні"]]["fields"].update(f)
            out.append(store[f["ID броні"]])
        return web.json_response({"records": out})

    async def get(req):
        recs = [r for r in store.values()
                if r["fields"].get("Отримано") and r["fields"].get("Статус") == "відправлено"]
        return web.json_response({"records": recs})

    app = web.Application()
    app.router.add_patch("/v0/base/Учасники", patch)
    app.router.add_get("/v0/base/Учасники", get)
    async with TestServer(app) as srv:
        h.cfg.airtable_token, h.cfg.airtable_base = "tok", "base"
        sync = AirtableSync(h.app, h.bot, base_url=str(srv.make_url("/v0")))
        b = await h.book(1, "jack")
        await sync.run_once()
        f = store[b["id"]]["fields"]
        assert f["Статус"] == "заброньовано" and f["Телефон"] == "+380671234567"
        assert not h.store.dirty_bookings()

        await h.text(1, "20450123456789")
        await sync.run_once()
        assert store[b["id"]]["fields"]["ТТН / скрін"] == "20450123456789"

        # команда ставить галочку «Отримано» в Airtable
        store[b["id"]]["fields"]["Отримано"] = True
        await sync.run_once()
        assert h.store.get_booking(b["id"])["status"] == "received"
        assert "отримав ваш подарунок" in h.sent(1)[-1]
        assert "/thanks" in h.last(TEAM)
        await sync.run_once()
        assert store[b["id"]]["fields"]["Статус"] == "отримано (здійснено)"
