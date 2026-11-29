FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    DAGSTER_HOME=/var/dagster \
    PYTHONPATH=/app/src \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.13.10 \
    && mkdir -p /var/dagster

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project --extra orchestration --extra extraction --extra graph --extra llm --group render \
    && playwright install --with-deps chromium

COPY src/ src/
COPY var/dagster/dagster.yaml /var/dagster/dagster.yaml
COPY docker/dagster_entrypoint.py /usr/local/bin/dagster_entrypoint.py
RUN uv sync --frozen --no-dev --extra orchestration --extra extraction --extra graph --extra llm --group render

# var/output and var/dagster are bind-mounted; root avoids host-owned write failures.
ENTRYPOINT ["python", "/usr/local/bin/dagster_entrypoint.py"]
CMD ["dagster-daemon", "run", "-m", "media_quotes.orchestration"]
