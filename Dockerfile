FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AAS_DATA_DIR=/data AAS_WEB_DIR=/srv/web AAS_FRESH_SETUP=1
WORKDIR /srv
COPY cloud/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cloud/aas ./aas
COPY cloud/scripts ./scripts
COPY app ./web
CMD ["sh", "-c", "uvicorn aas.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
