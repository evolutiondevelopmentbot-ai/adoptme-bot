"""Точка входу: python -m bot.main

Запускає одночасно: Telegram-бот (long polling), планувальник і HTTP-сервер з JSON для сайту.
ВАЖЛИВО: бот має працювати в ОДНОМУ екземплярі.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiohttp import web

from . import handlers_team, handlers_user
from .airtable import AirtableSync
from .config import load_config
from .context import App
from .db import Shelters, Store, load_wishes_file
from .scheduler import run_scheduler
from .web import make_web_app


def build_dispatcher(app: App) -> Dispatcher:
    dp = Dispatcher()
    dp["app"] = app
    dp.include_router(handlers_team.router)
    dp.include_router(handlers_user.router)
    return dp


def build_app() -> App:
    cfg = load_config()
    store = Store(cfg.db_path)
    store.load_wishes(load_wishes_file(cfg.wishes_path))
    return App(cfg=cfg, store=store, shelters=Shelters.load(cfg.shelters_path))


async def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = build_app()
    if not app.cfg.bot_token:
        sys.exit("BOT_TOKEN не задано (див. .env.example)")
    bot = Bot(app.cfg.bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = build_dispatcher(app)

    runner = web.AppRunner(make_web_app(app))
    await runner.setup()
    await web.TCPSite(runner, app.cfg.http_host, app.cfg.http_port).start()
    logging.info("JSON: http://%s:%s/wishes.json", app.cfg.http_host, app.cfg.http_port)

    extra = None
    if app.cfg.airtable_enabled:
        extra = AirtableSync(app, bot).run_once
        logging.info("Airtable sync enabled")
    sched = asyncio.create_task(run_scheduler(app, bot, extra))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        sched.cancel()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
