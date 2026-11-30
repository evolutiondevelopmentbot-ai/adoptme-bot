"""Спільні об'єкти, які отримують обробники (через dispatcher workflow_data)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import Config
from .db import Store


@dataclass
class App:
    cfg: Config
    store: Store
    clock: Callable[[], float] = field(default=time.time)
    airtable: Any = None  # AirtableSync, якщо налаштовано

    def now(self) -> float:
        return self.clock()

    def img_url(self, img: str) -> str:
        if not img:
            return ""
        if img.startswith("https://"):
            return img
        return f"{self.cfg.site_url}/{img.lstrip('/')}"

    def booking_closed(self) -> bool:
        return bool(self.cfg.booking_closes) and self.now() >= end_of_day(self.cfg.booking_closes)

    def purge_due(self) -> bool:
        return bool(self.cfg.pd_keep_until) and self.now() >= end_of_day(self.cfg.pd_keep_until)


def end_of_day(date_str: str) -> float:
    """Кінець дня YYYY-MM-DD за київським часом (unix)."""
    from datetime import datetime, timedelta
    from .texts import KYIV
    d = datetime.fromisoformat(date_str[:10]).replace(tzinfo=KYIV)
    return (d + timedelta(days=1)).timestamp()
