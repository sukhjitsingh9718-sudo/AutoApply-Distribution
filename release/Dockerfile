FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 AUTOAPPLY_DATA_DIR=/data AUTOAPPLY_PORT=5000 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir --upgrade --only-binary=:all: pip==26.3 \
    && pip install --no-cache-dir . \
    && python -m playwright install --with-deps chromium \
    && useradd --create-home --uid 10001 autoapply \
    && mkdir /data && chown autoapply:autoapply /data
USER autoapply
HEALTHCHECK --start-period=30s CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:5000/api/health', timeout=3).close()"]
CMD ["python", "run.py", "--no-browser"]
