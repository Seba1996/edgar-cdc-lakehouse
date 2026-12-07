FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /usr/local/bin/uv

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY volume_batcher ./volume_batcher

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"

# `--http h11` avoids Uvicorn's httptools bug that drops POST bodies when Java's
# HttpClient (Debezium HTTP sink) sends cleartext `Upgrade: h2c` headers.
CMD ["uv", "run", "--no-dev", "--frozen", "uvicorn", "volume_batcher.app:get_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--http", "h11"]
