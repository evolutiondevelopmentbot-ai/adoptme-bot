"""Генерує docs/texty-bota.md — усі повідомлення бота з прикладами для погодження клієнтом.

    python scripts/render_texts.py
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot import texts as T  # noqa: E402

W_ITEM = {"id": "jack", "name": "Джек", "species": "dog", "shelter": "Gostomel Shelter",
          "gift": "Дрова на зиму", "amount": "2 м³", "price": 2500, "price_max": None,
          "type": "item", "short": "Джек мерзне у вольєрі, дрова зігріють увесь притулок.",
          "np_city": "Гостомель", "np_branch": "Відділення №1", "np_recipient": "Іваненко Іван",
          "np_phone": "+380501112233", "requisites": ""}
W_MONEY = dict(W_ITEM, id="rey", name="Рей", species="cat", gift="Оплата рахунку ветеринара",
               amount="", price=1500, type="money", short="Рею потрібне обстеження.",
               requisites="ГО «…», IBAN UA…, ЄДРПОУ …")
B = {"id": 12, "full_name": "Олена Петренко", "phone": "+380671234567", "person_type": "person",
     "org_name": "", "anonymous": 0, "signature": "Оленою з Києва", "deadline": __import__("datetime").datetime(2026, 12, 10, 18, 0, tzinfo=T.KYIV).timestamp(),
     "ttn": "20450123456789", "wish_name": "Джек", "gift": "Дрова на зиму", "status": "booked"}


def md(s: str) -> str:
    s = re.sub(r"</?b>", "**", s)
    s = re.sub(r"</?i>", "_", s)
    s = re.sub(r"</?code>", "`", s)
    s = re.sub(r'<a href="([^"]+)">([^<]+)</a>', r"[\2](\1)", s)
    s = html.unescape(s)
    return "\n".join("> " + line if line else ">" for line in s.split("\n"))


SECTIONS = [
    ("Старт і вибір бажання", [
        ("Вітання (/start без бажання)", T.WELCOME),
        ("Картка бажання (з фото тваринки)", T.wish_card(W_ITEM) + "\n\n" + T.CONFIRM_WISH),
        ("Кнопки під карткою", f"[{T.BTN_YES_WISH}]  [{T.BTN_OTHER_WISH}]"),
        ("Бажання вже заброньоване іншою людиною / двоє тиснули одночасно", T.TAKEN),
        ("Бажання вже здійснене", T.ALREADY_DONE),
        ("Бажання ще без адреси НП / реквізитів", T.NOT_READY),
        ("Некоректне або застаріле посилання", T.BAD_LINK),
        ("Ліміт броней", T.LIMIT.format(n=3)),
        ("Після 15.12", T.BOOKING_CLOSED),
        ("Після 15.12, якщо в людини ще є бронь", T.BOOKING_CLOSED_HAS_BOOKINGS),
    ]),
    ("Згода і збір даних", [
        ("Згода на обробку даних (до збору ПІБ)",
         T.consent("ГО «АДОПТМІ ДЕЙС»", "2027-01-31", "") + f"\n\n[{T.BTN_AGREE}]  [{T.BTN_CANCEL_DRAFT}]"),
        ("Ім'я та прізвище", T.ASK_NAME),
        ("Помилка в імені", T.BAD_NAME),
        ("Телефон", T.ASK_PHONE + f"\n\n[{T.BTN_SHARE_PHONE}]"),
        ("Помилка в телефоні", T.BAD_PHONE),
        ("Тип дарувальника", T.ASK_TYPE + f"\n\n[{T.BTN_PERSON}]  [{T.BTN_COMPANY}]"),
        ("Назва компанії (для юрособи)", T.ASK_ORG),
        ("Підпис на сайті", T.ASK_PUBLIC + f"\n\n[{T.BTN_ANON}]  [{T.BTN_NAMED}]"),
        ("Як підписати", T.ASK_SIGNATURE),
        ("Помилка в підписі", T.BAD_SIGNATURE),
        ("Повторне бронювання — збережені дані",
         T.USE_SAVED.format(name="Олена Петренко", phone="+380671234567",
                            sign="Оленою з Києва") + f"\n\n[{T.BTN_USE_SAVED}]  [{T.BTN_EDIT_DATA}]"),
        ("Підсумок перед підтвердженням", T.summary(W_ITEM, B, 3)
         + f"\n\n[{T.BTN_CONFIRM}]  [{T.BTN_RESTART}]  [{T.BTN_CANCEL_DRAFT}]"),
        ("Людина натиснула «Скасувати»", T.DRAFT_CANCELLED),
        ("Нагадування, якщо кинула заповнення (через 2 год)", T.draft_reminder(W_ITEM)),
    ]),
    ("Бронь і відправлення", [
        ("Бронь підтверджено — подарунок (Нова пошта)", T.booked(W_ITEM, B)),
        ("Бронь підтверджено — грошове бажання", T.booked(W_MONEY, B)),
        ("Нагадування (за добу і за 3 год до дедлайну)", T.reminder(B, W_ITEM)),
        ("Автоскасування", T.expired(B, W_ITEM)),
        ("Запит ТТН", T.ASK_TTN.format(gift="Дрова на зиму", name="Джек")),
        ("Неправильна ТТН", T.BAD_TTN),
        ("Запит скріну (гроші)", T.ASK_SCREEN.format(gift="Оплата рахунку ветеринара", name="Рей")),
        ("Подяка одразу після ТТН / скріну", T.thanks_sent("Джек")),
    ]),
    ("Після відправлення", [
        ("Притулок отримав (команда поставила «Отримано»)", T.received(W_ITEM)),
        ("Подяка від тваринки (з фото від команди)", T.animal_thanks(W_ITEM)),
    ]),
    ("Меню", [
        ("Кнопки меню", f"[{T.BTN_SENT}]\n[{T.BTN_MY}]  [{T.BTN_FAQ}]\n[{T.BTN_TEAM}]"),
        ("Мої бронювання (приклад)", T.my_booking_line(B)),
        ("Скасування броні людиною", T.ASK_CANCEL.format(id=12, name="Джек")),
        ("Бронь скасовано", T.USER_CANCELLED.format(id=12)),
        ("Написати команді", T.support("<акаунт підтримки>")),
        ("Запитання (FAQ) — замінимо текстами з сайту", T.FAQ),
        ("Незрозуміле повідомлення", T.UNKNOWN),
    ]),
]


def main() -> None:
    out = ["# Тексти бота «Різдвяні бажання звірят» — на погодження", "",
           "_Згенеровано з коду бота (`scripts/render_texts.py`). **Жирний**, _курсив_ і `код` — "
           "як у Telegram. [У квадратних дужках] — кнопки. Дані в прикладах вигадані._", ""]
    n = 0
    for title, items in SECTIONS:
        out += [f"## {title}", ""]
        for name, text in items:
            n += 1
            out += [f"**{n}. {name}**", "", md(text), ""]
    path = ROOT / "docs" / "texty-bota.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"{path} — {n} повідомлень")


if __name__ == "__main__":
    main()
