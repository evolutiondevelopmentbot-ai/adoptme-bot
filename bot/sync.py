"""Звідки береться каталог бажань: Airtable «Бажання» або файл data/wishes.json."""
from __future__ import annotations

from .catalog import from_file
from .context import App


async def reload_catalog(app: App) -> tuple[int, list[str]]:
    if app.airtable is not None and app.cfg.airtable_wishes_enabled:
        async with app.airtable.session() as s:
            return await app.airtable.load_wishes(s)
    wishes = from_file(app.cfg.wishes_path)
    return app.store.load_wishes(wishes), []
