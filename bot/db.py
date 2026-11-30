"""Сховище (SQLite) і вся логіка бронювань.

SQLite — джерело правди. Захист від подвійного бронювання двошаровий:
1) перевірка і запис статусу виконуються в одній транзакції BEGIN IMMEDIATE;
2) частковий унікальний індекс: на одне бажання може бути лише одна
   бронь у статусах booked/sent/received. Навіть якщо колись запустять
   два процеси бота, база не дасть записати другу бронь.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

ACTIVE = ("booked", "sent", "received")
HOLDING = ("booked", "sent")

SCHEMA = """
CREATE TABLE IF NOT EXISTS wishes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    shelter TEXT NOT NULL,
    img TEXT DEFAULT '',
    gift TEXT NOT NULL,
    amount TEXT DEFAULT '',
    price INTEGER,
    price_max INTEGER,
    type TEXT NOT NULL DEFAULT 'item',
    short TEXT DEFAULT '',
    letter TEXT DEFAULT '',
    manual_status TEXT DEFAULT '',
    manual_done_by TEXT DEFAULT '',
    sort INTEGER DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
    -- решта колонок додається міграцією нижче (MIGRATIONS)
);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    full_name TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    person_type TEXT DEFAULT '',
    org_name TEXT DEFAULT '',
    anonymous INTEGER,
    signature TEXT DEFAULT '',
    blocked INTEGER NOT NULL DEFAULT 0,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wish_id TEXT NOT NULL REFERENCES wishes(id),
    user_id INTEGER NOT NULL,
    username TEXT DEFAULT '',
    status TEXT NOT NULL,
    step TEXT DEFAULT '',
    full_name TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    person_type TEXT DEFAULT '',
    org_name TEXT DEFAULT '',
    anonymous INTEGER,
    signature TEXT DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    booked_at REAL,
    deadline REAL,
    reminders_sent TEXT DEFAULT '',
    draft_reminded INTEGER NOT NULL DEFAULT 0,
    ttn TEXT DEFAULT '',
    proof_file_id TEXT DEFAULT '',
    proof_team_msg_id INTEGER,
    sent_at REAL,
    received_at REAL,
    thanked_at REAL,
    thanks_nudged INTEGER NOT NULL DEFAULT 0,
    closed_at REAL,
    close_reason TEXT DEFAULT '',
    airtable_id TEXT DEFAULT '',
    airtable_dirty INTEGER NOT NULL DEFAULT 1
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_one_active_per_wish
    ON bookings(wish_id) WHERE status IN ('booked', 'sent', 'received');
CREATE UNIQUE INDEX IF NOT EXISTS ux_one_draft
    ON bookings(user_id, wish_id) WHERE status = 'draft';
CREATE INDEX IF NOT EXISTS ix_bookings_user ON bookings(user_id);
CREATE INDEX IF NOT EXISTS ix_bookings_status ON bookings(status);

CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);

-- Стан діалогу (що бот зараз чекає від людини), переживає перезапуск.
CREATE TABLE IF NOT EXISTS user_state (
    user_id INTEGER PRIMARY KEY,
    state TEXT NOT NULL,
    payload TEXT DEFAULT '',
    updated_at REAL
);

-- Зв'язок «повідомлення в чаті команди -> людина», щоб відповіді йшли адресату.
CREATE TABLE IF NOT EXISTS support_messages (
    team_msg_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS support_owner (
    user_id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    owner_name TEXT DEFAULT '',
    assigned_at REAL
);
"""

# Колонки, додані після першої версії. Додаються автоматично до наявної бази.
MIGRATIONS = [
    ("wishes", "species", "TEXT DEFAULT ''"),
    ("wishes", "np_city", "TEXT DEFAULT ''"),
    ("wishes", "np_branch", "TEXT DEFAULT ''"),
    ("wishes", "np_recipient", "TEXT DEFAULT ''"),
    ("wishes", "np_phone", "TEXT DEFAULT ''"),
    ("wishes", "requisites", "TEXT DEFAULT ''"),
    ("wishes", "published", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "consent_at", "REAL"),
    ("bookings", "consent_at", "REAL"),
    ("bookings", "proof_uploaded", "INTEGER NOT NULL DEFAULT 0"),
    ("bookings", "purged_at", "REAL"),
]

PUBLIC_FIELDS = ("id", "name", "species", "shelter", "img", "gift", "amount", "price",
                 "priceMax", "type", "short", "letter", "status", "doneBy")


def deliverable(w: dict) -> bool:
    """Чи є куди відправити подарунок: НП для речей, реквізити для грошей."""
    if w.get("type") == "money":
        return bool((w.get("requisites") or "").strip())
    return all((w.get(k) or "").strip() for k in ("np_city", "np_branch", "np_recipient",
                                                    "np_phone"))


def bookable(w: dict | None) -> bool:
    return bool(w) and bool(w.get("active", 1)) and bool(w.get("published", 1)) \
        and deliverable(w)


class BookingError(Exception):
    """Очікувана відмова (бажання зайняте, ліміт тощо). code — машинний код."""

    def __init__(self, code: str, booking: dict | None = None):
        super().__init__(code)
        self.code = code
        self.booking = booking


def _row(r: sqlite3.Row | None) -> dict | None:
    return dict(r) if r is not None else None


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None — транзакціями керуємо самі.
        self.conn = sqlite3.connect(str(path), isolation_level=None, timeout=10,
                                    check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    # ---------- службове ----------
    def tx(self):
        return _Tx(self.conn)

    def q(self, sql: str, args: Iterable[Any] = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, tuple(args)).fetchall()]

    def one(self, sql: str, args: Iterable[Any] = ()) -> dict | None:
        return _row(self.conn.execute(sql, tuple(args)).fetchone())

    # ---------- бажання ----------
    def load_wishes(self, wishes: list[dict]) -> int:
        """Оновлює каталог нормалізованими записами (див. catalog.py).
        Бажання, яких немає в новому списку, стають неактивними (історія броней лишається).
        Порожній список ігнорується — щоб збій джерела не «вимкнув» усі бажання."""
        if not wishes:
            return 0
        ids = []
        with self.tx() as c:
            for i, w in enumerate(wishes):
                ids.append(w["id"])
                c.execute(
                    """INSERT INTO wishes (id, name, species, shelter, img, gift, amount, price,
                           price_max, type, short, letter, manual_status, manual_done_by,
                           np_city, np_branch, np_recipient, np_phone, requisites, published,
                           sort, active)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)
                       ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                           species=excluded.species, shelter=excluded.shelter,
                           img=excluded.img, gift=excluded.gift, amount=excluded.amount,
                           price=excluded.price, price_max=excluded.price_max, type=excluded.type,
                           short=excluded.short, letter=excluded.letter,
                           manual_status=excluded.manual_status,
                           manual_done_by=excluded.manual_done_by,
                           np_city=excluded.np_city, np_branch=excluded.np_branch,
                           np_recipient=excluded.np_recipient, np_phone=excluded.np_phone,
                           requisites=excluded.requisites, published=excluded.published,
                           sort=excluded.sort, active=1""",
                    (w["id"], w["name"], w["species"], w["shelter"], w["img"], w["gift"],
                     w["amount"], w["price"], w["priceMax"], w["type"], w["short"], w["letter"],
                     w["status"], w["doneBy"], w["np_city"], w["np_branch"], w["np_recipient"],
                     w["np_phone"], w["requisites"], int(w["published"]), i))
            marks = ",".join("?" * len(ids))
            c.execute(f"UPDATE wishes SET active=0 WHERE id NOT IN ({marks})", ids)
        return len(ids)

    def get_wish(self, wish_id: str) -> dict | None:
        return self.one("SELECT * FROM wishes WHERE id=? AND active=1", (wish_id,))

    def wish_state(self, wish_id: str) -> tuple[str, dict | None]:
        """Повертає (available|booked|done, активна бронь або None)."""
        w = self.one("SELECT manual_status FROM wishes WHERE id=?", (wish_id,))
        b = self.one(f"SELECT * FROM bookings WHERE wish_id=? AND status IN {ACTIVE}", (wish_id,))
        if b is not None:
            return ("done" if b["status"] == "received" else "booked"), b
        if w and w["manual_status"]:
            return w["manual_status"], None
        return "available", None

    def public_wishes(self) -> list[dict]:
        """Лише публічні поля — це віддається сайту. Жодних ПІБ, телефонів, ТТН."""
        out = []
        for w in self.q("SELECT * FROM wishes WHERE active=1 AND published=1 ORDER BY sort, id"):
            status, b = self.wish_state(w["id"])
            if status == "available" and not deliverable(w):
                continue  # без адреси НП / реквізитів не публікуємо
            done_by = ""
            if status == "done":
                if b is not None:
                    done_by = "" if b["anonymous"] or not b["signature"] else b["signature"]
                else:
                    done_by = w["manual_done_by"] or ""
            out.append({
                "id": w["id"], "name": w["name"], "species": w["species"] or "",
                "shelter": w["shelter"], "img": w["img"],
                "gift": w["gift"], "amount": w["amount"], "price": w["price"],
                "priceMax": w["price_max"], "type": w["type"], "short": w["short"],
                "letter": w["letter"], "status": status, "doneBy": done_by,
            })
        return out

    # ---------- профіль людини ----------
    def get_user(self, user_id: int) -> dict | None:
        return self.one("SELECT * FROM users WHERE user_id=?", (user_id,))

    def save_profile_from_booking(self, b: dict, now: float) -> None:
        self.conn.execute(
            """INSERT INTO users (user_id, username, full_name, phone, person_type, org_name,
                   anonymous, signature, updated_at) VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET username=excluded.username,
                   full_name=excluded.full_name, phone=excluded.phone,
                   person_type=excluded.person_type, org_name=excluded.org_name,
                   anonymous=excluded.anonymous, signature=excluded.signature,
                   updated_at=excluded.updated_at""",
            (b["user_id"], b["username"], b["full_name"], b["phone"], b["person_type"],
             b["org_name"], b["anonymous"], b["signature"], now))

    def set_consent(self, user_id: int, booking_id: int, now: float) -> None:
        self.conn.execute("INSERT INTO users (user_id, consent_at, updated_at) VALUES (?,?,?) "
                          "ON CONFLICT(user_id) DO UPDATE SET consent_at=excluded.consent_at",
                          (user_id, now, now))
        self.conn.execute("UPDATE bookings SET consent_at=?, updated_at=? WHERE id=? "
                          "AND status='draft'", (now, now, booking_id))

    def set_user_blocked(self, user_id: int, blocked: bool) -> None:
        self.conn.execute("INSERT INTO users (user_id, blocked) VALUES (?, ?) "
                          "ON CONFLICT(user_id) DO UPDATE SET blocked=excluded.blocked",
                          (user_id, int(blocked)))

    # ---------- чернетка ----------
    def start_draft(self, user_id: int, username: str, wish_id: str, now: float) -> dict:
        """Створює (або повертає наявну) чернетку. Чернетка бажання НЕ тримає."""
        with self.tx() as c:
            # Одна активна чернетка на людину: інші чернетки скасовуємо.
            c.execute("""UPDATE bookings SET status='cancelled', close_reason='new_draft',
                             closed_at=?, updated_at=? WHERE user_id=? AND status='draft'
                             AND wish_id<>?""", (now, now, user_id, wish_id))
            b = _row(c.execute("SELECT * FROM bookings WHERE user_id=? AND wish_id=? "
                               "AND status='draft'", (user_id, wish_id)).fetchone())
            if b is None:
                cur = c.execute(
                    """INSERT INTO bookings (wish_id, user_id, username, status, step,
                           created_at, updated_at) VALUES (?,?,?, 'draft', 'name', ?, ?)""",
                    (wish_id, user_id, username, now, now))
                b = _row(c.execute("SELECT * FROM bookings WHERE id=?",
                                   (cur.lastrowid,)).fetchone())
        return b

    def current_draft(self, user_id: int) -> dict | None:
        return self.one("SELECT * FROM bookings WHERE user_id=? AND status='draft' "
                        "ORDER BY id DESC LIMIT 1", (user_id,))

    def update_draft(self, booking_id: int, now: float, **fields) -> dict:
        allowed = {"step", "full_name", "phone", "person_type", "org_name", "anonymous",
                   "signature", "username", "consent_at"}
        assert set(fields) <= allowed, fields
        sets = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(
            f"UPDATE bookings SET {sets}, updated_at=?, draft_reminded=0 "
            f"WHERE id=? AND status='draft'", (*fields.values(), now, booking_id))
        return self.get_booking(booking_id)

    def cancel_draft(self, booking_id: int, now: float, reason: str = "user") -> None:
        self.conn.execute("UPDATE bookings SET status='cancelled', close_reason=?, closed_at=?, "
                          "updated_at=? WHERE id=? AND status='draft'",
                          (reason, now, now, booking_id))

    # ---------- бронювання ----------
    def confirm_booking(self, booking_id: int, now: float, hold_seconds: int,
                        max_active: int) -> dict:
        """Атомарно перетворює чернетку на бронь. Кидає BookingError."""
        try:
            with self.tx() as c:
                b = _row(c.execute("SELECT * FROM bookings WHERE id=?",
                                   (booking_id,)).fetchone())
                if b is None or b["status"] != "draft":
                    raise BookingError("not_draft", b)
                if not b["consent_at"] or not b["full_name"] or not b["phone"] \
                        or b["anonymous"] is None \
                        or (not b["anonymous"] and not b["signature"]):
                    raise BookingError("incomplete", b)
                w = _row(c.execute("SELECT * FROM wishes WHERE id=? AND active=1",
                                   (b["wish_id"],)).fetchone())
                if w is None or not w["published"]:
                    raise BookingError("no_wish", b)
                if not deliverable(w):
                    raise BookingError("not_ready", b)
                taken = c.execute(f"SELECT 1 FROM bookings WHERE wish_id=? AND status IN "
                                  f"{ACTIVE}", (b["wish_id"],)).fetchone()
                if taken or w["manual_status"]:
                    raise BookingError("taken", b)
                n = c.execute("SELECT COUNT(*) FROM bookings WHERE user_id=? AND status='booked'",
                              (b["user_id"],)).fetchone()[0]
                if max_active and n >= max_active:
                    raise BookingError("limit", b)
                c.execute("""UPDATE bookings SET status='booked', step='', booked_at=?,
                                 deadline=?, updated_at=?, airtable_dirty=1 WHERE id=?""",
                          (now, now + hold_seconds, now, booking_id))
                b = _row(c.execute("SELECT * FROM bookings WHERE id=?",
                                   (booking_id,)).fetchone())
                self.save_profile_from_booking(b, now)
        except sqlite3.IntegrityError:
            # Спрацював унікальний індекс — хтось встиг раніше.
            raise BookingError("taken", self.get_booking(booking_id))
        return b

    def get_booking(self, booking_id: int) -> dict | None:
        return self.one("SELECT * FROM bookings WHERE id=?", (booking_id,))

    def user_bookings(self, user_id: int, statuses: tuple[str, ...] | None = None) -> list[dict]:
        if statuses:
            marks = ",".join("?" * len(statuses))
            return self.q(f"SELECT b.*, w.name AS wish_name, w.gift, w.amount, w.type, w.shelter "
                          f"FROM bookings b JOIN wishes w ON w.id=b.wish_id WHERE b.user_id=? "
                          f"AND b.status IN ({marks}) ORDER BY b.id", (user_id, *statuses))
        return self.q("SELECT b.*, w.name AS wish_name, w.gift, w.amount, w.type, w.shelter "
                      "FROM bookings b JOIN wishes w ON w.id=b.wish_id WHERE b.user_id=? "
                      "AND b.status<>'draft' ORDER BY b.id", (user_id,))

    def mark_sent(self, booking_id: int, user_id: int, now: float, ttn: str = "",
                  proof_file_id: str = "") -> dict:
        with self.tx() as c:
            b = _row(c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone())
            if b is None or b["user_id"] != user_id:
                raise BookingError("not_found", b)
            if b["status"] != "booked":
                raise BookingError("bad_status", b)
            c.execute("""UPDATE bookings SET status='sent', ttn=?, proof_file_id=?, sent_at=?,
                             updated_at=?, airtable_dirty=1 WHERE id=?""",
                      (ttn, proof_file_id, now, now, booking_id))
        return self.get_booking(booking_id)

    def set_proof_msg(self, booking_id: int, msg_id: int) -> None:
        self.conn.execute("UPDATE bookings SET proof_team_msg_id=? WHERE id=?",
                          (msg_id, booking_id))

    def cancel_booking(self, booking_id: int, now: float, reason: str,
                       user_id: int | None = None) -> dict:
        with self.tx() as c:
            b = _row(c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone())
            if b is None or (user_id is not None and b["user_id"] != user_id):
                raise BookingError("not_found", b)
            allowed = ("booked",) if user_id is not None else ("draft", "booked", "sent")
            if b["status"] not in allowed:
                raise BookingError("bad_status", b)
            status = "expired" if reason == "expired" else "cancelled"
            c.execute("""UPDATE bookings SET status=?, close_reason=?, closed_at=?, updated_at=?,
                             airtable_dirty=1 WHERE id=?""",
                      (status, reason, now, now, booking_id))
        return self.get_booking(booking_id)

    def mark_received(self, booking_id: int, now: float) -> dict:
        with self.tx() as c:
            b = _row(c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone())
            if b is None:
                raise BookingError("not_found", b)
            if b["status"] not in ("sent", "booked"):
                raise BookingError("bad_status", b)
            c.execute("""UPDATE bookings SET status='received', received_at=?, updated_at=?,
                             sent_at=COALESCE(sent_at, ?), airtable_dirty=1 WHERE id=?""",
                      (now, now, now, booking_id))
        return self.get_booking(booking_id)

    def mark_thanked(self, booking_id: int, now: float) -> None:
        self.conn.execute("UPDATE bookings SET thanked_at=?, updated_at=?, airtable_dirty=1 "
                          "WHERE id=?", (now, now, booking_id))

    def extend(self, booking_id: int, now: float, add_seconds: int) -> dict:
        with self.tx() as c:
            b = _row(c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone())
            if b is None:
                raise BookingError("not_found", b)
            if b["status"] != "booked":
                raise BookingError("bad_status", b)
            base = max(b["deadline"] or now, now)
            c.execute("""UPDATE bookings SET deadline=?, reminders_sent='', updated_at=?,
                             airtable_dirty=1 WHERE id=?""", (base + add_seconds, now, booking_id))
        return self.get_booking(booking_id)

    def set_deadline(self, booking_id: int, deadline: float, now: float) -> None:
        self.conn.execute("""UPDATE bookings SET deadline=?, reminders_sent='', updated_at=?,
                             airtable_dirty=1 WHERE id=? AND status='booked'""",
                          (deadline, now, booking_id))

    def set_signature(self, booking_id: int, signature: str, now: float) -> None:
        anonymous = 0 if signature else 1
        self.conn.execute("UPDATE bookings SET signature=?, anonymous=?, updated_at=?, "
                          "airtable_dirty=1 WHERE id=?", (signature, anonymous, now, booking_id))

    # ---------- для планувальника ----------
    def due_expired(self, now: float) -> list[dict]:
        return self.q("SELECT * FROM bookings WHERE status='booked' AND deadline<=?", (now,))

    def booked(self) -> list[dict]:
        return self.q("SELECT * FROM bookings WHERE status='booked'")

    def add_reminder_mark(self, booking_id: int, mark: str) -> None:
        self.conn.execute("UPDATE bookings SET reminders_sent = reminders_sent || ? || ',' "
                          "WHERE id=?", (mark, booking_id))

    def stale_drafts(self, older_than: float) -> list[dict]:
        return self.q("SELECT * FROM bookings WHERE status='draft' AND updated_at<=?",
                      (older_than,))

    def set_draft_reminded(self, booking_id: int) -> None:
        self.conn.execute("UPDATE bookings SET draft_reminded=1 WHERE id=?", (booking_id,))

    def thanks_overdue(self, sent_before: float) -> list[dict]:
        return self.q("""SELECT * FROM bookings WHERE status IN ('sent','received')
                         AND thanked_at IS NULL AND thanks_nudged=0 AND sent_at<=?""",
                      (sent_before,))

    def set_thanks_nudged(self, booking_id: int) -> None:
        self.conn.execute("UPDATE bookings SET thanks_nudged=1, airtable_dirty=1, updated_at=? "
                          "WHERE id=?", (time.time(), booking_id))

    # ---------- видалення персональних даних після акції ----------
    def purge_personal_data(self, now: float) -> int:
        """Знеособлює всі броні й видаляє профілі. Лишається лише статистика
        (яке бажання, коли, статус). Зміни підуть і в Airtable (airtable_dirty=1)."""
        with self.tx() as c:
            n = c.execute("""UPDATE bookings SET full_name='', phone='', username='', org_name='',
                                 signature=CASE WHEN status='received' THEN signature ELSE '' END,
                                 user_id=0, proof_file_id='', step='',
                                 status=CASE WHEN status='draft' THEN 'cancelled' ELSE status END,
                                 purged_at=?, updated_at=?, airtable_dirty=1
                             WHERE purged_at IS NULL""", (now, now)).rowcount
            c.execute("DELETE FROM users")
            c.execute("DELETE FROM user_state")
            c.execute("DELETE FROM support_messages")
            c.execute("DELETE FROM support_owner")
            c.execute("INSERT OR REPLACE INTO meta VALUES ('purged_at', ?)", (str(now),))
        return n

    def purged(self) -> bool:
        return self.one("SELECT v FROM meta WHERE k='purged_at'") is not None

    def set_proof_uploaded(self, booking_id: int) -> None:
        self.conn.execute("UPDATE bookings SET proof_uploaded=1 WHERE id=?", (booking_id,))

    def proofs_to_upload(self) -> list[dict]:
        return self.q("""SELECT * FROM bookings WHERE proof_file_id<>'' AND proof_uploaded=0
                         AND airtable_id<>'' AND purged_at IS NULL""")

    def all_bookings(self, include_drafts: bool = False) -> list[dict]:
        where = "" if include_drafts else "WHERE b.status<>'draft'"
        return self.q(f"SELECT b.*, w.name AS wish_name, w.gift, w.amount, w.type, w.shelter "
                      f"FROM bookings b JOIN wishes w ON w.id=b.wish_id {where} ORDER BY b.id")

    # ---------- стан діалогу ----------
    def set_state(self, user_id: int, state: str, payload: Any = "") -> None:
        self.conn.execute("INSERT INTO user_state (user_id, state, payload, updated_at) "
                          "VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                          "state=excluded.state, payload=excluded.payload, "
                          "updated_at=excluded.updated_at",
                          (user_id, state, json.dumps(payload), time.time()))

    def get_state(self, user_id: int) -> tuple[str, Any]:
        r = self.one("SELECT state, payload FROM user_state WHERE user_id=?", (user_id,))
        if not r:
            return "", None
        return r["state"], json.loads(r["payload"]) if r["payload"] else None

    def clear_state(self, user_id: int) -> None:
        self.conn.execute("DELETE FROM user_state WHERE user_id=?", (user_id,))

    # ---------- підтримка ----------
    def remember_support_msg(self, team_msg_id: int, user_id: int) -> None:
        self.conn.execute("INSERT OR REPLACE INTO support_messages VALUES (?,?,?)",
                          (team_msg_id, user_id, time.time()))

    def support_user(self, team_msg_id: int) -> int | None:
        r = self.one("SELECT user_id FROM support_messages WHERE team_msg_id=?", (team_msg_id,))
        return r["user_id"] if r else None

    def claim_support(self, user_id: int, owner_id: int, owner_name: str) -> tuple[dict, bool]:
        """Хто першим відповів — той і веде. Повертає (власник, чи щойно призначено)."""
        cur = self.conn.execute("INSERT OR IGNORE INTO support_owner VALUES (?,?,?,?)",
                                (user_id, owner_id, owner_name, time.time()))
        return self.one("SELECT * FROM support_owner WHERE user_id=?", (user_id,)), cur.rowcount == 1

    # ---------- Airtable ----------
    def dirty_bookings(self, limit: int = 50) -> list[dict]:
        return self.q("SELECT b.*, w.name AS wish_name, w.gift, w.amount, w.shelter, w.type "
                      "FROM bookings b JOIN wishes w ON w.id=b.wish_id "
                      "WHERE b.airtable_dirty=1 AND b.status<>'draft' ORDER BY b.id LIMIT ?",
                      (limit,))

    def mark_synced(self, booking_id: int, airtable_id: str, updated_at: float) -> None:
        # Скидаємо прапорець лише якщо запис не змінився під час синхронізації.
        self.conn.execute("UPDATE bookings SET airtable_dirty=0, airtable_id=? "
                          "WHERE id=? AND updated_at=?", (airtable_id, booking_id, updated_at))


class _Tx:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False
