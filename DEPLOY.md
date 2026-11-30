# Розгортання бота акції на сервері притулку: покроково

## Як це влаштовано і чому не заважає притулку

```
Сайт (Netlify, https)  ──/api/wishes.json──►  Netlify проксує  ──http──►  сервер:8190  (бот акції)
Telegram ◄── бот сам підключається назовні (long polling), вхідних портів не потребує
GitHub Actions ──SSH──► сервер: /opt/adoptme-bot (бойовий), /opt/adoptme-bot-test (тестовий)
```

| Що є на сервері притулку | Чи чіпаємо |
|---|---|
| `/opt/chipbase` (база чипів, бот, сайт) і Caddy на портах **80/443** | ❌ ні |
| `/opt/shelter-crm` (CRM), порт **8100** | ❌ ні |
| Їхні Docker-проєкти, мережі, образи, `.env`, SSH-ключі, cron | ❌ ні |
| Docker | лише використовуємо (вже стоїть) |

**Що бот акції додає на сервер:**
- теки `/opt/adoptme-bot` і `/opt/adoptme-bot-test` (код, `.env`, `data/` — база броней);
- Docker-проєкти `adoptme-bot` і `adoptme-bot-test` з окремою мережею, обмеженням 256 МБ пам'яті й 0,5 CPU;
- порти **8190** (бойовий) і **8191** (тестовий), назовні доступні лише `/wishes.json` і `/health`;
- якщо на сервері увімкнено `ufw`, у ньому з'являється правило для цих портів із поміткою `adoptme-bot`;
- окремий SSH-ключ `adoptme-deploy` для розгортання.

Прибрати все це можна однією командою (див. крок 10). Перенести на інший сервер — за 15 хвилин (крок 11).

---

## Крок 1. Погодити з притулком
Одне повідомлення відповідальній людині: «На вашому сервері працюватиме окремий бот акції „Різдвяні бажання звірят“. Він використовує окремі теки й порти 8190/8191, обмежений по пам'яті, ваші бот, сайт і CRM не зачіпає. Після акції приберемо».

## Крок 2. IP сервера і доступ до нього
IP лежить у секреті `DEPLOY_HOST` репозиторію `gostomel-chip-bot`, але GitHub не показує значення секретів. Тому візьми IP і SSH-доступ там, звідки їх брав, коли налаштовував бота чипів: панель хостинг-провайдера (Hetzner / DigitalOcean / …) або свій менеджер паролів.

Перевір вхід: `ssh root@<IP>`.

## Крок 3. Окремий SSH-ключ для розгортання (на своєму комп'ютері)
```bash
ssh-keygen -t ed25519 -C adoptme-deploy -f ~/.ssh/adoptme_deploy -N ""
ssh-copy-id -i ~/.ssh/adoptme_deploy.pub root@<IP>
```
Перевір: `ssh -i ~/.ssh/adoptme_deploy root@<IP> echo ok` має вивести `ok`.

> Навіщо окремий ключ: коли акція закінчиться, ти видалиш лише його рядок у `~/.ssh/authorized_keys`, і доступ бота чипів не постраждає.

## Крок 4. Порт у фаєрволі провайдера (якщо він є)
Якщо в панелі хостингу є **Firewall** (у Hetzner це Cloud Firewall), додай вхідне правило **TCP 8191** (тестовий бот). Порт 8190 додаси перед запуском.

## Крок 5. Токени
1. **Тестовий бот**: токен від @BotFather для бота, якого ти створив.
2. **Airtable**: https://airtable.com/create/tokens → Create token
   - Scopes: `data.records:read`, `data.records:write`;
   - Access: лише база **AdoptMe — Різдвяні бажання звірят**.
3. **Username акаунта підтримки** від клієнта. Поки його немає, залиш порожнім: бот відповість, що контакт уточнюється.

## Крок 6. Секрети в GitHub
https://github.com/evolutiondevelopmentbot-ai/adoptme-bot → **Settings → Secrets and variables → Actions → New repository secret**

| Назва | Значення |
|---|---|
| `DEPLOY_HOST` | IP сервера |
| `DEPLOY_USER` | `root` |
| `DEPLOY_SSH_KEY` | **увесь** вміст файлу `~/.ssh/adoptme_deploy` (приватний, без `.pub`), разом із рядками `-----BEGIN…` і `-----END…` |
| `ENV_FILE_TEST` | блок нижче, з твоїми токенами |

`ENV_FILE_TEST` (без коментарів і без лапок; Docker читає рядки буквально):
```
BOT_TOKEN=токен_тестового_бота
SITE_URL=https://adoptme-bazhannia.netlify.app
CORS_ORIGINS=https://adoptme-bazhannia.netlify.app
SUPPORT_USERNAME=
AIRTABLE_TOKEN=токен_airtable
AIRTABLE_BASE_ID=appqqgKMrMxJ2iboM
AIRTABLE_BOOKINGS_TABLE=Учасники (тест)
AIRTABLE_WISHES=1
BOOKING_CLOSES=2026-12-15
PD_CONTROLLER=ГО «АДОПТМІ ДЕЙС»
PD_KEEP_UNTIL=2027-01-31
MAX_ACTIVE_PER_USER=3
DAY_SECONDS=600
TICK_SECONDS=10
```
`DAY_SECONDS=600` означає, що «день» триває 10 хвилин: бронь діє 30 хв, нагадування приходять за 10 і за 1,25 хв, автоскасування видно одразу на тесті. Броні тестового бота пишуться в окрему таблицю **«Учасники (тест)»**.

## Крок 7. Запуск тестового бота
GitHub → **Actions → Deploy → Run workflow → target: `test` → Run**.
Через 2–3 хвилини задача має стати зеленою, а в кроці «Перевірити, що бот працює» з'явиться напис `✅ adoptme-bot-test працює`.

Перевір у браузері: `http://<IP>:8191/health` має показати `ok`, а `http://<IP>:8191/wishes.json` — тестові бажання.

Далі кожен push у `main` оновлює тестовий бот автоматично. Логи можна дивитися без SSH: **Actions → Bot logs → Run workflow**.

## Крок 8. Владу: підключити сайт
Передай Владу:
1. **Username тестового бота**, для `CONFIG.botUsername`.
2. Рядки для файлу **`_redirects`** у корені сайту (Netlify сам віддасть дані по https з домену сайту, тож CORS і сертифікати не потрібні):
   ```
   /api-test/wishes.json   http://<IP>:8191/wishes.json   200!
   /api/wishes.json        http://<IP>:8190/wishes.json   200!
   ```
   Сайт читає `/api-test/wishes.json` до запуску й `/api/wishes.json` після. Формат описано в README, розділ «JSON для сайту».

## Крок 9. Запуск 07.12 (бойовий бот)
1. Створити бойового бота з фінальною назвою в @BotFather.
2. В Airtable «Бажання» видалити рядки з позначкою **ТЕСТ**; переконатися, що в кожного бажання стоїть «Опубліковано» і заповнено НП або реквізити.
3. Секрет **`ENV_FILE_PROD`** такий самий, як тестовий, крім:
   ```
   BOT_TOKEN=токен_бойового_бота
   AIRTABLE_BOOKINGS_TABLE=Учасники
   DAY_SECONDS=86400
   TICK_SECONDS=30
   SUPPORT_USERNAME=акаунт_підтримки
   ```
4. Відкрити в фаєрволі провайдера **TCP 8190**.
5. **Actions → Deploy → Run workflow → target: `prod`**, дочекатися `✅ adoptme-bot працює`.
6. Влад перемикає сайт на `/api/wishes.json` і бойовий username.
7. Тестовий бот прибрати (крок 10, `adoptme-bot-test 8191`) або залишити для перевірок.

## Крок 10. Прибрати бота з сервера (будь-коли)
```bash
ssh root@<IP>
bash /opt/adoptme-bot/deploy/backup.sh adoptme-bot            # якщо потрібна копія броней
bash /opt/adoptme-bot-test/deploy/remove.sh adoptme-bot-test 8191
bash /opt/adoptme-bot/deploy/remove.sh adoptme-bot 8190
nano ~/.ssh/authorized_keys                                    # видалити рядок adoptme-deploy
```
Скрипт зупиняє лише контейнери `adoptme-bot*`, видаляє їхні образи й теки `/opt/adoptme-bot*` і прибирає правила `ufw` для 8190/8191. Інших проєктів він не торкається. Порти в панелі провайдера закрий вручну.

## Крок 11. Перенести на інший сервер
1. Новий сервер: кроки 3–4 (ключ, порт).
2. Зробити копію бази на старому сервері й перенести її:
   ```bash
   ssh root@<старий-IP> 'bash /opt/adoptme-bot/deploy/backup.sh adoptme-bot'
   scp root@<старий-IP>:/opt/adoptme-bot/data/backups/bot-*.sqlite3 ./
   ssh root@<новий-IP> 'mkdir -p /opt/adoptme-bot/data'
   scp bot-<дата>.sqlite3 root@<новий-IP>:/opt/adoptme-bot/data/bot.sqlite3
   ssh root@<новий-IP> 'chown -R 10001 /opt/adoptme-bot/data'
   ```
3. Зупинити бота на старому сервері (крок 10). **Два боти з одним токеном одночасно працювати не можуть.**
4. У GitHub змінити `DEPLOY_HOST` (і ключ, якщо інший) → Actions → Deploy → `prod`.
5. Влад змінює IP у `_redirects`.

Telegram і Airtable від сервера не залежать, тож там нічого міняти не треба.

---

### Якщо щось не працює
- **Deploy: «розгортання пропущено»**: не задано `DEPLOY_HOST` або `ENV_FILE_TEST`/`ENV_FILE_PROD`.
- **Помилка на кроці «SSH-ключ» або «Підготувати сервер»**: неправильний `DEPLOY_SSH_KEY` (треба приватний ключ цілком) або ключ не доданий на сервер (крок 3).
- **`http://<IP>:8191/health` не відкривається, хоча Deploy зелений**: порт закритий у фаєрволі провайдера (крок 4).
- **Бот мовчить**: подивись **Actions → Bot logs**. Помилка `409 Conflict` означає, що той самий токен уже працює деінде.
