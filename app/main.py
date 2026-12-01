#!/usr/bin/env python3
"""Тестовое приложение для Loki.

При старте отправляет «архивный» массив логов (равномерно распределённый по
последним ARCHIVE_WINDOW_HOURS часам), затем с интервалом LOG_INTERVAL секунд
докидывает новые записи. Отправка идёт через send_log_to_loki() — POST
на /loki/api/v1/push. Если в Loki уже есть логи этого job за окно архива
(например, контейнер перезапустили), архив повторно не отправляется.
"""

from __future__ import annotations

import json
import math
import os
import random
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

LOKI_URL = os.getenv("LOKI_URL", "http://loki:3100").rstrip("/")
JOB_NAME = os.getenv("JOB_NAME", "demo-app")
LOG_INTERVAL = float(os.getenv("LOG_INTERVAL", "5"))
BATCH_SIZE = max(1, int(os.getenv("BATCH_SIZE", "2")))
ARCHIVE_SIZE = max(0, int(os.getenv("ARCHIVE_SIZE", "200")))
ARCHIVE_WINDOW_HOURS = max(0.1, float(os.getenv("ARCHIVE_WINDOW_HOURS", "24")))
ERROR_RATE = min(1.0, max(0.0, float(os.getenv("ERROR_RATE", "0.1"))))
PUSH_CHUNK = 100
MAX_RETRIES = 3

SERVICES = ("api", "checkout", "auth", "worker", "db")

INFO_MESSAGES = (
    "GET /api/v1/orders 200 {ms}ms request_id={rid}",
    "order {rid} created, 3 items, total=49.90",
    "cache hit key=user:{rid} ttl=300s",
    "user {rid} logged in from 10.0.0.{n}",
    "job batch-{rid} finished: processed={n} failed=0",
    "POST /api/v1/cart 201 {ms}ms request_id={rid}",
    "healthcheck ok, uptime={n}s",
)

WARN_MESSAGES = (
    "slow query detected: 812ms (request_id={rid})",
    "retrying payment-gateway attempt 2/3 (request_id={rid})",
    "queue depth={n} exceeds soft limit, consumer lag growing",
    "cache miss ratio 0.42 above threshold (key=user:{rid})",
)

ERROR_MESSAGES = (
    "POST /api/v1/payments 500 3ms request_id={rid}: upstream timeout",
    "connection refused to db:5432 after 3 retries",
    "timeout calling payment-gateway after 2000ms (request_id={rid})",
    "failed to commit transaction: deadlock detected, retry #{n}",
)


def _message(template: str) -> str:
    """Подставляет случайные значения в шаблон сообщения."""
    return template.format(ms=random.randint(3, 950), rid=random.randrange(16**8), n=random.randint(1, 500))


def _random_log(timestamp_ns: int) -> dict:
    """Формирует одну запись: уровень выбирается взвешенно (info/warn/error)."""
    roll = random.random()
    if roll < ERROR_RATE:
        level, template = "error", random.choice(ERROR_MESSAGES)
    elif roll < ERROR_RATE + 0.15:
        level, template = "warn", random.choice(WARN_MESSAGES)
    else:
        level, template = "info", random.choice(INFO_MESSAGES)

    return {
        "timestamp_ns": timestamp_ns,
        "message": _message(template),
        "labels": {
            "level": level,
            "service": random.choice(SERVICES),
            "source": "test-app",
        },
    }


def send_log_to_loki(logs: list[dict]) -> None:
    """POST /loki/api/v1/push с списком записей.

    Каждая запись: {"timestamp_ns": int, "message": str, "labels": dict}.
    Записи группируются по набору меток в отдельные streams и сортируются
    по времени (Loki требует возрастающий порядок внутри потока).
    """
    if not logs:
        return

    grouped: dict[tuple, tuple[dict, list]] = {}
    for item in logs:
        labels = {"job": JOB_NAME, **item.get("labels", {})}
        key = tuple(sorted(labels.items()))
        if key not in grouped:
            grouped[key] = (labels, [])
        timestamp = item.get("timestamp_ns") or time.time_ns()
        grouped[key][1].append([str(timestamp), item["message"]])

    payload = {
        "streams": [
            {"stream": labels, "values": sorted(values)}
            for labels, values in grouped.values()
        ]
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    for attempt in range(1, MAX_RETRIES + 1):
        request = urllib.request.Request(
            f"{LOKI_URL}/loki/api/v1/push",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                response.read()
            return
        except (urllib.error.URLError, OSError) as exc:
            detail = ""
            if isinstance(exc, urllib.error.HTTPError):
                detail = exc.read().decode("utf-8", "replace").strip()
            last_error = f"{exc} {detail}".strip()
            if attempt == MAX_RETRIES:
                raise RuntimeError(f"Loki push failed: {last_error}") from exc
            delay = 2 ** (attempt - 1)
            log(f"push failed ({last_error}), retry {attempt}/{MAX_RETRIES - 1} in {delay}s")
            time.sleep(delay)


def log(message: str) -> None:
    """Пишет сообщение в stdout контейнера (docker compose logs app)."""
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}", flush=True)


def loki_has_data(lookback_hours: float) -> bool:
    """Проверяет, есть ли в Loki записи этого job за указанный период."""
    hours = max(1, math.ceil(lookback_hours + 1))
    job = JOB_NAME.replace("\\", "\\\\").replace('"', '\\"')
    query = f'sum(count_over_time({{job="{job}"}}[{hours}h]))'
    url = f"{LOKI_URL}/loki/api/v1/query?{urllib.parse.urlencode({'query': query})}"

    with urllib.request.urlopen(url, timeout=10) as response:
        payload = json.loads(response.read())

    result = payload.get("data", {}).get("result") or []
    return bool(result) and float(result[0]["value"][1]) > 0


def send_archive() -> None:
    """Отправляет исторические логи, равномерно распределённые по окну."""
    if ARCHIVE_SIZE == 0:
        return

    now_ns = time.time_ns()
    window_ns = int(ARCHIVE_WINDOW_HOURS * 3600 * 1_000_000_000)
    start_ns = now_ns - window_ns
    step_ns = window_ns // ARCHIVE_SIZE

    archive = [_random_log(start_ns + index * step_ns) for index in range(ARCHIVE_SIZE)]
    for offset in range(0, len(archive), PUSH_CHUNK):
        chunk = archive[offset:offset + PUSH_CHUNK]
        send_log_to_loki(chunk)
        log(f"archive: sent {offset + len(chunk)}/{len(archive)} entries")

    log(
        f"archive complete: {ARCHIVE_SIZE} entries over {ARCHIVE_WINDOW_HOURS:g}h "
        f"for job={JOB_NAME}"
    )


def run_periodic() -> None:
    """Бесконечно добавляет новые логи с интервалом LOG_INTERVAL."""
    log(f"periodic mode: {BATCH_SIZE} log(s) every {LOG_INTERVAL:g}s")
    index = 0

    while not STOP:
        index += 1
        base_ns = time.time_ns()
        batch = [_random_log(base_ns + i * 1_000_000) for i in range(BATCH_SIZE)]
        try:
            send_log_to_loki(batch)
            for item in batch:
                log(f"{item['labels']['level']:5s} {item['labels']['service']:8s} {item['message']}")
        except RuntimeError as exc:
            log(f"failed to send batch #{index}: {exc}")

        deadline = time.monotonic() + LOG_INTERVAL
        while not STOP and time.monotonic() < deadline:
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))


def _stop(signum: int, _frame) -> None:
    global STOP
    STOP = True
    log(f"received signal {signum}, stopping...")

STOP = False


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    log(f"starting log generator: loki={LOKI_URL} job={JOB_NAME}")
    try:
        if ARCHIVE_SIZE and loki_has_data(ARCHIVE_WINDOW_HOURS):
            log(f"archive skipped: job={JOB_NAME} already has logs in the last {ARCHIVE_WINDOW_HOURS:g}h")
        else:
            send_archive()
        send_log_to_loki(
            [{
                "timestamp_ns": time.time_ns(),
                "message": "test application initialized",
                "labels": {"level": "info", "service": "test-app", "source": "test-app"},
            }]
        )
        run_periodic()
    except Exception as exc:  # noqa: BLE001 — контейнер должен упасть с понятной ошибкой
        log(f"fatal: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
