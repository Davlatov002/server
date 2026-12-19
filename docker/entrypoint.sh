#!/bin/sh
# Konteyner ishga tushganda: baza migratsiyasi, keyin asosiy buyruq (gunicorn).
set -e

if [ ! -w "${FLOWLINK_DATA_DIR:-/data}" ]; then
    echo "XATO: ${FLOWLINK_DATA_DIR:-/data} ga yozib bo'lmaydi (volume egasi UID 10001 bo'lishi kerak)." >&2
    exit 1
fi

python manage.py migrate --noinput
exec "$@"
