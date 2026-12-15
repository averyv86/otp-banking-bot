FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/otpbot.sqlite3

WORKDIR /app
COPY pyproject.toml setup.py README.md ./
COPY otpbot ./otpbot
RUN python -m pip install --no-cache-dir ".[pdf]"

RUN useradd --create-home --uid 10001 otp \
    && mkdir -p /data \
    && chown otp:otp /data
USER otp

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8080') + '/api/session', timeout=4)"

CMD ["otpbot", "--web"]
