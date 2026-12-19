"""
FlowLink RTU capture server — Django sozlamalari.

Bu server FLOWLINK ONLINE (RTU-GSM900) qurilmasidan kelgan HAR QANDAY
HTTP so'rovni to'liq qabul qiladi, saqlaydi va 200 javob qaytaradi.
Maqsad: qurilma aynan nima yuborishini ko'rish va protokolni ochish.

Barcha muhim sozlamalar muhit o'zgaruvchilaridan (environment) yoki
loyiha ildizidagi `.env` faylidan o'qiladi. Namuna: `.env.example`.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------
# .env faylini o'qish (qo'shimcha kutubxonasiz).
# Muhitda allaqachon bor o'zgaruvchilar ustun turadi.
# --------------------------------------------------------------------------
def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


_load_env_file(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def env_list(name: str, default: str = "") -> list:
    value = os.environ.get(name, "").strip() or default
    return [item.strip() for item in value.split(",") if item.strip()]


# --------------------------------------------------------------------------
# Asosiy
# --------------------------------------------------------------------------
# Productionда DEBUG o'chiq bo'lishi SHART. Lokal sinovda .env ga
# DJANGO_DEBUG=1 yozing.
DEBUG = env_bool("DJANGO_DEBUG", default=False)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-flowlink-capture-key-change-me"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY o'rnatilmagan. .env fayliga yozing "
            "(namuna: .env.example) yoki DJANGO_DEBUG=1 bilan ishga tushiring."
        )

# Qurilma serverga IP yoki domen orqali keladi va Host sarlavhasi oldindan
# noma'lum. Cheklansa, Django noma'lum Host bilan kelgan qurilma so'rovini
# 400 bilan rad etadi va u saqlanmaydi. Shuning uchun standart qiymat "*".
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", default="*")
if "*" not in ALLOWED_HOSTS:
    # Konteyner ichidagi health check (127.0.0.1) doim o'tishi uchun.
    ALLOWED_HOSTS += ["127.0.0.1", "localhost"]

# Admin'ga HTTPS domen orqali kirilsa: https://flowlink.example.uz
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# Domen (bash flowlink.sh domain uni .env ga yozadi): https://DOMEN dan admin'ga
# kirish proxy'ning "https" sarlavhasi biror sababdan yo'qolsa ham ishlashi uchun.
FLOWLINK_DOMAIN = os.environ.get("FLOWLINK_DOMAIN", "").strip().lower()
if FLOWLINK_DOMAIN:
    if "*" not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(FLOWLINK_DOMAIN)
    if f"https://{FLOWLINK_DOMAIN}" not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(f"https://{FLOWLINK_DOMAIN}")

# Server nginx ortida turibdimi (X-Real-IP va X-Forwarded-Proto ga ishonish).
BEHIND_PROXY = env_bool("DJANGO_BEHIND_PROXY", default=False)
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Dashboard/admin HTTPS orqali ochilsa — cookie'larni faqat HTTPS da yuborish.
# DIQQAT: SECURE_SSL_REDIRECT ataylab YOQILMAYDI — qurilma oddiy HTTP da
# ishlaydi, uni HTTPS ga yo'naltirish ma'lumot yo'qolishiga olib keladi.
_HTTPS = env_bool("DJANGO_HTTPS", default=False)
SESSION_COOKIE_SECURE = _HTTPS
CSRF_COOKIE_SECURE = _HTTPS

# Brauzer cookie'larni PORT bo'yicha ajratmaydi: shu IP dagi boshqa Django
# loyihalar ham standart "csrftoken"/"sessionid" ishlatsa, ular bir-birini
# almashtirib yuboradi -> "403 CSRF verification failed" va kutilmagan logout.
# Shuning uchun FlowLink'ning o'z cookie nomlari (boshqa loyihalarga ham tegmaydi).
SESSION_COOKIE_NAME = "flowlink_sessionid"
CSRF_COOKIE_NAME = "flowlink_csrftoken"
# Admin xabarlari umumiy "messages" cookie'da emas, sessiyada saqlanadi.
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SILENCED_SYSTEM_CHECKS = [
    "security.W004",  # HSTS — qurilma HTTP ishlatadi, ataylab o'chiq
    "security.W008",  # SSL redirect — qurilma HTTP ishlatadi, ataylab o'chiq
]


# --------------------------------------------------------------------------
# Ilova
# --------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rtu",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    # CSRF yoqilgan, lekin qurilma so'rovlarini qabul qiluvchi rtu.views.capture
    # @csrf_exempt bilan belgilangan — qurilma CSRF token yubormaydi.
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "flowlink_server.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "flowlink_server.wsgi.application"


# --------------------------------------------------------------------------
# Ma'lumotlar: baza, xom fayllar, loglar
# --------------------------------------------------------------------------
# Barcha o'zgaruvchan ma'lumot shu papkada (standart: loyiha ildizi).
DATA_DIR = Path(os.environ.get("FLOWLINK_DATA_DIR", BASE_DIR)).resolve()

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
        "OPTIONS": {
            # Bir nechta gunicorn worker bir vaqtda yozganda
            # "database is locked" bo'lmasligi uchun.
            "timeout": 20,
            "transaction_mode": "IMMEDIATE",
            "init_command": (
                "PRAGMA journal_mode=WAL;"
                "PRAGMA synchronous=NORMAL;"
                "PRAGMA busy_timeout=20000;"
            ),
        },
    }
}

# Xom tanalarni diskka ham saqlaymiz (offline tahlil uchun).
CAPTURES_DIR = Path(os.environ.get("FLOWLINK_CAPTURES_DIR", DATA_DIR / "captures"))
CAPTURES_DIR.mkdir(parents=True, exist_ok=True)

LOG_DIR = Path(os.environ.get("FLOWLINK_LOG_DIR", DATA_DIR / "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------
# Til / vaqt
# --------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True


# --------------------------------------------------------------------------
# Statik fayllar (admin CSS/JS) — WhiteNoise orqali beriladi.
# Prefiks noyob: qurilma yo'llari (masalan /static/...) bilan to'qnashmasin.
# --------------------------------------------------------------------------
STATIC_URL = "__static__/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Dashboard login talab qiladi — admin login sahifasi ishlatiladi.
LOGIN_URL = "admin:login"

# Katta ikkilik tanalarni (arxivlar) xotirada qabul qilishga ruxsat (50 MB).
# nginx dagi client_max_body_size ham shunga mos bo'lishi kerak.
DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024
# Ko'p maydonli emas, xom tana — maydon soni cheklovini o'chiramiz.
DATA_UPLOAD_MAX_NUMBER_FIELDS = None


# --------------------------------------------------------------------------
# Loglar: konsol (systemd journal) + aylanma fayl
# --------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "%(asctime)s  %(levelname)s  %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(LOG_DIR / "flowlink_capture.log"),
            "maxBytes": 10 * 1024 * 1024,
            "backupCount": 5,
            "formatter": "simple",
            "encoding": "utf-8",
        },
    },
    "loggers": {
        "flowlink": {
            "handlers": ["console", "file"],
            "level": os.environ.get("FLOWLINK_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        "django": {
            "handlers": ["console", "file"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}
