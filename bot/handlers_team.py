"""Чат команди: відповіді людям і службові команди."""
from __future__ import annotations

import csv
import io
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import BufferedInputFile, Message

from . import texts as T
from .context import App
from .db import BookingError, load_wishes_file

log = logging.getLogger(__name__)
router = Router(name="team")


class TeamChat(BaseFilter):
    async def __call__(self, msg: Message, app: App) -> bool:
        return bool(app.cfg.team_chat_id) and msg.chat.id == app.cfg.team_chat_id


class TeamAdmin(BaseFilter):
    async def __call__(self, msg: Message, app: App) -> bool:
        ids = app.cfg.team_admin_ids
        return not ids or (msg.from_user is not None and msg.from_user.id in ids)


router.message.filter(TeamChat())


def _id(command: CommandObject) -> tuple[int | None, str]:
    args = (command.args or "").strip().split(maxsplit=1)
    if not args or not args[0].lstrip("№#").isdigit():
        return None, ""
    return int(args[0].lstrip("№#")), (args[1] if len(args) > 1 else "")


async def _tell(bot: Bot, app: App, user_id: int, text: str, **kw) -> bool:
    try:
        await bot.send_message(user_id, text, **kw)
        return True
    except TelegramAPIError as ex:
        log.warning("send to %s failed: %s", user_id, ex)
        return False


@router.message(Command("help", "start"))
async def team_help(msg: Message) -> None:
    await msg.answer(T.TEAM_HELP)


@router.message(Command("bookings"), TeamAdmin())
async def team_bookings(msg: Message, app: App) -> None:
    rows = [b for b in app.store.all_bookings() if b["status"] in ("booked", "sent")]
    if not rows:
        await msg.answer("Активних броней немає.")
        return
    lines = []
    for b in rows:
        st = T.STATUS_LABEL[b["status"]]
        extra = f", дедлайн {T.fmt_dt(b['deadline'])}" if b["status"] == "booked" else \
            (f", ТТН {T.e(b['ttn'])}" if b["ttn"] else ", скрін")
        lines.append(f"№ {b['id']} {T.e(b['wish_name'])} — {T.e(b['gift'])}: "
                     f"{T.e(b['full_name'])}, {st}{extra}")
    text = "\n".join(lines)
    for i in range(0, len(text), 3900):
        await msg.answer(text[i:i + 3900])


@router.message(Command("booking"), TeamAdmin())
async def team_booking(msg: Message, command: CommandObject, app: App) -> None:
    bid, _ = _id(command)
    b = app.store.get_booking(bid) if bid else None
    if not b:
        await msg.answer("Не знайшов бронь. Формат: /booking 12")
        return
    w = app.store.get_wish(b["wish_id"]) or {"name": b["wish_id"], "gift": "", "shelter": ""}
    await msg.answer(
        f"<b>Бронь № {b['id']}</b> — {T.STATUS_LABEL.get(b['status'], b['status'])}\n"
        f"{T.e(w['name'])} ({T.e(w['shelter'])}) — {T.e(w['gift'])}\n"
        f"{T.e(b['full_name'])}, {T.e(b['phone'])}, "
        f"{'@' + T.e(b['username']) if b['username'] else 'id ' + str(b['user_id'])}\n"
        f"{'юрособа: ' + T.e(b['org_name']) if b['person_type'] == 'company' else 'фізособа'}; "
        f"підпис: {'анонімно' if b['anonymous'] else T.e(b['signature'])}\n"
        f"Броньовано: {T.fmt_dt(b['booked_at'])}; дедлайн: {T.fmt_dt(b['deadline'])}\n"
        f"Відправлено: {T.fmt_dt(b['sent_at'])} {('ТТН ' + T.e(b['ttn'])) if b['ttn'] else ''}\n"
        f"Отримано: {T.fmt_dt(b['received_at'])}; подяка: {T.fmt_dt(b['thanked_at'])}")


@router.message(Command("received"), TeamAdmin())
async def team_received(msg: Message, command: CommandObject, app: App, bot: Bot) -> None:
    bid, _ = _id(command)
    if not bid:
        await msg.answer("Формат: /received 12")
        return
    try:
        b = app.store.mark_received(bid, app.now())
    except BookingError as ex:
        await msg.answer(f"Не вийшло: {ex.code}. Перевірте номер і статус (/booking {bid}).")
        return
    w = app.store.get_wish(b["wish_id"])
    await _tell(bot, app, b["user_id"], T.received(w))
    await msg.answer(f"✅ Бронь № {bid}: бажання {T.e(w['name'])} позначено «здійснено». "
                     f"Не забудьте фото-подяку: надішліть фото з підписом /thanks {bid}")


@router.message(Command("thanks"), TeamAdmin())
async def team_thanks(msg: Message, command: CommandObject, app: App, bot: Bot) -> None:
    bid, custom = _id(command)
    photo = msg.photo or (msg.reply_to_message.photo if msg.reply_to_message else None)
    if not bid or not photo:
        await msg.answer("Надішліть фото з підписом <code>/thanks 12</code> "
                         "або дайте відповідь на фото командою /thanks 12. "
                         "Після номера можна додати свій текст подяки.")
        return
    b = app.store.get_booking(bid)
    if not b or b["status"] not in ("sent", "received"):
        await msg.answer("Подяку можна надіслати лише для відправленої/отриманої броні.")
        return
    if b["status"] == "sent":
        b = app.store.mark_received(bid, app.now())
    w = app.store.get_wish(b["wish_id"])
    try:
        await bot.send_photo(b["user_id"], photo[-1].file_id,
                             caption=T.animal_thanks(w, custom)[:1024])
    except TelegramAPIError as ex:
        await msg.answer(f"Не вдалося надіслати людині: {T.e(ex)}")
        return
    app.store.mark_thanked(bid, app.now())
    await msg.answer(f"💌 Подяку від {T.e(w['name'])} надіслано (бронь № {bid}).")


@router.message(Command("extend"), TeamAdmin())
async def team_extend(msg: Message, command: CommandObject, app: App, bot: Bot) -> None:
    bid, rest = _id(command)
    try:
        days = float(rest.split()[0].replace(",", ".")) if rest else 0
    except ValueError:
        days = 0
    if not bid or not (0 < days <= 30):
        await msg.answer("Формат: /extend 12 2 (продовжити бронь № 12 на 2 дні)")
        return
    try:
        b = app.store.extend(bid, app.now(), int(days * app.cfg.day_seconds))
    except BookingError as ex:
        await msg.answer(f"Не вийшло: {ex.code}")
        return
    w = app.store.get_wish(b["wish_id"])
    await _tell(bot, app, b["user_id"],
                f"⏳ Команда продовжила бронь № {bid} ({T.e(w['name'])}). "
                f"Новий дедлайн: <b>{T.fmt_dt(b['deadline'])}</b>.")
    await msg.answer(f"Бронь № {bid} продовжено до {T.fmt_dt(b['deadline'])}.")


@router.message(Command("cancel"), TeamAdmin())
async def team_cancel(msg: Message, command: CommandObject, app: App, bot: Bot) -> None:
    bid, _ = _id(command)
    if not bid:
        await msg.answer("Формат: /cancel 12")
        return
    try:
        b = app.store.cancel_booking(bid, app.now(), "team")
    except BookingError as ex:
        await msg.answer(f"Не вийшло: {ex.code}")
        return
    w = app.store.get_wish(b["wish_id"])
    await _tell(bot, app, b["user_id"],
                f"Бронь № {bid} ({T.e(w['name'])}, «{T.e(w['gift'])}») скасовано командою. "
                "Якщо це помилка — напишіть нам.")
    await msg.answer(f"Бронь № {bid} скасовано, бажання знову вільне.")


@router.message(Command("sign"), TeamAdmin())
async def team_sign(msg: Message, command: CommandObject, app: App) -> None:
    bid, text = _id(command)
    if not bid or not text:
        await msg.answer("Формат: /sign 12 Оленою з Києва  (або /sign 12 - для анонімно)")
        return
    text = "" if text.strip() == "-" else text.strip()[:60]
    app.store.set_signature(bid, text, app.now())
    await msg.answer(f"Підпис для броні № {bid}: {T.e(text) or 'анонімно'}")


EXPORT_COLUMNS = [
    ("ID броні", "id"), ("Ім'я та прізвище", "full_name"), ("Телефон", "phone"),
    ("Telegram id", "user_id"), ("Telegram username", "username"), ("Тип", "person_type"),
    ("Організація", "org_name"), ("Формат", "anonymous"), ("Підпис для сайту", "signature"),
    ("Бажання (id)", "wish_id"), ("Тваринка", "wish_name"), ("Подарунок", "gift"),
    ("Притулок", "shelter"), ("Дата броні", "booked_at"), ("Дедлайн", "deadline"),
    ("ТТН", "ttn"), ("Скрін", "proof_file_id"), ("Відправлено", "sent_at"),
    ("Отримано", "received_at"), ("Подяка", "thanked_at"), ("Статус", "status"),
]
STATUS_UA = {"booked": "заброньовано", "sent": "відправлено", "received": "отримано (здійснено)",
             "cancelled": "скасовано", "expired": "скасовано (термін)"}


def export_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow([c for c, _ in EXPORT_COLUMNS])
    for b in rows:
        out = []
        for _, k in EXPORT_COLUMNS:
            v = b.get(k)
            if k.endswith("_at") or k == "deadline":
                v = T.fmt_dt(v) if v else ""
            elif k == "person_type":
                v = {"company": "юрособа", "person": "фізособа"}.get(v, "")
            elif k == "anonymous":
                v = "анонімно" if v else "з ім'ям"
            elif k == "status":
                v = STATUS_UA.get(v, v)
            elif k == "proof_file_id":
                v = "є (у чаті команди)" if v else ""
            elif isinstance(v, str) and v[:1] in "=+-@":
                v = "'" + v  # захист від формул у таблицях
            out.append(v if v is not None else "")
        wr.writerow(out)
    return ("﻿" + buf.getvalue()).encode("utf-8")


@router.message(Command("export"), TeamAdmin())
async def team_export(msg: Message, app: App) -> None:
    data = export_csv(app.store.all_bookings())
    await msg.answer_document(BufferedInputFile(data, filename="bookings.csv"),
                              caption="Усі бронювання (без чернеток).")


@router.message(Command("reload"), TeamAdmin())
async def team_reload(msg: Message, app: App) -> None:
    try:
        n = app.store.load_wishes(load_wishes_file(app.cfg.wishes_path))
    except Exception as ex:  # noqa: BLE001 — показуємо помилку команді
        await msg.answer(f"Помилка в файлі бажань: {T.e(ex)}")
        return
    from .db import Shelters
    app.shelters = Shelters.load(app.cfg.shelters_path)
    await msg.answer(f"Каталог оновлено: {n} бажань.")


@router.message(F.reply_to_message)
async def team_reply(msg: Message, app: App, bot: Bot) -> None:
    """Відповідь (reply) на повідомлення людини -> копія людині."""
    if msg.reply_to_message.from_user is None or not msg.reply_to_message.from_user.is_bot:
        return
    uid = app.store.support_user(msg.reply_to_message.message_id)
    if uid is None or (msg.text or "").startswith("/"):
        return
    try:
        await bot.copy_message(uid, msg.chat.id, msg.message_id)
    except TelegramAPIError as ex:
        await msg.reply(f"Не вдалося доставити: {T.e(ex)}")
        return
    # Людина може одразу відповісти — її наступне повідомлення піде в чат команди.
    app.store.set_state(uid, "ask_team")
    owner, new = app.store.claim_support(uid, msg.from_user.id, msg.from_user.full_name)
    if new:
        await msg.reply(f"✅ Доставлено. Цю розмову веде {T.e(owner['owner_name'])}.")
    elif owner["owner_id"] != msg.from_user.id:
        await msg.reply(f"✅ Доставлено. (Розмову веде {T.e(owner['owner_name'])}.)")
    else:
        await msg.reply("✅ Доставлено.")
