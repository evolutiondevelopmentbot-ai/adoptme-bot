"""Спільні об'єкти, які отримують обробники (через dispatcher workflow_data)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from .config import Config
from .db import Shelters, Store


@dataclass
class App:
    cfg: Config
    store: Store
    shelters: Shelters
    clock: Callable[[], float] = field(default=time.time)

    def now(self) -> float:
        return self.clock()

    def img_url(self, img: str) -> str:
        if not img:
            return ""
        if img.startswith("https://"):
            return img
        return f"{self.cfg.site_url}/{img.lstrip('/')}"

    def booking_closed(self) -> bool:
        if not self.cfg.booking_closes:
            return False
        from datetime import datetime, timedelta
        from .texts import KYIV
        end = datetime.fromisoformat(self.cfg.booking_closes).replace(tzinfo=KYIV) + timedelta(days=1)
        return self.now() >= end.timestamp()
