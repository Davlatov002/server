"""
FlowLink protokolini ochishga yordam beradigan vositalar.

Firmware tahlilidan ma'lum:
  - Transport: HTTP yoki HTTPS, odatda POST.
  - Tana: "MxSerializer" maxsus IKKILIK format (JSON emas).
    Belgilar: DATATYPE_SERIALIZER_HEAD / STATE / DUPLICATE, BitPacked.
  - Oqim: Handshake -> Ping -> arxiv/hodisa/avariya yuklash,
    har biri vaqt belgisi (timestamp) bilan.

Bu modul kelgan xom baytni TAHLIL qiladi (hex, matn, ehtimoliy vaqt
belgilari) va qurilmaga qaytariladigan javobni quradi.
"""
from __future__ import annotations

import datetime as _dt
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
# DIQQAT — BU JOY ENG MUHIMI VA MOSLASH KERAK BO'LADI.
#
# Qurilma yuborgan ma'lumotni "muvaffaqiyatli" deb hisoblashi uchun
# server MA'LUM bir javob qaytarishi kerak. Bu javobning aniq ko'rinishi
# (status, sarlavhalar, tana) hozircha noma'lum — uni real trafikni
# ko'rgach aniqlaymiz.
#
# Boshlang'ich strategiya: har doim 200 OK qaytarish + standart "Date"
# sarlavhasi (qurilma vaqtni serverdan oladi — ToServerTimestamp).
# Real so'rovlarni ko'rgach, bu funksiyani moslang.
# --------------------------------------------------------------------------
def build_response(request, body: bytes):
    """
    (status_code, content_type, response_body: bytes, extra_headers: dict)
    qaytaradi. Hozircha oddiy 200 OK.
    """
    status = 200
    content_type = "application/octet-stream"
    response_body = b""  # bo'sh tana

    # Qurilma vaqtni olishi mumkin bo'lgan standart sarlavha.
    now = _dt.datetime.now(_dt.timezone.utc)
    extra_headers = {
        # Unix vaqt (ba'zi qurilmalar shuni kutadi — moslash mumkin).
        "X-Server-Time": str(int(now.timestamp())),
    }

    # --- MOSLASH UCHUN NAMUNALAR (real trafikdan keyin yoqing) ---
    #
    # 1) Agar handshake javobida token kutilsa:
    #     response_body = b"OK"
    #
    # 2) Agar JSON kutilsa:
    #     import json
    #     content_type = "application/json"
    #     response_body = json.dumps({"status": "ok",
    #                                 "time": int(now.timestamp())}).encode()
    #
    # 3) Agar yuklangan ma'lumot vaqt belgisini qaytarishni talab qilsa
    #    (HA/DA/MA arxivlari uchun), javobda shu timestamp'ni qaytaring.
    #
    return status, content_type, response_body, extra_headers
