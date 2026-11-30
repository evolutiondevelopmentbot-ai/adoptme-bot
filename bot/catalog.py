"""Каталог бажань: читання з файлу (формат site/data.js) або з таблиці Airtable «Бажання»
і приведення до одного формату."""
from __future__ import annotations

import json
import re
from pathlib import Path

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,62}$")

SPECIES = {"cat": "cat", "кіт": "cat", "кішка": "cat", "котик": "cat", "кит": "cat",
           "dog": "dog", "собака": "dog", "пес": "dog", "песик": "dog", "собачка": "dog"}
TYPES = {"item": "item", "річ": "item", "подарунок": "item", "товар": "item",
         "money": "money", "гроші": "money", "переказ": "money", "оплата": "money"}
STATUSES = {"": "", "available": "", "вільне": "",
            "booked": "booked", "заброньовано": "booked",
            "done": "done", "здійснено": "done"}

# Назви колонок у таблиці Airtable «Бажання».
AT = {
    "id": "id", "name": "Ім'я тваринки", "species": "Вид", "shelter": "Притулок",
    "img": "Фото (шлях на сайті)", "gift": "Подарунок", "amount": "Кількість",
    "price": "Ціна, грн", "priceMax": "Ціна до, грн", "type": "Тип",
    "short": "Коротко", "letter": "Лист Миколаю",
    "np_city": "НП місто", "np_branch": "НП відділення", "np_recipient": "НП отримувач",
    "np_phone": "НП телефон", "requisites": "Реквізити (для грошей)",
    "published": "Опубліковано", "status": "Ручний статус", "doneBy": "Здійснено ким (вручну)",
}


class CatalogError(ValueError):
    pass


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):  # single/multi select або lookup
        v = v[0] if v else ""
    if isinstance(v, dict):
        v = v.get("name", "")
    return str(v).strip()


def _int(v):
    if v in (None, ""):
        return None
    try:
        return int(float(str(v).replace(" ", "").replace(",", ".")))
    except ValueError:
        raise CatalogError(f"не число: {v!r}")


def normalize(raw: dict) -> dict:
    wid = _s(raw.get("id"))
    if not ID_RE.match(wid):
        raise CatalogError(f"некоректний id {wid!r} (лише латиниця, цифри, _ і -)")
    np = raw.get("np") or {}
    w = {
        "id": wid,
        "name": _s(raw.get("name")),
        "species": SPECIES.get(_s(raw.get("species")).lower(), ""),
        "shelter": _s(raw.get("shelter")),
        "img": _s(raw.get("img")),
        "gift": _s(raw.get("gift")),
        "amount": _s(raw.get("amount")),
        "price": _int(raw.get("price")),
        "priceMax": _int(raw.get("priceMax")),
        "type": TYPES.get(_s(raw.get("type")).lower() or "item"),
        "short": _s(raw.get("short")),
        "letter": _s(raw.get("letter")),
        "np_city": _s(raw.get("np_city") or np.get("city")),
        "np_branch": _s(raw.get("np_branch") or np.get("branch")),
        "np_recipient": _s(raw.get("np_recipient") or np.get("recipient")),
        "np_phone": _s(raw.get("np_phone") or np.get("phone")),
        "requisites": _s(raw.get("requisites")),
        "published": raw.get("published", True) not in (False, 0, "0", "", None),
        "status": STATUSES.get(_s(raw.get("status")).lower(), ""),
        "doneBy": _s(raw.get("doneBy")),
    }
    if not w["name"] or not w["gift"] or not w["shelter"]:
        raise CatalogError(f"{wid}: потрібні ім'я, подарунок і притулок")
    if w["type"] is None:
        raise CatalogError(f"{wid}: тип має бути «річ» або «гроші»")
    if w["status"] != "done":
        w["doneBy"] = ""
    return w


def normalize_all(raws: list[dict]) -> tuple[list[dict], list[str]]:
    """Повертає (коректні бажання, помилки). Дублікати id — помилка."""
    out, errors, seen = [], [], set()
    for r in raws:
        try:
            w = normalize(r)
        except CatalogError as ex:
            errors.append(str(ex))
            continue
        if w["id"] in seen:
            errors.append(f"{w['id']}: дублікат id")
            continue
        seen.add(w["id"])
        out.append(w)
    return out, errors


def from_file(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    raws = data["wishes"] if isinstance(data, dict) else data
    wishes, errors = normalize_all(raws)
    if errors:
        raise CatalogError("; ".join(errors))
    return wishes


def from_airtable_records(records: list[dict]) -> tuple[list[dict], list[str]]:
    raws = []
    for rec in records:
        f = rec.get("fields", {})
        if not _s(f.get(AT["id"])):
            continue  # порожній рядок у таблиці
        raws.append({k: f.get(col) for k, col in AT.items()} |
                    {"published": bool(f.get(AT["published"]))})
    return normalize_all(raws)
