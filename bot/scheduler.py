"""Фонові задачі: автоскасування, нагадування, чернетки, контроль фото-подяк."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError

from . import keyboards as K
from . import texts as T
from .context import App
from .db import BookingError

log = logging.getLogger(__name__)


async def _send(bot: Bot, app: App, user_id: int, text: str, **kw) -> bool:
    try:
        await bot.send_message(user_id, text, disable_web_page_preview=True, **kw)
        return True
    except TelegramForbiddenError:
        app.store.set_user_blocked(user_id, True)
        log.info("user %s blocked the bot", user_id)
    except TelegramAPIError as ex:
        log.warning("send to %s failed: %s", user_id, ex)
    return False


async def _team(bot: Bot, app: App, text: str) -> None:
    if app.cfg.team_chat_id:
        try:
            await bot.send_message(app.cfg.team_chat_id, text)
        except TelegramAPIError as ex:
            log.error("team notify failed: %s", ex)


async def tick(app: App, bot: Bot) -> None:
    now, day, store = app.now(), app.cfg.day_seconds, app.store

    # 0. Після дати зберігання — знеособлюємо персональні дані (один раз).
    if app.purge_due() and not store.purged():
        n = store.purge_personal_data(now)
        log.info("personal data purged in %s bookings", n)
        await _team(bot, app, f"🧹 Персональні дані учасників видалено ({n} записів).")
        return

    # 1. Автоскасування прострочених броней.
    for b in store.due_expired(now):
        try:
            store.cancel_booking(b["id"], now, "expired")
        except BookingError:
            continue
        w = store.get_wish(b["wish_id"]) or {"name": b["wish_id"], "gift": ""}
        await _send(bot, app, b["user_id"], T.expired(b, w), reply_markup=K.site(app.cfg.site_url))
        await _team(bot, app, f"⌛ Бронь № {b['id']} ({T.e(w['name'])} — {T.e(w['gift'])}, "
                              f"{T.e(b['full_name'])}) автоматично скасовано: минув термін.")

    # 2. Нагадування перед дедлайном (за N «днів»).
    for b in store.booked():
        marks = set(filter(None, (b["reminders_sent"] or "").split(",")))
        due = []
        for d in sorted(app.cfg.remind_before_days, reverse=True):
            mark = f"r{d:g}"
            at = b["deadline"] - d * day
            # не нагадуємо, якщо бронь (або продовження) коротша за інтервал нагадування
            if mark not in marks and now >= at and b["booked_at"] < at:
                due.append(mark)
        if due:
            for m in due:
                store.add_reminder_mark(b["id"], m)
            w = store.get_wish(b["wish_id"])
            await _send(bot, app, b["user_id"], T.reminder(b, w), reply_markup=K.main_menu())

    # 3. Кинуті чернетки.
    remind_after = app.cfg.draft_remind_hours * day / 24
    drop_after = app.cfg.draft_drop_hours * day / 24
    for d in store.stale_drafts(now - remind_after):
        if d["updated_at"] <= now - drop_after:
            store.cancel_draft(d["id"], now, "abandoned")
            continue
        if not d["draft_reminded"]:
            store.set_draft_reminded(d["id"])
            w = store.get_wish(d["wish_id"])
            if w is None:
                continue
            state, _ = store.wish_state(w["id"])
            if state != "available":
                store.cancel_draft(d["id"], now, "taken")
                await _send(bot, app, d["user_id"], T.TAKEN, reply_markup=K.site(app.cfg.site_url))
                continue
            await _send(bot, app, d["user_id"], T.draft_reminder(w), reply_markup=K.ik(
                [(T.BTN_CONTINUE, f"d:continue:{d['id']}")],
                [(T.BTN_OTHER_WISH, "url:" + app.cfg.site_url)]))

    # 4. Фото-подяка не надіслана вчасно — нагадуємо команді.
    for b in store.thanks_overdue(now - app.cfg.thanks_due_days * day):
        store.set_thanks_nudged(b["id"])
        w = store.get_wish(b["wish_id"]) or {"name": b["wish_id"], "gift": ""}
        await _team(bot, app, f"📸 Бронь № {b['id']} ({T.e(w['name'])} — {T.e(w['gift'])}): "
                              f"подарунок відправлено {T.fmt_dt(b['sent_at'])}, а фото-подяки "
                              f"ще немає. Надішліть фото з підписом /thanks {b['id']}")


async def run_scheduler(app: App, bot: Bot, extra=None) -> None:
    while True:
        try:
            await tick(app, bot)
            if extra is not None:
                await extra()
        except Exception:  # noqa: BLE001 — планувальник не має падати
            log.exception("scheduler tick failed")
        await asyncio.sleep(app.cfg.tick_seconds)
