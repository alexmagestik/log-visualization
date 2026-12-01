# Log Visualization: Loki + Grafana

[![Validate](https://github.com/alexmagestik/log-visualization/actions/workflows/ci.yml/badge.svg)](https://github.com/alexmagestik/log-visualization/actions/workflows/ci.yml)

Готовый локальный стек для сбора, хранения и визуализации логов: **Grafana Loki 3.4** (хранилище + API приёма логов) и **Grafana 11** (UI). Всё поднимается одной командой, датасорс и стартовый дашборд провижинятся автоматически.

```text
┌───────────────┐   push (HTTP)   ┌─────────────────┐   query   ┌───────────────┐
│  Приложение   │ ──────────────> │      Loki       │ <──────── │    Grafana    │
│  / сборщик    │                 │   :3100         │           │    :3000      │
└───────────────┘                 └─────────────────┘           └───────────────┘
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

docker compose up -d
```

| Сервис | Адрес | Доступ |
| --- | --- | --- |
| Grafana | http://localhost:3000 | `admin` / `admin` (меняется через `.env`) |
| Loki API | http://localhost:3100 | без авторизации (только локально) |

После старта в Grafana уже есть:

- датасорс **Loki** (default), провижинится из `grafana/provisioning/datasources/loki.yml`;
- дашборд **Loki / Logs Overview** (папка `Loki`): объём логов по уровням, все записи, ошибки.

## Отправка логов

Простейший пуш через API:

```bash
curl -X POST http://localhost:3100/loki/api/v1/push \
  -H 'Content-Type: application/json' \
  -d "{\"streams\":[{\"stream\":{\"job\":\"demo\",\"level\":\"info\"},\"values\":[[\"$(date +%s)000000000\",\"hello loki\"]]}]}"
```

Демо-генератор (пишет `info`/`warn`/`error` раз в секунду, остановка — `Ctrl+C`):

```bash
chmod +x scripts/push-demo-logs.sh
./scripts/push-demo-logs.sh

# чаще и на другой адрес
INTERVAL=0.2 LOKI_URL=http://localhost:3100 ./scripts/push-demo-logs.sh
```

Запрос в Grafana → Explore:

```logql
{job="demo"}
```

Полезные примеры LogQL:

```logql
{job="demo"} |~ "(?i)error"                       # только ошибки
{job="demo"} | json                                # разбор JSON-логов
sum by (level) (rate({job="demo"}[5m]))            # частота по уровням
topk(5, sum by (job) (count_over_time({job=~".+"}[1h])))  # самые шумные job'ы
```

## Структура проекта

```text
.
├── docker-compose.yml
├── .env.example
├── loki/
│   └── config.yml                      # single-binary конфиг Loki
├── grafana/
│   └── provisioning/
│       ├── datasources/loki.yml        # автоподключение Loki
│       └── dashboards/
│           ├── dashboards.yml          # провайдер дашбордов
│           └── loki-overview.json      # стартовый дашборд
├── scripts/
│   └── push-demo-logs.sh               # демо-генератор логов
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

Внутри compose-сети Grafana обращается к Loki по `http://loki:3100` (переменная `LOKI_URL` в `docker-compose.yml`).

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

docker compose down              # остановить, данные сохраняются
docker compose down -v           # остановить и удалить данные (volumes)
docker compose pull && docker compose up -d   # обновить образы
```

## CI

`.github/workflows/ci.yml` на каждый push/PR:

1. валидирует `docker-compose.yml` (`docker compose config`);
2. проверяет конфиг Loki (`loki -verify-config`);
3. поднимает стек, пушит тестовую строку, читает её обратно и проверяет, что Grafana видит датасорс и дашборд.

## Безопасность

Стек рассчитан на **локальную разработку**:

- у Loki выключена авторизация;
- Grafana слушает `0.0.0.0` с дефолтным паролем, если не задан `.env`;
- TLS не настроен.

Для доступа извне добавьте reverse proxy с TLS, включите авторизацию в Loki (`auth_enabled: true`) и смените пароль Grafana.

## Лицензия

MIT — см. [LICENSE](LICENSE).
