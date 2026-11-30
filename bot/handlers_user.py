"""Сценарій дарувальника (особисті повідомлення боту)."""
from __future__ import annotations

import logging
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from . import keyboards as K
from . import texts as T
from .context import App
from .db import BookingError, bookable

log = logging.getLogger(__name__)
router = Router(name="user")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")

WISH_ID_RE = re.compile(r"^w_([A-Za-z0-9_-]{1,62})$")
LINK_RE = re.compile(r"(https?://|www\.|t\.me|@|\.com|\.ua)", re.I)
CTRL_RE = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")


# ---------- допоміжне ----------

class Reply:
    """Відповідь на натискання кнопки. Працює і тоді, коли повідомлення з кнопкою
    старше 48 год (Telegram віддає його як InaccessibleMessage без методів)."""

    def __init__(self, bot: Bot, cq: CallbackQuery):
        self.bot, self.chat_id = bot, cq.from_user.id
        self.message_id = cq.message.message_id if cq.message else None

    async def answer(self, text: str, **kw):
        return await self.bot.send_message(self.chat_id, text, **kw)

    async def answer_photo(self, photo, **kw):
        return await self.bot.send_photo(self.chat_id, photo, **kw)

    async def edit_reply_markup(self, reply_markup=None):
        if self.message_id:
            try:
                await self.bot.edit_message_reply_markup(chat_id=self.chat_id,
                                                         message_id=self.message_id,
                                                         reply_markup=reply_markup)
            except TelegramBadRequest:
                pass

    async def edit_text(self, text: str, **kw):
        try:
            await self.bot.edit_message_text(text, chat_id=self.chat_id,
                                             message_id=self.message_id, **kw)
        except TelegramBadRequest:
            await self.answer(text, **kw)


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", CTRL_RE.sub("", s or "")).strip()


def normalize_phone(raw: str) -> str | None:
    raw = (raw or "").strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 12 and digits.startswith("380"):
        return "+" + digits
    if len(digits) == 10 and digits.startswith("0"):
        return "+38" + digits
    if raw.startswith("+") and 10 <= len(digits) <= 15:
        return "+" + digits
    return None


def normalize_ttn(raw: str) -> str | None:
    digits = re.sub(r"[\s-]", "", raw or "")
    return digits if digits.isdigit() and len(digits) == 14 else None


def username_of(m: Message | CallbackQuery) -> str:
    return (m.from_user.username or "") if m.from_user else ""


async def send_wish_card(msg: Message, app: App, w: dict, markup=None, extra: str = "") -> None:
    caption = T.wish_card(w) + (("\n\n" + extra) if extra else "")
    url = app.img_url(w.get("img", ""))
    if url and len(caption) <= 1024:
        try:
            await msg.answer_photo(url, caption=caption, reply_markup=markup)
            return
        except TelegramBadRequest as ex:  # фото недоступне — не ламаємо сценарій
            log.warning("photo failed for %s: %s", w["id"], ex)
    await msg.answer(caption, reply_markup=markup, disable_web_page_preview=True)


async def notify_team(bot: Bot, app: App, text: str, **kw) -> Message | None:
    if not app.cfg.team_chat_id:
        return None
    try:
        return await bot.send_message(app.cfg.team_chat_id, text, **kw)
    except TelegramAPIError as ex:
        log.error("team notify failed: %s", ex)
        return None


async def show_menu(msg: Message, text: str = "Меню 👇") -> None:
    await msg.answer(text, reply_markup=K.main_menu())


async def closed_reply(msg: Message, app: App, uid: int) -> None:
    """Акція завершена: подяка + сайт; якщо є чинні броні — меню для них."""
    await msg.answer(T.BOOKING_CLOSED, reply_markup=K.site(app.cfg.site_url))
    if app.store.user_bookings(uid, ("booked", "sent")):
        await msg.answer(T.BOOKING_CLOSED_HAS_BOOKINGS, reply_markup=K.main_menu())


# ---------- /start ----------

@router.message(CommandStart())
async def cmd_start(msg: Message, command: CommandObject, app: App) -> None:
    app.store.clear_state(msg.from_user.id)
    arg = (command.args or "").strip()
    m = WISH_ID_RE.match(arg)
    if not m:
        # start=start, порожній або некоректний payload — просто вітання.
        if app.booking_closed():
            await closed_reply(msg, app, msg.from_user.id)
            return
        await msg.answer(T.WELCOME, reply_markup=K.main_menu())
        await msg.answer("👇", reply_markup=K.site(app.cfg.site_url))
        return
    await open_wish(msg, app, m.group(1), msg.from_user.id)


async def open_wish(msg: Message, app: App, wish_id: str, user_id: int) -> None:
    w = app.store.get_wish(wish_id)
    if w is None:
        await msg.answer(T.BAD_LINK, reply_markup=K.site(app.cfg.site_url))
        return
    state, b = app.store.wish_state(wish_id)
    if b is not None and b["user_id"] == user_id and state == "booked":
        await msg.answer(T.YOURS_ALREADY, reply_markup=K.main_menu())
        await msg.answer(T.booked(w, b), disable_web_page_preview=True)
        return
    if state == "done":
        await msg.answer(T.ALREADY_DONE, reply_markup=K.site(app.cfg.site_url))
        return
    if state == "booked":
        await msg.answer(T.TAKEN, reply_markup=K.site(app.cfg.site_url))
        return
    if app.booking_closed():
        await closed_reply(msg, app, user_id)
        return
    if not bookable(w):
        await msg.answer(T.NOT_READY, reply_markup=K.site(app.cfg.site_url))
        return
    await send_wish_card(msg, app, w, K.ik(
        [(T.BTN_YES_WISH, f"wish:{wish_id}")],
        [(T.BTN_OTHER_WISH, "url:" + app.cfg.site_url)]), extra=T.CONFIRM_WISH)


@router.callback_query(F.data.startswith("wish:"))
async def cb_wish_yes(cq: CallbackQuery, app: App, bot: Bot) -> None:
    await cq.answer()
    wish_id = cq.data.split(":", 1)[1]
    msg, uid = Reply(bot, cq), cq.from_user.id
    w = app.store.get_wish(wish_id)
    if w is None:
        await msg.answer(T.BAD_LINK, reply_markup=K.site(app.cfg.site_url))
        return
    state, b = app.store.wish_state(wish_id)
    if state != "available":
        await open_wish(msg, app, wish_id, uid)
        return
    if app.booking_closed() or not bookable(w):
        await open_wish(msg, app, wish_id, uid)
        return
    n = len(app.store.user_bookings(uid, ("booked",)))
    if app.cfg.max_active_per_user and n >= app.cfg.max_active_per_user:
        await msg.answer(T.LIMIT.format(n=n), reply_markup=K.main_menu())
        return
    app.store.clear_state(uid)
    d = app.store.start_draft(uid, username_of(cq), wish_id, app.now())
    p = app.store.get_user(uid)
    d = app.store.update_draft(d["id"], app.now(), step=first_step(app, uid),
                               consent_at=(p or {}).get("consent_at"))
    await ask_step(msg, app, d)


def first_step(app: App, uid: int) -> str:
    """Згода -> (збережені дані | ім'я)."""
    p = app.store.get_user(uid)
    if not p or not p.get("consent_at"):
        return "consent"
    if p.get("full_name") and p.get("phone") and p.get("anonymous") is not None:
        return "saved"
    return "name"


# ---------- кроки чернетки ----------

async def ask_step(msg: Message, app: App, d: dict) -> None:
    step = d["step"]
    if step == "consent":
        await msg.answer(T.consent(app.cfg.pd_controller, app.cfg.pd_keep_until,
                                   app.cfg.privacy_url),
                         disable_web_page_preview=True,
                         reply_markup=K.ik([(T.BTN_AGREE, f"d:agree:{d['id']}")],
                                           [(T.BTN_CANCEL_DRAFT, f"d:cancel:{d['id']}")]))
    elif step == "name":
        await msg.answer(T.ASK_NAME, reply_markup=K.REMOVE)
    elif step == "phone":
        await msg.answer(T.ASK_PHONE, reply_markup=K.share_phone())
    elif step == "type":
        await msg.answer(T.ASK_TYPE, reply_markup=K.ik(
            [(T.BTN_PERSON, f"d:type:{d['id']}:person")],
            [(T.BTN_COMPANY, f"d:type:{d['id']}:company")]))
    elif step == "org":
        await msg.answer(T.ASK_ORG, reply_markup=K.REMOVE)
    elif step == "public":
        await msg.answer(T.ASK_PUBLIC, reply_markup=K.ik(
            [(T.BTN_ANON, f"d:pub:{d['id']}:anon"), (T.BTN_NAMED, f"d:pub:{d['id']}:named")]))
    elif step == "signature":
        await msg.answer(T.ASK_SIGNATURE, reply_markup=K.REMOVE)
    elif step == "saved":
        p = app.store.get_user(d["user_id"]) or {}
        sign = "анонімно" if p.get("anonymous") else T.e(p.get("signature"))
        await msg.answer(T.USE_SAVED.format(name=T.e(p.get("full_name")),
                                            phone=T.e(p.get("phone")), sign=sign),
                         reply_markup=K.ik([(T.BTN_USE_SAVED, f"d:saved:{d['id']}")],
                                           [(T.BTN_EDIT_DATA, f"d:restart:{d['id']}")]))
    elif step == "confirm":
        w = app.store.get_wish(d["wish_id"])
        await msg.answer(T.summary(w, d, app.cfg.hold_days),
                         disable_web_page_preview=True,
                         reply_markup=K.ik([(T.BTN_CONFIRM, f"d:confirm:{d['id']}")],
                                           [(T.BTN_RESTART, f"d:restart:{d['id']}"),
                                            (T.BTN_CANCEL_DRAFT, f"d:cancel:{d['id']}")]))


def _own_draft(app: App, uid: int, bid: str) -> dict | None:
    d = app.store.get_booking(int(bid)) if bid.isdigit() else None
    if d is None or d["user_id"] != uid or d["status"] != "draft":
        return None
    return d


@router.callback_query(F.data.startswith("d:"))
async def cb_draft(cq: CallbackQuery, app: App, bot: Bot) -> None:
    parts = cq.data.split(":")
    action, bid = parts[1], parts[2]
    uid, msg = cq.from_user.id, Reply(bot, cq)
    d = _own_draft(app, uid, bid)
    if d is None:
        await cq.answer("Ця форма вже неактуальна.", show_alert=False)
        return
    await cq.answer()
    now = app.now()
    await msg.edit_reply_markup(reply_markup=None)

    if action == "agree" and d["step"] == "consent":
        app.store.set_consent(uid, d["id"], now)
        d = app.store.update_draft(d["id"], now, step=first_step(app, uid))
    elif action == "saved" and d["step"] == "saved":
        p = app.store.get_user(uid)
        d = app.store.update_draft(d["id"], now, full_name=p["full_name"], phone=p["phone"],
                                   person_type=p["person_type"], org_name=p["org_name"],
                                   anonymous=p["anonymous"], signature=p["signature"],
                                   step="confirm")
    elif action == "restart" and d["step"] != "consent":
        d = app.store.update_draft(d["id"], now, step="name")
    elif action == "continue":
        pass
    elif action == "type" and d["step"] == "type":
        kind = parts[3]
        d = app.store.update_draft(d["id"], now, person_type=kind,
                                   step="org" if kind == "company" else "public")
    elif action == "pub" and d["step"] == "public":
        if parts[3] == "anon":
            d = app.store.update_draft(d["id"], now, anonymous=1, signature="", step="confirm")
        else:
            d = app.store.update_draft(d["id"], now, anonymous=0, step="signature")
    elif action == "cancel":
        app.store.cancel_draft(d["id"], now)
        await msg.answer(T.DRAFT_CANCELLED, reply_markup=K.main_menu())
        return
    elif action == "confirm" and d["step"] == "confirm":
        await confirm(msg, app, bot, d)
        return
    await ask_step(msg, app, d)


async def confirm(msg: Message, app: App, bot: Bot, d: dict) -> None:
    if app.booking_closed():
        app.store.cancel_draft(d["id"], app.now(), "closed")
        await closed_reply(msg, app, d["user_id"])
        return
    try:
        b = app.store.confirm_booking(d["id"], app.now(), app.cfg.hold_seconds,
                                      app.cfg.max_active_per_user)
    except BookingError as ex:
        if ex.code == "taken":
            app.store.cancel_draft(d["id"], app.now(), "taken")
            await msg.answer(T.TAKEN, reply_markup=K.site(app.cfg.site_url))
            await show_menu(msg)
        elif ex.code == "not_ready":
            await msg.answer(T.NOT_READY, reply_markup=K.site(app.cfg.site_url))
        elif ex.code == "limit":
            n = len(app.store.user_bookings(d["user_id"], ("booked",)))
            await msg.answer(T.LIMIT.format(n=n), reply_markup=K.main_menu())
        else:
            await msg.answer(T.BAD_LINK, reply_markup=K.site(app.cfg.site_url))
        return
    w = app.store.get_wish(b["wish_id"])
    await msg.answer(T.booked(w, b), reply_markup=K.main_menu(),
                     disable_web_page_preview=True)
    await notify_team(bot, app, T.team_booked(b, w, b["username"]))


async def handle_draft_input(msg: Message, app: App, d: dict) -> bool:
    """Обробляє текст/контакт на кроці чернетки. True — повідомлення використано."""
    step, now = d["step"], app.now()
    text = clean(msg.text or "")
    if step == "name":
        if not (3 <= len(text) <= 100) or len(text.split()) < 2 or LINK_RE.search(text):
            await msg.answer(T.BAD_NAME)
            return True
        d = app.store.update_draft(d["id"], now, full_name=text, step="phone",
                                   username=username_of(msg))
    elif step == "phone":
        if msg.contact:
            # Telegram інколи віддає номер без «+»
            raw = msg.contact.phone_number or ""
            raw = raw if raw.startswith("+") else "+" + raw
        else:
            raw = text
        phone = normalize_phone(raw)
        if not phone:
            await msg.answer(T.BAD_PHONE, reply_markup=K.share_phone())
            return True
        d = app.store.update_draft(d["id"], now, phone=phone, step="type")
        await msg.answer("Дякуємо!", reply_markup=K.REMOVE)
    elif step == "org":
        if not (2 <= len(text) <= 150) or LINK_RE.search(text.replace("@", "")):
            await msg.answer(T.ASK_ORG)
            return True
        d = app.store.update_draft(d["id"], now, org_name=text, step="public")
    elif step == "signature":
        if not (2 <= len(text) <= 60) or LINK_RE.search(text):
            await msg.answer(T.BAD_SIGNATURE)
            return True
        d = app.store.update_draft(d["id"], now, signature=text, step="confirm")
    else:
        return False
    await ask_step(msg, app, d)
    return True


# ---------- меню ----------

@router.message(F.text == T.BTN_FAQ)
async def menu_faq(msg: Message, app: App) -> None:
    app.store.clear_state(msg.from_user.id)
    await msg.answer(T.FAQ, reply_markup=K.main_menu())


@router.message(F.text == T.BTN_TEAM)
async def menu_team(msg: Message, app: App) -> None:
    app.store.clear_state(msg.from_user.id)
    u = app.cfg.support_username
    if not u:
        await msg.answer(T.SUPPORT_UNSET, reply_markup=K.main_menu())
        return
    await msg.answer(T.support(u), reply_markup=K.ik([(T.BTN_SUPPORT, f"url:https://t.me/{u}")]))


@router.message(F.text == T.BTN_MY)
async def menu_my(msg: Message, app: App) -> None:
    uid = msg.from_user.id
    app.store.clear_state(uid)
    items = app.store.user_bookings(uid)
    if not items:
        await msg.answer(T.NO_BOOKINGS, reply_markup=K.site(app.cfg.site_url))
        return
    rows = [[(T.BTN_CANCEL_BOOKING.format(id=b["id"]), f"uc:{b['id']}")]
            for b in items if b["status"] == "booked"]
    text = "\n\n".join(T.my_booking_line(b) for b in items[-15:])
    await msg.answer(text, reply_markup=K.ik(*rows) if rows else K.main_menu())


@router.callback_query(F.data.startswith("uc:") | F.data.startswith("ucy:") | (F.data == "ucn"))
async def cb_user_cancel(cq: CallbackQuery, app: App, bot: Bot) -> None:
    await cq.answer()
    msg = Reply(bot, cq)
    if cq.data == "ucn":
        await msg.edit_reply_markup(reply_markup=None)
        return
    kind, bid = cq.data.split(":")
    b = app.store.get_booking(int(bid))
    if b is None or b["user_id"] != cq.from_user.id or b["status"] != "booked":
        await msg.answer("Цю бронь уже не можна скасувати.")
        return
    w = app.store.get_wish(b["wish_id"]) or {"name": b["wish_id"], "gift": ""}
    if kind == "uc":
        await msg.answer(T.ASK_CANCEL.format(id=b["id"], name=T.e(w["name"])),
                                reply_markup=K.ik([(T.BTN_YES_CANCEL, f"ucy:{b['id']}"),
                                                   (T.BTN_NO_CANCEL, "ucn")]))
        return
    try:
        app.store.cancel_booking(b["id"], app.now(), "user", user_id=cq.from_user.id)
    except BookingError:
        await msg.answer("Цю бронь уже не можна скасувати.")
        return
    await msg.edit_text(T.USER_CANCELLED.format(id=b["id"]))
    await notify_team(bot, app, f"✖️ Людина скасувала бронь № {b['id']}: "
                                f"{T.e(w['name'])} — {T.e(w['gift'])}. Бажання знову вільне.")


@router.message(F.text == T.BTN_SENT)
async def menu_sent(msg: Message, app: App) -> None:
    uid = msg.from_user.id
    app.store.clear_state(uid)
    items = app.store.user_bookings(uid, ("booked",))
    if not items:
        await msg.answer(T.NO_ACTIVE_FOR_SENT, reply_markup=K.main_menu())
        return
    if len(items) == 1:
        await ask_proof(msg, app, items[0])
        return
    await msg.answer(T.CHOOSE_BOOKING_FOR_SENT, reply_markup=K.ik(
        *[[(f"№ {b['id']}. {b['wish_name']} — {b['gift']}"[:60], f"sent:{b['id']}")]
          for b in items]))


@router.callback_query(F.data.startswith("sent:"))
async def cb_sent(cq: CallbackQuery, app: App, bot: Bot) -> None:
    await cq.answer()
    msg = Reply(bot, cq)
    b = app.store.get_booking(int(cq.data.split(":")[1]))
    if b is None or b["user_id"] != cq.from_user.id or b["status"] != "booked":
        await msg.answer(T.NO_ACTIVE_FOR_SENT)
        return
    w = app.store.get_wish(b["wish_id"])
    await ask_proof(msg, app, {**b, "wish_name": w["name"], "gift": w["gift"],
                                      "type": w["type"]})


async def ask_proof(msg: Message, app: App, b: dict) -> None:
    app.store.set_state(b["user_id"], "proof", b["id"])
    tmpl = T.ASK_SCREEN if b["type"] == "money" else T.ASK_TTN
    await msg.answer(tmpl.format(gift=T.e(b["gift"]), name=T.e(b["wish_name"])),
                     reply_markup=K.main_menu())


async def handle_proof(msg: Message, app: App, bot: Bot, booking_id: int) -> None:
    b = app.store.get_booking(booking_id)
    uid = msg.from_user.id
    if b is None or b["user_id"] != uid or b["status"] != "booked":
        app.store.clear_state(uid)
        await msg.answer(T.NO_ACTIVE_FOR_SENT, reply_markup=K.main_menu())
        return
    w = app.store.get_wish(b["wish_id"])
    ttn, file_id = "", ""
    if w["type"] == "money":
        if msg.photo:
            file_id = msg.photo[-1].file_id
        elif msg.document:
            file_id = msg.document.file_id
        else:
            await msg.answer(T.NEED_SCREEN)
            return
    else:
        ttn = normalize_ttn(msg.text or msg.caption or "")
        if not ttn:
            await msg.answer(T.BAD_TTN)
            return
    try:
        b = app.store.mark_sent(b["id"], uid, app.now(), ttn=ttn, proof_file_id=file_id)
    except BookingError:
        await msg.answer(T.NO_ACTIVE_FOR_SENT, reply_markup=K.main_menu())
        return
    app.store.clear_state(uid)
    await msg.answer(T.thanks_sent(w["name"]), reply_markup=K.main_menu())
    if app.cfg.team_chat_id:
        try:
            if file_id:
                sent = await bot.copy_message(app.cfg.team_chat_id, msg.chat.id, msg.message_id,
                                              caption=T.team_sent(b, w), parse_mode="HTML")
                app.store.set_proof_msg(b["id"], sent.message_id)
            else:
                sent = await bot.send_message(app.cfg.team_chat_id, T.team_sent(b, w))
                app.store.set_proof_msg(b["id"], sent.message_id)
        except TelegramAPIError as ex:
            log.error("team proof notify failed: %s", ex)


# ---------- усе інше (текст, контакт, фото) ----------

@router.message()
async def any_message(msg: Message, app: App, bot: Bot) -> None:
    uid = msg.from_user.id
    state, payload = app.store.get_state(uid)
    if state == "proof":
        await handle_proof(msg, app, bot, int(payload))
        return
    d = app.store.current_draft(uid)
    if d is not None and (msg.text or msg.contact):
        if await handle_draft_input(msg, app, d):
            return
        if d["step"] in ("type", "public", "confirm", "saved"):
            await ask_step(msg, app, d)  # нагадуємо, яку кнопку натиснути
            return
    # Людина просто надіслала ТТН без кнопки — якщо бронь одна, приймаємо.
    if msg.text and normalize_ttn(msg.text):
        items = [b for b in app.store.user_bookings(uid, ("booked",)) if b["type"] != "money"]
        if len(items) == 1:
            await handle_proof(msg, app, bot, items[0]["id"])
            return
    await msg.answer(T.UNKNOWN, reply_markup=K.main_menu())
