"""
FlowLink protokolini ochishga yordam beradigan vositalar.

Firmware (JP2.22.6.26, Rtu.Api) IL kodidan aniqlangan:
  - URL: "http://" + Host + ":" + PORT + "/" + controller + "/" + yo'l + "/" + ADDR
  - PORTLAR firmware ichida QATTIQ YOZILGAN (konfiguratordan o'zgarmaydi):
        2052 -> task (time, dev/count, dev/N, vazifalar), instant (reboot)
                GET /task/{addr}  -> 9 baytli vazifa (models.ControllerTask) yoki 404
                POST /task/{addr} -> kontroller vazifa holatini yuboradi (3/4/5)
        2082 -> fm, ap, archive, alarm, fb, pro (sarfo'lchagich ma'lumotlari, AutoPilot Pro):
                /{bo'lim}/{yo'l}/{ID}, ID = qurilmaning server ID'si — rtu/flowmeters.py
        8880 -> update (dasturiy yangilanish)
  - GET  /task/time/{addr}       -> 7 bayt MxSerializer DateTime
  - GET  /task/dev/count/{addr}  -> 1 bayt: sarfo'lchagichlar soni
  - GET  /task/dev/{addr}/{n}    -> n-qurilma tavsifi (26 bayt + login/parol, bo'sh emas). DIQQAT: bu yerda
    ADDR OLDIN, tartib raqami keyin (haqiqiy qurilma: ADDR=2 -> /task/dev/2/0, /task/dev/2/1 ...)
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

from . import flowmeters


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
# --------------------------------------------------------------------------
# RS-485 dagi qurilmalar ro'yxati (RTU uni GET /task/dev/... orqali oladi).
#
# Ro'yxat BAZADA: admin panel -> "RS-485 qurilmalar" (/admin/rtu/device/).
# Bu yerda qattiq yozilmaydi. Yoqilgan qurilmalar "tartib" bo'yicha beriladi.
#
# Firmware'dagi turlar: 1=AutoPilot Pro, 2=AutoPilot, 4/5/6=FloBoss 103/107/407,
# 255=PS, 1000=soxta (test). OWEN uchun drayver yo'q, lekin 255 (PS) turi
# oddiy Modbus RTU o'qiydi:
#   so'rov: [address, 0x03, 0x00,0x00, 0x00,0x06, CRC]  (holding 0..5)
#   reg 2-3 -> 32 bit "Voltage" sifatida serverga O'ZGARISHSIZ keladi
#   reg 4-5 -> faqat ikki bool (AC = qiymat>=1.0, Fault)
#   reg 0-1 -> ishlatilmaydi
#   har 10 daqiqada so'raladi, natija POST :2052/instant/{ADDR} ga keladi.
# MUHIM: address_ex 33 BO'LMASIN (33 = plataning o'z kuchlanishi).
#
# Ro'yxat o'zgarsa, RTU'ni o'chirib-yoqing: u ro'yxatni faqat ishga tushganda oladi.
# --------------------------------------------------------------------------
MAX_DEVICES = 255   # soni 1 baytda yuboriladi


def active_devices() -> list:
    """Kontrollerga beriladigan ro'yxat: bazadagi yoqilgan qurilmalar, tartib bo'yicha."""
    from .models import Device
    return [d.as_protocol_dict() for d in Device.objects.filter(enabled=True)[:MAX_DEVICES]]


_RE_TIME = re.compile(r"^/task/time/(\d+)/?$")
_RE_DEV_COUNT = re.compile(r"^/task/dev/count/(\d+)/?$")
_RE_DEV = re.compile(r"^/task/dev/(\d+)/(\d+)/?$")   # /task/dev/{ADDR}/{n}
_RE_TASK = re.compile(r"^/task/(\d+)/?$")
_RE_UPDATE = re.compile(r"^/update/")
_RE_INSTANT = re.compile(r"^/instant/(\d+)/?$")


def device_descriptor(d: dict) -> bytes:
    """
    RTU.Controller.Core.Device.FromBytes(buf, off) — firmware IL kodidan (JP2.22.6.26):
      0  Id        int32      4  Type      uint16    6  Address   uint16
      8  AddressEx uint16    10  Group     uint16   12  GroupEx   uint16
     14  Baudrate  int32     18  DataBits  u8       19  StopBits  u8
     20  Parity    u8        21  Handshake u8       22  ReadTimeout int32 (ms)
     26  Username uzunligi L (bayt)   27.. Username (Encoding.UTF8.GetChars -> new string)
     26 + 2*len(Username)  Password uzunligi   27 + 2*len(Username).. Password

    MUHIM:
      - Username va Password BO'SH BO'LMASIN: uzunlik 0 bo'lsa NETMF'da satr null bo'ladi
        va FromBytes "Username.Length" da NullReferenceException beradi (IL 0x00b5).
      - Password joyi firmware'da 2*len(Username) bilan hisoblanadi (UTF-8 da ASCII belgi
        1 bayt bo'lsa ham) — shuning uchun Username dan keyin bo'sh joy to'ldiriladi.
    """
    username = d.get("username") or "-"
    password = d.get("password") or "-"
    u = username.encode("ascii")
    pw = password.encode("ascii")
    if not (0 < len(u) <= 100 and 0 < len(pw) <= 255):
        raise ValueError("username/password: 1..100 / 1..255 ASCII belgi")
    head = struct.pack(
        "<iHHHHHiBBBBi",
        d["id"], d["type"], d["address"], d["address_ex"], d["group"],
        d["group_ex"], d["baud"], d["databits"], d["stopbits"], d["parity"],
        d["handshake"], d["timeout_ms"],
    )
    out = bytearray(head + bytes([len(u)]) + u)
    out += b"\0" * (26 + 2 * len(u) - len(out))   # Password uzunligi 26 + 2*len(Username) da
    out += bytes([len(pw)]) + pw
    return bytes(out)


NO_RESPONSE = struct.pack("<f", -1.0)   # RTU qurilmadan javob ololmadi


def decode_instant(body: bytes, divisor: int = 100) -> dict:
    """
    Rtu.Models.Controllers.Instant (MxSerializer):
      TimestampRtc 7 bayt | Voltage 4 bayt | AC 1 | Fault 1 |
      FirmwareVersion (int32 uzunlik + UTF-16LE) | LegacyDeviceId int32
    Voltage ichida ПР200 ning 2- va 3-registrlari turadi:
      bayt[0..1] = reg2 (LE), bayt[2..3] = reg3 (LE).
    P1 = reg2 / divisor, P2 = reg3 / divisor (ПР200: 100).
    """
    y, mo, d, h, mi, s = struct.unpack_from("<HBBBBB", body, 0)
    raw = body[7:11]
    reg2, reg3 = struct.unpack("<HH", raw)
    (v_float,) = struct.unpack("<f", raw)
    # Agar ПР200 bitta float'ni teskari so'z tartibida yozsa:
    (v_float_swapped,) = struct.unpack("<f", raw[2:4] + raw[0:2])
    ac, fault = body[11], body[12]
    (n,) = struct.unpack_from("<i", body, 13)
    fw = body[17 : 17 + 2 * n].decode("utf-16-le", "replace")
    (dev_id,) = struct.unpack_from("<i", body, 17 + 2 * n)
    # PowerSupplyDriver: 5 urinishning hammasi muvaffaqiyatsiz -> Voltage=-1.0, AC=0, Fault=1.
    ok = not (raw == NO_RESPONSE and ac == 0 and fault == 1)
    return {
        "rtu_time": f"{y:04d}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}:{s:02d}",
        "device_id": dev_id,
        "reg2": reg2,
        "reg3": reg3,
        # RTU ПР200 dan Modbus javobini ololmasa, Voltage = -1.0 (00 00 80 bf), Fault = 1
        # bo'ladi — bu holda reg2/reg3 qiymat emas, P1/P2 bo'sh qoldiriladi.
        "ok": ok,
        "p1": reg2 / divisor if ok else None,   # ПР200: reg2 = P1 x 100
        "p2": reg3 / divisor if ok else None,   # ПР200: reg3 = P2 x 100
        "voltage_float": v_float,
        "voltage_float_swapped": v_float_swapped,
        "ac": ac,
        "fault": fault,
        "firmware": fw,
        "raw_hex": body.hex(),
    }


def _save_instant(body: bytes):
    """O'lchovni ochadi va saqlaydi: bazaga (Reading) va readings.csv ga."""
    import csv
    import logging
    from django.conf import settings
    from django.utils import timezone
    from .models import Device, Reading

    log = logging.getLogger("flowlink")
    rec = decode_instant(body)
    device = Device.objects.filter(legacy_id=rec["device_id"]).first()
    if device is not None and device.divisor != 100:
        rec = decode_instant(body, device.divisor)
    name = device.name if device is not None else "?"
    if rec["ok"]:
        log.info(
            "INSTANT dev=%s (%s) P1=%.2f P2=%.2f (reg2=%s reg3=%s float=%r swapped=%r) "
            "AC=%s Fault=%s rtu_time=%s",
            rec["device_id"], name, rec["p1"], rec["p2"], rec["reg2"], rec["reg3"],
            rec["voltage_float"], rec["voltage_float_swapped"], rec["ac"],
            rec["fault"], rec["rtu_time"],
        )
    else:
        log.warning(
            "INSTANT dev=%s (%s) JAVOB YO'Q: RTU qurilmadan Modbus javobini ololmadi "
            "(float=-1.0, Fault=%s) — manzil, tezlik, 8N1 va A/B simlarini tekshiring. "
            "rtu_time=%s",
            rec["device_id"], name, rec["fault"], rec["rtu_time"],
        )
    if device is None:
        log.warning("INSTANT: server ID %s ro'yxatda yo'q (admin -> RS-485 qurilmalar)",
                    rec["device_id"])

    # Saqlanadigan ma'lumotlar papkasi (Docker'da /data volume'i; kod papkasi emas).
    path = settings.DATA_DIR / "readings.csv"
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["server_time", "rtu_time", "device_id", "p1", "p2",
                        "reg2", "reg3", "voltage_float", "ac", "fault"])
        w.writerow([timezone.localtime().isoformat(timespec="seconds"),
                    rec["rtu_time"], rec["device_id"],
                    "" if rec["p1"] is None else rec["p1"], "" if rec["p2"] is None else rec["p2"],
                    rec["reg2"], rec["reg3"], rec["voltage_float"],
                    rec["ac"], rec["fault"]])

    Reading.objects.create(
        rtu_time=rec["rtu_time"][:19], device=device, legacy_device_id=rec["device_id"],
        ok=rec["ok"], p1=rec["p1"], p2=rec["p2"], reg2=rec["reg2"], reg3=rec["reg3"],
        ac=rec["ac"], fault=rec["fault"], firmware=rec["firmware"][:64],
        raw_hex=rec["raw_hex"],
    )


def mx_datetime(dt: _dt.datetime) -> bytes:
    """
    MxSerializer DateTime: 7 bayt.
    Yil = UInt16 little-endian, keyin oy, kun, soat, daqiqa, soniya (1 baytdan).
    """
    return struct.pack(
        "<HBBBBB", dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second
    )


def controller_task_bytes(task) -> bytes:
    """ControllerTask (MxSerializer, 9 bayt): Timestamp 7 | taskType u8 | status u8 (doim 1)."""
    from django.utils import timezone
    from .models import TASK_NEW
    return mx_datetime(timezone.localtime(task.created_at)) + bytes([task.task_type, TASK_NEW])


def decode_controller_task(body: bytes) -> dict:
    y, mo, d, h, mi, s = struct.unpack_from("<HBBBBB", body, 0)
    return {"timestamp": f"{y:04d}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}:{s:02d}",
            "task_type": body[7], "status": body[8]}


def next_task(addr: int):
    """GET /task/{ADDR}: eng eski bajarilmagan vazifa (berilganlar soni oshiriladi) yoki None."""
    import logging
    from django.db import transaction
    from django.utils import timezone
    from .models import TASK_MAX_DELIVERIES, TASK_NEW, ControllerTask

    with transaction.atomic():
        task = (ControllerTask.objects.select_for_update()
                .filter(controller=addr, status=TASK_NEW, deliveries__lt=TASK_MAX_DELIVERIES)
                .order_by("created_at", "id").first())
        if task is None:
            return None
        task.deliveries += 1
        task.delivered_at = timezone.now()
        task.save(update_fields=["deliveries", "delivered_at", "updated_at"])
    logging.getLogger("flowlink").info("TASK -> ADDR %s: #%s tur=%s (%s-marta)",
                                       addr, task.pk, task.task_type, task.deliveries)
    return task


def save_task_status(addr: int, body: bytes):
    """POST /task/{ADDR}: kontroller vazifa holatini yuboradi (3, 4 yoki 5)."""
    import logging
    from .models import TASK_ACCEPTED, TASK_NEW, ControllerTask

    log = logging.getLogger("flowlink")
    rec = decode_controller_task(body)
    task = (ControllerTask.objects
            .filter(controller=addr, task_type=rec["task_type"], deliveries__gt=0,
                    status__in=[TASK_NEW, TASK_ACCEPTED])
            .order_by("created_at", "id").first())
    if task is None:
        log.warning("TASK <- ADDR %s: tur=%s holat=%s — mos vazifa topilmadi",
                    addr, rec["task_type"], rec["status"])
        return None
    if rec["status"] > task.status:
        task.status = rec["status"]
        task.save(update_fields=["status", "updated_at"])
    log.info("TASK <- ADDR %s: #%s tur=%s holat=%s (%s)", addr, task.pk, task.task_type,
             rec["status"], task.state)
    return task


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
    elif method == "GET" and (_RE_DEV_COUNT.match(path) or _RE_DEV.match(path)):
        try:
            devices = active_devices()
            if _RE_DEV_COUNT.match(path):
                response_body = bytes([len(devices)])
            else:
                n = int(_RE_DEV.match(path).group(2))   # 1-son ADDR, 2-son tartib raqami
                if 0 <= n < len(devices):
                    response_body = device_descriptor(devices[n])
                else:
                    status = 404
        except Exception:  # noqa: BLE001 — baza ishlamasa RTU bir soniyadan keyin qayta so'raydi
            import logging
            logging.getLogger("flowlink").exception("qurilmalar ro'yxatini berib bo'lmadi")
            status, response_body = 503, b""
    elif method == "GET" and _RE_TASK.match(path):
        # Vazifa bo'lsa 9 bayt, bo'lmasa 404 (firmware: IsOk=False -> 60 s kutadi, xato emas).
        task = None
        try:
            task = next_task(int(_RE_TASK.match(path).group(1)))
        except Exception:  # noqa: BLE001 — baza ishlamasa "vazifa yo'q" deymiz
            import logging
            logging.getLogger("flowlink").exception("vazifani berib bo'lmadi")
        if task is None:
            status = 404
        else:
            response_body = controller_task_bytes(task)
    elif method == "POST" and _RE_TASK.match(path):
        if len(body) >= 9:
            try:
                save_task_status(int(_RE_TASK.match(path).group(1)), body)
            except Exception:  # noqa: BLE001 — xom tana baribir saqlanadi
                import logging
                logging.getLogger("flowlink").exception("vazifa holatini ochib bo'lmadi")
    elif _RE_UPDATE.match(path):
        # Yangilanish yo'q.
        status = 404
    elif (fm := flowmeters.handle(method, path, body)) is not None:
        # 2082-port: fm, archive, alarm, pro (AutoPilot Pro), ap, fb — rtu/flowmeters.py
        status, response_body = fm
    elif method == "POST" and _RE_INSTANT.match(path) and len(body) >= 21:
        try:
            _save_instant(body)
        except Exception:  # noqa: BLE001 — xom tana baribir saqlanadi
            import logging
            logging.getLogger("flowlink").exception("instant decode xatosi")
    # Qolgan hammasi (masalan, internet skanerlari): 200 + bo'sh tana.

    now = _dt.datetime.now(_dt.timezone.utc)
    extra_headers = {
        "Content-Length": str(len(response_body)),
        "X-Server-Time": str(int(now.timestamp())),
    }
    return status, content_type, response_body, extra_headers
