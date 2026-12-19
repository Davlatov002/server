"""Gunicorn sozlamalari (production).

Ishga tushirish:  gunicorn -c gunicorn.conf.py flowlink_server.wsgi
"""
import logging
import os

# Standart: faqat lokal interfeys. Docker'da GUNICORN_BIND=0.0.0.0:8000 —
# port hostga chiqarilmaydi, faqat ichki tarmoqdagi nginx ulanadi.
bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")

# Docker'da worker heartbeat fayllari /dev/shm da bo'lishi tavsiya etiladi.
worker_tmp_dir = os.environ.get("GUNICORN_WORKER_TMP_DIR") or None

# SQLite bilan 2-3 worker yetarli (yozuvlar ketma-ket bajariladi).
workers = int(os.environ.get("GUNICORN_WORKERS", "3"))

# GSM orqali sekin keladigan katta arxivlarni nginx buferlaydi,
# shuning uchun gunicorn'ga to'liq tana keladi. 120 s — zaxira bilan.
timeout = 120
graceful_timeout = 30
keepalive = 5

# Qurilma "_" li sarlavha (masalan Device_Id) yuborsa, gunicorn 22+ uni
# standartda JIM tashlab yuboradi. Protokolni ochish uchun hamma sarlavha
# kerak — saqlaymiz (Django'da "Device-Id" ko'rinishida). Ishonchli
# sarlavhalarning "_" li soxta nusxalarini nginx olib tashlaydi.
header_map = "dangerous"

# Xotira oqishi bo'lsa ham worker'lar vaqti-vaqti bilan yangilanadi.
max_requests = 2000
max_requests_jitter = 200

# Loglar stdout/stderr ga — Docker ushlaydi (./flowlink.sh logs).
accesslog = "-"
errorlog = "-"
loglevel = "info"


class _SkipHealthChecks(logging.Filter):
    """Har 10 soniyadagi /__health__/ so'rovlari access logni to'ldirmasin."""

    def filter(self, record):
        return "/__health__/" not in record.getMessage()


def on_starting(server):
    # Worker'lar fork qilinishidan oldin qo'shiladi — hammasiga meros bo'ladi.
    server.log.access_log.addFilter(_SkipHealthChecks())
