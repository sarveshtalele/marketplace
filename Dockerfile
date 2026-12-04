FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml README.md ./
COPY src ./src
COPY catalog ./catalog
COPY schemas ./schemas
COPY migrations ./migrations
COPY alembic.ini ./

RUN pip install --no-cache-dir ".[postgres]"

EXPOSE 8765 8766
CMD ["python", "-m", "uvicorn", "marketplace.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8765"]
