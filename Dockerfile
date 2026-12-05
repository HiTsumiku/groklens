FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GROKLENS_DB_PATH=/app/data/groklens.db \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

COPY requirements.txt pyproject.toml README.md LICENSE ./
RUN pip install --no-cache-dir -r requirements.txt

COPY groklens ./groklens
RUN pip install --no-cache-dir --no-deps --no-build-isolation .

RUN useradd -m -u 10001 groklens && mkdir -p /app/data && chown -R groklens:groklens /app
USER groklens

VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"

CMD ["uvicorn", "groklens.web:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
