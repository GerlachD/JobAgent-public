FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY kariera ./kariera
COPY sber ./sber
COPY skillsety ./skillsety
RUN uv sync --locked --no-dev

ENV JOBAGENT_DATA=/data \
    JOBAGENT_HOST=0.0.0.0 \
    JOBAGENT_PORT=8814
VOLUME /data
EXPOSE 8814
CMD ["sh", "-c", "uv run --no-dev kariera init >/dev/null && exec uv run --no-dev kariera-web"]
