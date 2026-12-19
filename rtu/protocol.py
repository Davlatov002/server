"""
FlowLink protokolini ochishga yordam beradigan vositalar.

Firmware (JP2.22.6.26, Rtu.Api) IL kodidan aniqlangan:
  - URL: "http://" + Host + ":" + PORT + "/" + controller + "/" + yo'l + "/" + ADDR
  - PORTLAR firmware ichida QATTIQ YOZILGAN (konfiguratordan o'zgarmaydi):
        2052 -> task (time, dev/count, dev/N, vazifalar), instant (reboot)
        2082 -> fm, ap, archive, alarm, fb, pro (sarfo'lchagich ma'lumotlari)
        8880 -> update (dasturiy yangilanish)
  - GET  /task/time/{addr}       -> 7 bayt MxSerializer DateTime
  - GET  /task/dev/count/{addr}  -> 1 bayt: sarfo'lchagichlar soni
  - GET  /task/dev/{n}/{addr}    -> n-sarfo'lchagich tavsifi (UniBinary)
  - GET  /task/{addr}            -> navbatdagi vazifa (yo'q bo'lsa 404)
  - ApiResponse.IsOk == (StatusCode == 200). 404 xato hisoblanmaydi,
    modemni qayta ishga tushirmaydi.
  - Javobda Content-Length SHART: qurilma bufer hajmini shundan oladi.
    Content-Length bo'lmasa (chunked) -> istisno -> 10 marta ketma-ket
    xatodan keyin firmware modemni qayta ishga tushiradi.
  - Auth: javobdagi "Set-Cookie: .AspNetCore.Auth=..." saqlanadi va
    keyingi so'rovlarda "Cookie" sifatida yuboriladi (majburiy emas).

Bu modul kelgan xom baytni TAHLIL qiladi (hex, matn, ehtimoliy vaqt
belgilari) va qurilmaga qaytariladigan javobni quradi.
"""
from __future__ import annotations

import datetime as _dt
import re
import struct
from dataclasses import dataclass, field


# --------------------------------------------------------------------------
# 1-qism: xom baytni tahlil qilish (protokolni ochish uchun)
# --------------------------------------------------------------------------
def hexdump(data: bytes, width: int = 16, limit: int = 4096) -> str:
    """Klassik hex + ASCII ustunli dump."""
    out = []
    shown = data[:limit]
    for off in range(0, len(shown), width):
        chunk = shown[off : off + width]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        hexs = f"{hexs:<{width * 3 - 1}}"
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        out.append(f"{off:08x}  {hexs}  |{text}|")
    if len(data) > limit:
        out.append(f"... (+{len(data) - limit} bayt ko'rsatilmadi)")
    return "\n".join(out)


def ascii_runs(data: bytes, min_len: int = 3):
    """Ichidagi o'qiladigan ASCII bo'laklarni topadi (manzil, login va h.k.)."""
    runs = []
    cur = bytearray()
    start = 0
    for i, b in enumerate(data):
        if 32 <= b < 127:
            if not cur:
                start = i
            cur.append(b)
        else:
            if len(cur) >= min_len:
                runs.append((start, cur.decode("ascii")))
            cur = bytearray()
    if len(cur) >= min_len:
        runs.append((start, cur.decode("ascii")))
    return runs


def guess_timestamps(data: bytes, scan_limit: int = 64 * 1024, max_found: int = 40):
    """
    Ehtimoliy Unix vaqt belgilarini qidiradi (2015..2035 oralig'i),
    4 va 8 baytli, ikkala endianlikda. Qurilma arxivlarni vaqt bilan
    yuborgani uchun bu maydonlarni topish protokolni ochishga yordam beradi.

    Katta tanalarda sahifa osilib qolmasligi uchun faqat ilk `scan_limit`
    bayt ko'riladi.
    """
    data = data[:scan_limit]
    lo = int(_dt.datetime(2015, 1, 1, tzinfo=_dt.timezone.utc).timestamp())
    hi = int(_dt.datetime(2035, 1, 1, tzinfo=_dt.timezone.utc).timestamp())
    found = []
    for i in range(0, len(data) - 3):
        for fmt, size in (("<I", 4), (">I", 4)):
            (val,) = struct.unpack_from(fmt, data, i)
            if lo <= val <= hi:
                ts = _dt.datetime.fromtimestamp(val, _dt.timezone.utc)
                found.append((i, size, fmt, val, ts.isoformat()))
                if len(found) >= max_found:
                    return found
    # ms (millisekund) bo'lishi ham mumkin — 8 baytli
    for i in range(0, len(data) - 7):
        for fmt in ("<Q", ">Q"):
            (val,) = struct.unpack_from(fmt, data, i)
            if lo * 1000 <= val <= hi * 1000:
                ts = _dt.datetime.fromtimestamp(val / 1000, _dt.timezone.utc)
                found.append((i, 8, fmt + " (ms)", val, ts.isoformat()))
                if len(found) >= max_found:
                    return found
    return found


@dataclass
class Analysis:
    size: int
    hexdump: str
    strings: list = field(default_factory=list)
    timestamps: list = field(default_factory=list)


# Matn qidirish uchun ko'riladigan maksimal hajm (katta arxivlarda sekinlashmaslik uchun).
STRINGS_SCAN_LIMIT = 256 * 1024


def analyze(data: bytes) -> Analysis:
    return Analysis(
        size=len(data),
        hexdump=hexdump(data),
        strings=ascii_runs(data[:STRINGS_SCAN_LIMIT]),
        timestamps=guess_timestamps(data),
    )


# --------------------------------------------------------------------------
# 2-qism: qurilmaga qaytariladigan javob
# --------------------------------------------------------------------------
#
# Firmware'dan ochilgan javoblar (yuqoridagi hujjatga qarang). Noma'lum yo'llarga
# 200 + bo'sh tana; yangi yo'l formati ochilsa, shu yerga qo'shing.
# Qurilmaga ulangan sarfo'lchagichlar soni. 0 = hali hech narsa so'ramaydi.
# Sarfo'lchagich tavsifi (GET /task/dev/{n}/{addr}) formati keyingi bosqichda
# ochiladi; shu vaqtgacha 0 qoldiring.
DEVICE_COUNT = 0

_RE_TIME = re.compile(r"^/task/time/(\d+)/?$")
_RE_DEV_COUNT = re.compile(r"^/task/dev/count/(\d+)/?$")
_RE_DEV = re.compile(r"^/task/dev/(\d+)/(\d+)/?$")
_RE_TASK = re.compile(r"^/task/(\d+)/?$")
_RE_UPDATE = re.compile(r"^/update/")


def mx_datetime(dt: _dt.datetime) -> bytes:
    """
    MxSerializer DateTime: 7 bayt.
    Yil = UInt16 little-endian, keyin oy, kun, soat, daqiqa, soniya (1 baytdan).
    """
    return struct.pack(
        "<HBBBBB", dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second
    )


def build_response(request, body: bytes):
    """
    (status_code, content_type, response_body: bytes, extra_headers: dict)
    qaytaradi. Content-Length doim qo'yiladi.
    """
    from django.utils import timezone

    path = request.path
    method = request.method
    status = 200
    content_type = "application/octet-stream"
    response_body = b""

    if method == "GET" and _RE_TIME.match(path):
        # Mahalliy vaqt (settings.TIME_ZONE, Asia/Tashkent).
        response_body = mx_datetime(timezone.localtime())
    elif method == "GET" and _RE_DEV_COUNT.match(path):
        response_body = bytes([DEVICE_COUNT])
    elif method == "GET" and (_RE_DEV.match(path) or _RE_TASK.match(path)):
        # Vazifa / tavsif yo'q. 404 xavfsiz: IsOk=False, modem restart bo'lmaydi.
        status = 404
    elif _RE_UPDATE.match(path):
        # Yangilanish yo'q.
        status = 404
    # Qolgan hammasi (POST instant, fm, archive, alarm ...): 200 + bo'sh tana.

    now = _dt.datetime.now(_dt.timezone.utc)
    extra_headers = {
        "Content-Length": str(len(response_body)),
        "X-Server-Time": str(int(now.timestamp())),
    }
    return status, content_type, response_body, extra_headers
