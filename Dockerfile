FROM python:3.11-slim

LABEL org.opencontainers.image.title="NAS 文件整理工具" \
      org.opencontainers.image.description="去编号前缀 / 重复文件清理 / 极音乐数据库同步" \
      org.opencontainers.image.version="1.0.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_ROOT=/data \
    MUSIC_ROOT=/data/music \
    DB_PATH=/db/zmusic.sqlite3 \
    DATA_DIR=/app/data \
    PORT=8000

WORKDIR /app
COPY app/ /app/

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/', timeout=3)" || exit 1

CMD ["python", "/app/main.py"]
