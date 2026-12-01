# Log Visualization: Loki + Grafana

[![Validate](https://github.com/alexmagestik/log-visualization/actions/workflows/ci.yml/badge.svg)](https://github.com/alexmagestik/log-visualization/actions/workflows/ci.yml)

Готовый локальный стек для сбора, хранения и визуализации логов: **Grafana Loki 3.4** (хранилище + API приёма логов), **Grafana 11** (UI) и тестовое приложение-генератор, которое сразу наполняет систему логами.

```text
┌──────────────────┐   push (HTTP)   ┌─────────────────┐   query   ┌───────────────┐
│ app + generator  │ ──────────────> │      Loki       │ <──────── │    Grafana    │
│  (log-generator) │                 │   :3100         │           │    :3000      │
└──────────────────┘                 └─────────────────┘           └───────────────┘
                                      named volume                   named volume
                                       loki-data                      grafana-data
```

## Быстрый старт

Требуется Docker с плагином Compose v2.

```bash
git clone https://github.com/alexmagestik/log-visualization.git
cd log-visualization

# опционально: свои логин/пароль/порты
cp .env.example .env

docker compose up -d --build
```

| Сервис | Адрес | Доступ |
| --- | --- | --- |
| Grafana | http://localhost:3000 | `admin` / `admin` (меняется через `.env`) |
| Loki API | http://localhost:3100 | без авторизации (только локально) |
| Генератор логов | — | пишет в Loki и в `docker compose logs -f app` |

После старта в Grafana уже есть:

- датасорс **Loki** (default), провижинится из `grafana/provisioning/datasources/loki.yml`;
- дашборд **Loki / Logs Overview** (папка `Loki`): объём логов по уровням, все записи, ошибки;
- дашборд **Loki / Log Analysis** (папка `Loki`): таблица последних логов по меткам и круговая диаграмма распределения по уровню;
- данные: тестовое приложение загружает архив логов и продолжает добавлять новые.

## Тестовое приложение

Сервис `app` (контейнер `log-generator`, образ собирается из `app/Dockerfile`) — Python-приложение без внешних зависимостей:

1. **при инициализации** генерирует архив из `ARCHIVE_SIZE` записей с метками `job=demo-app`, `level`, `service`, `source=test-app` и отправляет их пачками по 100. Метки времени равномерно распределены по последним `ARCHIVE_WINDOW_HOURS` часам, поэтому графики сразу заполнены историей. Если в Loki уже есть логи этого job за окно архива (например, контейнер перезапустили), архив повторно не отправляется;
2. **дальше по циклу** каждые `LOG_INTERVAL` секунд отправляет `BATCH_SIZE` новых логов с текущим временем;
3. при ошибке отправки делает до 3 попыток с экспоненциальной паузой, при `SIGTERM`/`Ctrl+C` корректно завершается.

Вся отправка идёт через функцию `send_log_to_loki()` в `app/main.py`: она группирует записи по набору меток в `streams`, сортирует их по времени и делает `POST {LOKI_URL}/loki/api/v1/push`.

Проверить в Grafana → Explore:

```logql
{job="demo-app"}
{job="demo-app", level="error"}
sum by (level) (rate({job="demo-app"}[1m]))
```

Посмотреть, что генерируется:

```bash
docker compose logs -f app
```

Перезапуск `docker compose restart app` безопасен: архив не отправляется повторно, если логи уже есть в Loki, и приложение продолжает с периодических записей.

### Параметры генератора

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `APP_JOB_NAME` | `demo-app` | Значение метки `job` |
| `ARCHIVE_SIZE` | `200` | Сколько архивных логов отправить при старте |
| `ARCHIVE_WINDOW_HOURS` | `24` | За какой период распределить архив |
| `LOG_INTERVAL` | `5` | Интервал отправки новых логов, секунды |
| `BATCH_SIZE` | `2` | Сколько логов отправлять за одну итерацию |
| `ERROR_RATE` | `0.1` | Доля `error`-логов (0..1) |

Пример: `ARCHIVE_SIZE=1000 LOG_INTERVAL=1 docker compose up -d app`.

## Отправка логов вручную

Пуш произвольного сообщения через API:

```bash
curl -X POST http://localhost:3100/loki/api/v1/push \
  -H 'Content-Type: application/json' \
  -d "{\"streams\":[{\"stream\":{\"job\":\"demo\",\"level\":\"info\"},\"values\":[[\"$(date +%s)000000000\",\"hello loki\"]]}]}"
```

Демо-скрипт для нагрузки вручную (пишет `info`/`warn`/`error` раз в секунду, остановка — `Ctrl+C`):

```bash
chmod +x scripts/push-demo-logs.sh
./scripts/push-demo-logs.sh

# чаще и на другой адрес
INTERVAL=0.2 LOKI_URL=http://localhost:3100 ./scripts/push-demo-logs.sh
```

Полезные примеры LogQL:

```logql
{job="demo-app"} |~ "(?i)error"                   # только ошибки генератора
{job=~".+"} |~ "(?i)error|fail|panic"             # ошибки по всем источникам
sum by (level) (rate({job="demo-app"}[5m]))       # частота по уровням
topk(5, sum by (job) (count_over_time({job=~".+"}[1h])))  # самые шумные job'ы
```

## Дашборды

Оба дашборда лежат в `grafana/provisioning/dashboards/` и подхватываются при старте Grafana:

- **Loki / Logs Overview** — объём логов по уровням (timeseries), все записи и ошибки;
- **Loki / Log Analysis**:
  1. **Последние логи по метке** — панель Table с запросом `{job=~".+"}`. Трансформации `Extract fields` (раскрывает объект `labels` в колонки) и `Organize fields` оставляют `Time`, `level`, `service`, `Line`;
  2. **Распределение логов по уровню** — Pie chart с instant-запросом `sum by (level) (count_over_time({job=~".+"}[$__range]))` и трансформацией `Labels to fields`, поэтому каждый уровень — отдельный сектор с фиксированным цветом (error — красный, warn — оранжевый, info — зелёный).

Оба дашборда доступны в папке `Loki`. Правки через UI сохраняются только в базе Grafana: чтобы зафиксировать их в репозитории, экспортируйте JSON дашборда и обновите соответствующий файл.

## Скриншоты

**Loki / Logs Overview** — объём логов по уровням, все записи и ошибки:

<img src="docs/screenshots/logs-overview.jpg" alt="Дашборд Loki / Logs Overview" width="900">

**Loki / Log Analysis** — таблица последних логов по меткам и круговая диаграмма распределения по уровню:

<img src="docs/screenshots/log-analysis.jpg" alt="Дашборд Loki / Log Analysis" width="900">

## Структура проекта

```text
.
├── docker-compose.yml
├── .env.example
├── app/
│   ├── Dockerfile                       # python:3.12-alpine, без зависимостей
│   └── main.py                          # генератор + send_log_to_loki()
├── loki/
│   └── config.yml                      # single-binary конфиг Loki
├── grafana/
│   └── provisioning/
│       ├── datasources/loki.yml        # автоподключение Loki
│       └── dashboards/
│           ├── dashboards.yml          # провайдер дашбордов
│           ├── loki-overview.json      # обзорный дашборд
│           └── log-analysis.json       # таблица по меткам + pie chart
├── scripts/
│   └── push-demo-logs.sh               # ручной генератор нагрузки
├── docs/
│   └── screenshots/                    # скриншоты дашбордов
│       ├── logs-overview.jpg
│       └── log-analysis.jpg
└── .github/workflows/ci.yml            # валидация compose/конфига + smoke-тест
```

## Конфигурация

### Переменные окружения (`.env`)

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `GF_ADMIN_USER` | `admin` | Логин администратора Grafana |
| `GF_ADMIN_PASSWORD` | `admin` | Пароль администратора Grafana |
| `GRAFANA_PORT` | `3000` | Порт Grafana на хосте |
| `LOKI_PORT` | `3100` | Порт Loki на хосте |
| `APP_JOB_NAME` | `demo-app` | Метка `job` тестового приложения |
| `ARCHIVE_SIZE` | `200` | Размер архива при старте |
| `ARCHIVE_WINDOW_HOURS` | `24` | Окно архива, часы |
| `LOG_INTERVAL` | `5` | Интервал новых логов, секунды |
| `BATCH_SIZE` | `2` | Логов за итерацию |
| `ERROR_RATE` | `0.1` | Доля `error`-логов |

Внутри compose-сети Grafana и генератор обращаются к Loki по `http://loki:3100` (переменная `LOKI_URL` в `docker-compose.yml`).

### Loki

`loki/config.yml` — режим single-binary:

- файловое хранилище (`/loki/chunks`) и TSDB-индексы, схема **v13**;
- `auth_enabled: false` — без мультитенантности и авторизации;
- structured metadata включена (Loki сам проставляет `detected_level`);
- retention **31 день** (`limits_config.retention_period`, компактор удаляет старые данные);
- приём сэмплов старше 7 дней отклоняется.

### Grafana

- Провижининг только для чтения из `grafana/provisioning` (датасорс и дашборды).
- `GF_USERS_ALLOW_SIGN_UP=false` — самостоятельная регистрация выключена.

## Обслуживание

```bash
docker compose ps                # статус и healthcheck
docker compose logs -f loki      # логи Loki
docker compose logs -f grafana   # логи Grafana
docker compose logs -f app       # что генерирует приложение

docker compose down              # остановить, данные сохраняются
docker compose down -v           # остановить и удалить данные (volumes)
docker compose pull && docker compose up -d --build   # обновить образы и пересобрать app
```

## CI

`.github/workflows/ci.yml` на каждый push/PR:

1. валидирует `docker-compose.yml` (`docker compose config`);
2. проверяет конфиг Loki (`loki -verify-config`);
3. собирает образ приложения и поднимает стек;
4. пушит тестовую строку, читает её обратно, проверяет, что генератор загрузил архив (`{job="demo-app"}` ≥ 100 строк), а Grafana видит датасорс и оба дашборда;
5. перезапускает `app` и проверяет, что архив не отправляется повторно (защита от дублей).

## Безопасность

Стек рассчитан на **локальную разработку**:

- у Loki выключена авторизация;
- Grafana слушает `0.0.0.0` с дефолтным паролем, если не задан `.env`;
- TLS не настроен.

Для доступа извне добавьте reverse proxy с TLS, включите авторизацию в Loki (`auth_enabled: true`) и смените пароль Grafana.

## Лицензия

MIT — см. [LICENSE](LICENSE).
