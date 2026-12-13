FROM python:3.13-alpine

# OS packages: ffmpeg gives yt-dlp real audio extraction/transcoding.
RUN echo "os-refresh 2026-12-13" && apk upgrade --no-cache \
    && apk add --no-cache ffmpeg

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=3000

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run unprivileged; the SQLite database and downloads live under /app/data.
RUN adduser -D -H -u 10001 appuser \
    && mkdir -p /app/data/downloads \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 3000

CMD ["python", "main.py"]
