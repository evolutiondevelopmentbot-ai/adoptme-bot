"""Публічний JSON для сайту: GET /wishes.json

Віддає лише публічні поля бажань. CORS дозволено тільки доменам із CORS_ORIGINS.
"""
from __future__ import annotations

import json

from aiohttp import web

from .context import App


def make_web_app(app: App) -> web.Application:
    async def wishes(request: web.Request) -> web.Response:
        body = json.dumps({"wishes": app.store.public_wishes(), "updatedAt": int(app.now())},
                          ensure_ascii=False)
        resp = web.Response(text=body, content_type="application/json", charset="utf-8")
        resp.headers["Cache-Control"] = "public, max-age=30"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        origin = request.headers.get("Origin", "").rstrip("/")
        if origin and origin in app.cfg.cors_origins:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
        return resp

    async def health(_: web.Request) -> web.Response:
        return web.Response(text="ok")

    w = web.Application()
    w.router.add_get("/wishes.json", wishes)
    w.router.add_get("/health", health)
    return w
