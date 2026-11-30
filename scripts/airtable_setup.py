"""Створює в порожній базі Airtable таблиці «Бажання» і «Учасники» з усіма колонками.

1. В Airtable створіть порожню базу (наприклад, «AdoptMe — Різдвяні бажання»), скопіюйте її id
   з адреси (appXXXXXXXXXXXXXX).
2. Створіть токен: https://airtable.com/create/tokens — scopes:
   data.records:read, data.records:write, schema.bases:read, schema.bases:write; доступ — лише ця база.
3. Запустіть:
       AIRTABLE_TOKEN=pat... AIRTABLE_BASE_ID=app... python scripts/airtable_setup.py
   Наявні таблиці/колонки не чіпаються — скрипт лише додає те, чого бракує.

Додатково: python scripts/airtable_setup.py --csv-template wishes.csv — шаблон CSV для
імпорту каталогу бажань (Airtable: «Бажання» → Import → CSV).
"""
from __future__ import annotations

import asyncio
import csv
import os
import sys

import aiohttp

API = os.environ.get("AIRTABLE_API", "https://api.airtable.com/v0")

TEXT = {"type": "singleLineText"}
LONG = {"type": "multilineText"}
INT = {"type": "number", "options": {"precision": 0}}
CHECK = {"type": "checkbox", "options": {"icon": "check", "color": "greenBright"}}
FILES = {"type": "multipleAttachments"}
DATETIME = {"type": "dateTime", "options": {"dateFormat": {"name": "european"},
                                            "timeFormat": {"name": "24hour"},
                                            "timeZone": "Europe/Kiev"}}  # Airtable не знає назви Europe/Kyiv


def select(*names: str) -> dict:
    return {"type": "singleSelect", "options": {"choices": [{"name": n} for n in names]}}


def f(name: str, spec: dict, description: str = "") -> dict:
    d = {"name": name, **spec}
    if description:
        d["description"] = description
    return d


WISHES = [
    f("id", TEXT, "Ключ для посилання t.me/<бот>?start=w_<id>. Лише латиниця, цифри, _ і -. "
                  "Після запуску не змінювати!"),
    f("Ім'я тваринки", TEXT),
    f("Вид", select("кіт", "собака")),
    f("Притулок", TEXT),
    f("Фото (шлях на сайті)", TEXT, "Напр. img/jack.jpg або повна https-адреса"),
    f("Подарунок", TEXT),
    f("Кількість", TEXT),
    f("Ціна, грн", INT),
    f("Ціна до, грн", INT, "Лише якщо ціна — діапазон"),
    f("Тип", select("річ", "гроші")),
    f("Коротко", LONG),
    f("Лист Миколаю", LONG),
    f("НП місто", TEXT),
    f("НП відділення", TEXT),
    f("НП отримувач", TEXT, "ПІБ отримувача в притулку"),
    f("НП телефон", TEXT),
    f("Реквізити (для грошей)", LONG),
    f("Опубліковано", CHECK, "Без галочки бажання не видно на сайті й не можна забронювати. "
                             "Речі без адреси НП і гроші без реквізитів не публікуються."),
    f("Ручний статус", select("заброньовано", "здійснено"),
      "Лише для ручного перевизначення. Зазвичай порожньо — статус веде бот."),
    f("Здійснено ким (вручну)", TEXT, "Для «здійснено» вручну, в орудному відмінку"),
]

BOOKINGS = [
    f("ID броні", INT, "Заповнює бот"),
    f("Статус", select("заброньовано", "відправлено", "отримано (здійснено)", "скасовано",
                       "скасовано (термін)"), "Заповнює бот"),
    f("Ім'я та прізвище", TEXT), f("Телефон", TEXT), f("Telegram", TEXT),
    f("Тип", select("фізособа", "юрособа")), f("Організація", TEXT),
    f("Формат", select("анонімно", "з ім'ям")), f("Підпис для сайту", TEXT),
    f("Бажання (id)", TEXT), f("Тваринка й подарунок", TEXT), f("Притулок", TEXT),
    f("Дата броні", DATETIME), f("Дедлайн", DATETIME), f("ТТН", TEXT),
    f("Відправлено", DATETIME), f("Скрін переказу", FILES),
    f("Подяку надіслано", DATETIME), f("Нагадати про фото", CHECK,
                                       "Бот ставить, якщо через 6 днів після відправлення немає фото"),
    # --- колонки команди ---
    f("Отримано", CHECK, "КОМАНДА: притулок отримав подарунок → «здійснено» на сайті"),
    f("Фото подяки", FILES, "КОМАНДА: фото тваринки з подарунком → бот надішле подяку людині"),
    f("Скасувати", CHECK, "КОМАНДА: скасувати бронь, бажання знову вільне"),
    f("Продовжити до", DATETIME, "КОМАНДА: новий дедлайн броні"),
    f("Підпис (правка)", TEXT, "КОМАНДА: новий підпис для сайту; «-» = анонімно"),
    f("Коментар команди", LONG),
]

TABLES = {"Бажання": WISHES, "Учасники": BOOKINGS}


async def setup(base: str, token: str) -> None:
    h = {"Authorization": f"Bearer {token}"}
    async with aiohttp.ClientSession(headers=h) as s:
        async with s.get(f"{API}/meta/bases/{base}/tables") as r:
            if r.status >= 300:
                sys.exit(f"Не вдалося прочитати базу: {r.status} {await r.text()}")
            existing = {t["name"]: t for t in (await r.json())["tables"]}
        for name, fields in TABLES.items():
            if name not in existing:
                async with s.post(f"{API}/meta/bases/{base}/tables",
                                  json={"name": name, "fields": fields}) as r:
                    if r.status >= 300:
                        sys.exit(f"Таблиця {name}: {r.status} {await r.text()}")
                print(f"✅ створено таблицю «{name}» ({len(fields)} колонок)")
                continue
            t = existing[name]
            have = {x["name"] for x in t["fields"]}
            for fld in fields:
                if fld["name"] in have:
                    continue
                async with s.post(f"{API}/meta/bases/{base}/tables/{t['id']}/fields",
                                  json=fld) as r:
                    if r.status >= 300:
                        sys.exit(f"Колонка {name}.{fld['name']}: {r.status} {await r.text()}")
                print(f"➕ {name}: додано колонку «{fld['name']}»")
            print(f"✔️ таблиця «{name}» готова")


def csv_template(path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([x["name"] for x in WISHES])
        w.writerow(["jack", "Джек", "собака", "Gostomel Shelter", "img/jack.jpg", "Дрова на зиму",
                    "2 м³", "2500", "", "річ", "Короткий опис", "Лист Миколаю",
                    "Гостомель", "Відділення №1", "Прізвище Ім'я", "+380...", "", "checked", "", ""])
    print(f"Шаблон: {path}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--csv-template":
        csv_template(sys.argv[2])
        sys.exit(0)
    base, token = os.environ.get("AIRTABLE_BASE_ID"), os.environ.get("AIRTABLE_TOKEN")
    if not base or not token:
        sys.exit("Задайте AIRTABLE_BASE_ID і AIRTABLE_TOKEN (див. опис у файлі)")
    asyncio.run(setup(base, token))
