# FlowLink RTU capture server — Django + gunicorn image.
# To'g'ridan-to'g'ri emas, docker-compose.yml orqali ishlatiladi:  ./flowlink.sh up
FROM python:3.12-slim

LABEL uz.flowlink.project="flowlink"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Tashkent \
    FLOWLINK_DATA_DIR=/data \
    GUNICORN_BIND=0.0.0.0:8000 \
    GUNICORN_WORKER_TMP_DIR=/dev/shm

# tzdata: gunicorn loglari Toshkent vaqtida bo'lishi uchun.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/*

# Root bo'lmagan foydalanuvchi (UID 10001 — host foydalanuvchilari bilan to'qnashmaydi).
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app \
            --shell /usr/sbin/nologin app

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Statik fayllar build vaqtida yig'iladi (WhiteNoise beradi).
# /data — baza, captures, loglar uchun; Docker volume shu yerga ulanadi.
RUN sed -i 's/\r$//' docker/entrypoint.sh \
 && FLOWLINK_DATA_DIR=/tmp/build DJANGO_SECRET_KEY=build-only \
    python manage.py collectstatic --noinput -v 0 \
 && rm -rf /tmp/build \
 && mkdir -p /data/captures /data/logs \
 && chown -R app:app /data

USER app
EXPOSE 8000

ENTRYPOINT ["sh", "/app/docker/entrypoint.sh"]
CMD ["gunicorn", "-c", "gunicorn.conf.py", "flowlink_server.wsgi"]
