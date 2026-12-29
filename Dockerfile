FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system rtrs && useradd --system --gid rtrs --home-dir /app --shell /usr/sbin/nologin rtrs

COPY pyproject.toml README.md ./
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
COPY docs ./docs
COPY examples ./examples

RUN python -m pip install --upgrade pip==26.3.1 && pip install --timeout 120 --retries 5 --no-cache-dir -c docs/verified-constraints.txt . \
    && mkdir -p /app/data \
    && chown -R rtrs:rtrs /app

USER rtrs
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3).read()" || exit 1

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]

