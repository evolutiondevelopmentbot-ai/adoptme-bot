# Бот «Різдвяні бажання звірят»

Telegram-бот для бронювання бажань тваринок + публічний JSON зі статусами для сайту.

**Стек:** Python 3.11+, aiogram 3, SQLite (джерело правди для броней), aiohttp (JSON), Airtable (робоче місце команди).
Один процес: бот (long polling) + планувальник + HTTP-сервер.

## Як усе влаштовано

```
Сайт (Netlify, статичний) ──GET /wishes.json──►  Бот на VPS  ◄──API──►  Airtable
     │ кнопка «Забронювати»                       (SQLite)              «Бажання»  — каталог (веде команда)
     └──► t.me/<бот>?start=w_<id> ──► Telegram ──►                       «Учасники» — броні (бот) + дії команди
```

- **Каталог бажань** — таблиця Airtable «Бажання» (або `data/wishes.json`, якщо `AIRTABLE_WISHES=0`). Бот перечитує її кожні `TICK_SECONDS`.
- **Броні** — у SQLite бота (атомарність: двох броней на одне бажання база не допустить). Бот дзеркалить їх у «Учасники».
- **Команда** працює в «Учасниках»: ставить «Отримано», додає «Фото подяки», за потреби «Скасувати» / «Продовжити до» / «Підпис (правка)». Бот підхоплює зміни протягом `TICK_SECONDS`.
- **Сайт** читає `GET /wishes.json` — лише публічні поля.

## Сценарій дарувальника

1. `/start w_<id>` → перевірка id по каталогу (payload не довіряємо) → картка з фото → «Так, бронюю».
2. **Згода на обробку даних** → ім'я та прізвище → телефон (кнопка або вручну) → фіз/юрособа (+ назва) → анонімно / з підписом.
3. Підсумок → «Підтверджую» → **атомарна бронь на 3 дні** → інструкція (адреса НП бажання або реквізити).
4. «Я відправив(-ла)» → ТТН (14 цифр) або скрін переказу → подяка. Скрін вантажиться в Airtable.
5. Команда: «Отримано» → «здійснено» на сайті + повідомлення людині; «Фото подяки» → подяка від тваринки з цим фото.

Повторне бронювання підставляє збережені дані. Ліміт активних броней на людину — `MAX_ACTIVE_PER_USER` (3).
«Написати команді» — посилання на `SUPPORT_USERNAME`.

**Бажання без адреси НП (для речей) або без реквізитів (для грошей), а також без галочки «Опубліковано» — не з'являються в JSON і не бронюються.**

### Таймери (кожні `TICK_SECONDS`)
- нагадування за добу і за 3 год до дедлайну (`REMIND_BEFORE_DAYS=1,0.125`);
- автоскасування в дедлайн → людині повідомлення, бажання знову вільне;
- кинута форма: нагадування через 2 год («бронь недійсна»), видалення через 48 год;
- немає фото-подяки через 6 днів після відправлення → галочка «Нагадати про фото» в Airtable;
- після `BOOKING_CLOSES` (15.12) — «Акція завершена, дякуємо!» + сайт; чинні броні працюють далі;
- після `PD_KEEP_UNTIL` (31.01.2027) — ПІБ, телефони, Telegram-id і скріни видаляються автоматично (і в Airtable). Лишається статистика й публічні підписи.

**Тестовий режим:** `DAY_SECONDS=600`, `TICK_SECONDS=5` — «день» = 10 хв, бронь 30 хв, нагадування за 10 і за 1,25 хв.

## JSON для сайту

`GET https://<хост>/wishes.json`, CORS — лише домени з `CORS_ORIGINS`, кеш 30 с:

```json
{"wishes": [{"id": "jack", "name": "Джек", "species": "dog", "shelter": "Gostomel Shelter",
  "img": "img/jack.jpg", "gift": "Дрова на зиму", "amount": "2 м³", "price": 2500, "priceMax": null,
  "type": "item", "short": "…", "letter": "…", "status": "available", "doneBy": ""}],
 "updatedAt": 1764500000}
```

`species`: `cat` | `dog` | `""`. `status`: `available` | `booked` | `done`. `doneBy` — підпис в орудному відмінку або `""` (анонімно).
`/health` → `ok`.

## Airtable

**Бойова база вже створена:** «AdoptMe — Різдвяні бажання звірят» (`appqqgKMrMxJ2iboM`), робочий простір Gostomel Shelter.
У «Бажаннях» — 4 тестові рядки з позначкою ТЕСТ (видалити перед запуском). Боту потрібен лише токен.

Для нової бази (наприклад, окремої тестової):

1. Створити порожню базу, токен (scopes `data.records:read/write`, `schema.bases:read/write`, доступ лише до цієї бази).
2. `AIRTABLE_TOKEN=… AIRTABLE_BASE_ID=… .venv/bin/python scripts/airtable_setup.py` — створить таблиці «Бажання» і «Учасники» з усіма колонками й описами.
3. Каталог: імпорт CSV у «Бажання» (шаблон: `python scripts/airtable_setup.py --csv-template wishes.csv`).
   `id` після запуску не змінювати — на нього посилаються броні й посилання на сайті.

У «Учасниках» колонки з описом «КОМАНДА: …» заповнює команда, решту — бот (ручні правки бот перезапише).
Помилки в рядках «Бажання» (некоректний id, дубль, немає імені) — у лог і в `TEAM_CHAT_ID`, якщо задано.

## Розгортання на VPS (Ubuntu/Debian)

```bash
sudo apt install -y python3-venv sqlite3 caddy
sudo useradd -r -s /usr/sbin/nologin adoptme
sudo git clone https://github.com/evolutiondevelopmentbot-ai/adoptme-bot /opt/adoptme-bot
cd /opt/adoptme-bot && sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
sudo cp .env.example .env && sudo nano .env          # токени, SUPPORT_USERNAME, ...
sudo mkdir -p data && sudo chown -R adoptme:adoptme data && sudo chmod 600 .env && sudo chown adoptme .env
sudo cp deploy/adoptme-bot@.service /etc/systemd/system/
sudo systemctl enable --now adoptme-bot@adoptme-bot
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile && sudo nano /etc/caddy/Caddyfile   # свій домен
sudo systemctl reload caddy
```

- Поки немає домену — `<IP-з-дефісами>.sslip.io` у Caddyfile дає справжній HTTPS.
- **Тестовий бот** — друга копія в `/opt/adoptme-bot-test` зі своїм `.env` (інший `BOT_TOKEN`, `PORT=8081`, `DAY_SECONDS=600`, окрема база Airtable або `AIRTABLE_WISHES=0`), `systemctl enable --now adoptme-bot@adoptme-bot-test`. JSON тестового — `https://<хост>/test/wishes.json`.
- Бекап: `deploy/backup.sh` у cron раз на добу.
- Оновлення: `cd /opt/adoptme-bot && sudo git pull && sudo systemctl restart adoptme-bot@adoptme-bot`.
- Логи: `journalctl -u adoptme-bot@adoptme-bot -f`.

⚠️ **Лише один екземпляр на один токен.** ⚠️ `data/bot.sqlite3` і `.env` — персональні дані й секрети: не комітити, не віддавати.

## Службова група (необов'язково)

`TEAM_CHAT_ID` — група, куди бот шле помилки каталогу й звіт про видалення даних, і де працюють запасні команди:
`/bookings`, `/booking N`, `/received N`, `/thanks N` (з фото), `/extend N днів`, `/cancel N`, `/sign N текст|-`, `/export` (CSV), `/reload`.

## Тексти

Усі тексти — `bot/texts.py`. Документ для погодження: `python scripts/render_texts.py` → `docs/texty-bota.md`.

## Тести

```bash
.venv/bin/pip install pytest pytest-asyncio && .venv/bin/pytest -q
```
25 тестів: сценарій, згода до збору даних, подвійне бронювання (у т.ч. 20 паралельних з'єднань), таймери на 3 дні,
бажання без адреси, закриття 15.12, видалення даних, приватність JSON, Airtable (каталог, дзеркало, «Отримано»,
фото подяки, скасування, продовження, підпис, вивантаження скрінів) — на фейковому API.
