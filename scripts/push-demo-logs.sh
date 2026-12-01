#!/usr/bin/env bash
# Отправляет демонстрационные логи в Loki, пока скрипт не остановят (Ctrl+C).
#
# Использование:
#   ./scripts/push-demo-logs.sh            # 1 строка в секунду
#   INTERVAL=0.2 ./scripts/push-demo-logs.sh

set -euo pipefail

LOKI_URL="${LOKI_URL:-http://localhost:3100}"
INTERVAL="${INTERVAL:-1}"
LEVELS=(info warn error)

trap 'echo; echo "Остановлено."; exit 0' INT TERM
i=0

while true; do
  i=$((i + 1))
  level="${LEVELS[$((RANDOM % ${#LEVELS[@]}))]}"
  ts="$(( $(date +%s) * 1000000000 ))"

  if [ "$level" = "error" ]; then
    msg="demo error #$i: something failed (sample failure #$RANDOM)"
  else
    msg="demo log #$i: everything is fine"
  fi

  curl -fsS -X POST "$LOKI_URL/loki/api/v1/push" \
    -H 'Content-Type: application/json' \
    -d "{\"streams\":[{\"stream\":{\"job\":\"demo\",\"level\":\"$level\"},\"values\":[[\"$ts\",\"$msg\"]]}]}" \
    >/dev/null

  printf '[%s] %s\n' "$level" "$msg"

  # Поддержка дробных интервалов (например, 0.2) без обязательного GNU sleep.
  sleep "$INTERVAL" 2>/dev/null || sleep 1
done
