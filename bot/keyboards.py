from __future__ import annotations

from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
                           ReplyKeyboardMarkup, ReplyKeyboardRemove)

from . import texts as T


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=T.BTN_SENT)],
                  [KeyboardButton(text=T.BTN_MY), KeyboardButton(text=T.BTN_FAQ)],
                  [KeyboardButton(text=T.BTN_TEAM)]],
        resize_keyboard=True, is_persistent=True)


def share_phone() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=T.BTN_SHARE_PHONE, request_contact=True)]],
        resize_keyboard=True, one_time_keyboard=True)


REMOVE = ReplyKeyboardRemove()


def ik(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    """Рядки кнопок: (текст, callback_data) або (текст, 'url:https://…')."""
    out = []
    for row in rows:
        r = []
        for text, data in row:
            if data.startswith("url:"):
                r.append(InlineKeyboardButton(text=text, url=data[4:]))
            else:
                r.append(InlineKeyboardButton(text=text, callback_data=data))
        out.append(r)
    return InlineKeyboardMarkup(inline_keyboard=out)


def site(url: str) -> InlineKeyboardMarkup:
    return ik([(T.BTN_SITE, "url:" + url)])
