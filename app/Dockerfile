FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY main.py ./

USER nobody

CMD ["python", "-u", "/app/main.py"]
