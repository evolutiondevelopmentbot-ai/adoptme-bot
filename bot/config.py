"""Налаштування бота. Усе береться зі змінних оточення (див. .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _float_list(name: str, default: str) -> list[float]:
    raw = _env(name, default)
    return [float(x) for x in raw.split(",") if x.strip()]


@dataclass
class Config:
    bot_token: str
    # Необов'язкова група для службових сповіщень (нова бронь, ТТН, автоскасування).
    # Підтримки людей через неї немає — «Написати команді» веде на SUPPORT_USERNAME.
    team_chat_id: int | None
    # Telegram id людей з команди, яким дозволені службові команди в цій групі.
    team_admin_ids: set[int]
    support_username: str
    site_url: str
    privacy_url: str
    db_path: Path
    wishes_path: Path
    # Тривалість «дня» в секундах. 86400 — бойовий режим; 60 — тест (день = хвилина).
    day_seconds: int
    hold_days: float
    # За скільки «днів» до дедлайну нагадувати.
    remind_before_days: list[float]
    # Через скільки годин нагадати тому, хто кинув заповнення, і коли видалити чернетку.
    draft_remind_hours: float
    draft_drop_hours: float
    # Через скільки днів після відправлення нагадати команді про фотоподяку.
    thanks_due_days: float
    max_active_per_user: int
    tick_seconds: int
    # Публічний JSON для сайту
    http_host: str
    http_port: int
    cors_origins: list[str]
    # Останній день, коли можна бронювати (YYYY-MM-DD, київський час). Порожньо — без обмеження.
    booking_closes: str
    # Хто обробляє персональні дані і до якої дати їх зберігаємо (YYYY-MM-DD, включно).
    pd_controller: str = "ГО «АДОПТМІ ДЕЙС»"
    pd_keep_until: str = "2027-01-31"
    # Airtable (необов'язково)
    airtable_token: str = ""
    airtable_base: str = ""
    airtable_bookings_table: str = "Учасники"
    airtable_wishes_table: str = "Бажання"
    airtable_wishes_enabled: bool = True
    timezone: str = "Europe/Kyiv"
    extra: dict = field(default_factory=dict)

    @property
    def hold_seconds(self) -> int:
        return int(self.hold_days * self.day_seconds)

    @property
    def airtable_enabled(self) -> bool:
        return bool(self.airtable_token and self.airtable_base)


def _load_dotenv(path: Path) -> None:
    """Мінімальний читач .env (без залежностей). Змінні оточення мають пріоритет."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:  # немає файлу або немає прав — змінні вже могли прийти від systemd
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #")[0].strip().strip('"').strip("'")
        os.environ.setdefault(k.strip(), v)


def load_config() -> Config:
    base = Path(__file__).resolve().parent.parent
    _load_dotenv(Path(os.environ.get("ENV_FILE", base / ".env")))
    team_chat = _env("TEAM_CHAT_ID")
    admins = {int(x) for x in _env("TEAM_ADMIN_IDS").replace(" ", "").split(",") if x}
    return Config(
        bot_token=_env("BOT_TOKEN"),
        team_chat_id=int(team_chat) if team_chat else None,
        team_admin_ids=admins,
        support_username=_env("SUPPORT_USERNAME").lstrip("@"),
        site_url=_env("SITE_URL", "https://adoptme-bazhannia.netlify.app").rstrip("/"),
        privacy_url=_env("PRIVACY_URL"),
        db_path=Path(_env("DB_PATH", str(base / "data" / "bot.sqlite3"))),
        wishes_path=Path(_env("WISHES_PATH", str(base / "data" / "wishes.json"))),
        day_seconds=_int("DAY_SECONDS", 86400),
        hold_days=float(_env("HOLD_DAYS", "3")),
        remind_before_days=_float_list("REMIND_BEFORE_DAYS", "1,0.125"),
        draft_remind_hours=float(_env("DRAFT_REMIND_HOURS", "2")),
        draft_drop_hours=float(_env("DRAFT_DROP_HOURS", "48")),
        thanks_due_days=float(_env("THANKS_DUE_DAYS", "6")),
        max_active_per_user=_int("MAX_ACTIVE_PER_USER", 3),
        tick_seconds=_int("TICK_SECONDS", 30),
        http_host=_env("HTTP_HOST", "0.0.0.0"),
        http_port=_int("PORT", _int("HTTP_PORT", 8080)),
        cors_origins=[o.strip().rstrip("/") for o in _env(
            "CORS_ORIGINS", "https://adoptme-bazhannia.netlify.app").split(",") if o.strip()],
        booking_closes=_env("BOOKING_CLOSES"),
        pd_controller=_env("PD_CONTROLLER", "ГО «АДОПТМІ ДЕЙС»"),
        pd_keep_until=_env("PD_KEEP_UNTIL", "2027-01-31"),
        airtable_token=_env("AIRTABLE_TOKEN"),
        airtable_base=_env("AIRTABLE_BASE_ID"),
        airtable_bookings_table=_env("AIRTABLE_BOOKINGS_TABLE", "Учасники"),
        airtable_wishes_table=_env("AIRTABLE_WISHES_TABLE", "Бажання"),
        # 1 — каталог бажань береться з Airtable; 0 — з файлу data/wishes.json
        airtable_wishes_enabled=_env("AIRTABLE_WISHES", "1") != "0",
    )
