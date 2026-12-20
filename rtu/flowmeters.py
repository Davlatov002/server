"""
Sarfo'lchagichlar (AutoPilot Pro) — 2082-port. Firmware JP2.22.6.26 IL kodidan:

  URL: http://HOST:2082/{bo'lim}/{yo'l}/{ID}, ID = qurilmaning "server ID"si (Device.Id ==
  Device.legacy_id), kontroller manzili EMAS. Tana — MxSerializer: maydonlar e'lon qilingan
  tartibda, nomi "_" bilan boshlanganlari (_deviceId, _timestampSrv) yozilmaydi;
  DateTime 7 bayt, float 4, byte 1, ushort 2, string = int32 uzunlik + UTF-16LE (null -> "").

  AutoPilotProDriver (RTU.Controller.Drivers):
    POST fm/instant   Instant              har 5 daqiqada
    GET  fm/cfg       ConfigurationBase    ishga tushgach bir marta: 200 -> o'zidagi bilan
    POST fm/cfg                            solishtiradi, 404 (yoki ochilmasa) -> bo'sh deb oladi;
    GET/POST fm/gc    GasComposition       keyin har 2 daqiqada o'qiydi, O'ZGARSA POST qiladi.
    GET/POST pro/cfg  ProConfiguration     (server javobi qurilmaga YOZILMAYDI — faqat solishtirish)
    GET/POST pro/eu   ProEngUnits
    GET  archive/hap  -> OXIRGI qabul qilingan soatlik yozuvning xom baytlari (Archive.Pointer hex).
                         Kontroller yozuvlarni yangidan eskiga o'qiydi, shu baytlarga teng yozuvgacha
                         (ko'pi bilan 48 ta), keyin eskisidan boshlab POST archive/ha qiladi.
                         404 -> POST archive/hap (int 0) yuboradi va keyingi siklni kutadi.
    POST archive/ha   Archive              200 bo'lmasa qolganini keyingi siklga qoldiradi
    archive/dap, da   xuddi shunday, kunlik (har soatda)
    POST alarm        Alarm                1 = qurilma bilan aloqa uzildi, 2 = tiklandi
  pro/cal/dp bu firmware'da serverga yuborilmaydi.
"""
import logging
import math
import struct

log = logging.getLogger("flowlink")

FM_PORT_SECTIONS = ("fm", "archive", "alarm", "pro", "ap", "fb")

_FLOAT = "f"
_DT = "dt"
_U8 = "u8"
_U16 = "u16"
_I32 = "i32"
_STR = "str"

SCHEMAS = {
    # Rtu.Models.Flowmeters.Instant
    "fm/instant": [("timestamp_rtc", _DT), ("timestamp", _DT), ("pressure", _FLOAT),
                   ("differential_pressure", _FLOAT), ("temperature", _FLOAT),
                   ("current_flow", _FLOAT), ("today_flow", _FLOAT),
                   ("yesterday_flow", _FLOAT), ("voltage", _FLOAT)],
    # Rtu.Models.Flowmeters.ConfigurationBase
    "fm/cfg": [("timestamp_rtc", _DT), ("timestamp", _DT), ("pipe_diameter", _FLOAT),
               ("orifice_diameter", _FLOAT), ("base_pressure", _FLOAT),
               ("base_temperature", _FLOAT), ("low_dp_cutoff", _FLOAT)],
    # Rtu.Models.Flowmeters.GasComposition
    "fm/gc": [("timestamp", _DT), ("timestamp_rtc", _DT)] + [(n, _FLOAT) for n in (
        "density", "methane", "ethane", "propane", "i_butane", "n_butane", "i_pentane",
        "n_pentane", "n_hexane", "n_heptane", "n_octane", "n_nonane", "n_decane", "helium",
        "argon", "air", "water", "h2s", "co2", "co", "h2", "o2", "n2", "c6")],
    # Rtu.Models.Flowmeters.Archive (archive/ha va archive/da)
    "archive": [("timestamp", _DT), ("volume", _FLOAT), ("pressure", _FLOAT),
                ("differential_pressure", _FLOAT), ("temperature", _FLOAT),
                ("flow_time", _FLOAT), ("pointer", _STR)],
    # Rtu.Alarms.Alarm
    "alarm": [("timestamp", _DT), ("alarm_type", _U8)],
    # Rtu.Models.AutoPilotPro.ProConfiguration
    "pro/cfg": [("timestamp", _DT), ("timestamp_rtc", _DT), ("meter_name", _STR),
                ("meter_number", _STR), ("id", _FLOAT), ("contract_hour", _U8),
                ("pipe_diameter", _FLOAT), ("orifice_diameter", _FLOAT),
                ("base_pressure", _FLOAT), ("base_temperature", _FLOAT),
                ("low_dp_cutoff", _FLOAT), ("atmospheric_pressure", _FLOAT),
                ("gost_orifice_radius", _FLOAT), ("gost_orifice_interval", _FLOAT),
                ("pipe_roughness", _FLOAT), ("calculation", _U8), ("manual_flow_cutoff", _U8),
                ("static_pressure_type", _U8), ("calculation_method", _U8),
                ("fpv_calculation_method", _U8), ("pipe_material", _U8),
                ("orifice_material", _U8), ("gost_tap_type", _U8),
                ("software_version_raw", _FLOAT)],
    # Rtu.Models.AutoPilotPro.ProEngUnits
    "pro/eu": [("timestamp", _DT), ("timestamp_rtc", _DT), ("pipe_orifice_eng_unit", _U8),
               ("atmospheric_pressure_eng_unit", _U8), ("differential_pressure_eng_unit", _U8),
               ("static_pressure_eng_unit", _U8), ("temperature_eng_unit", _U8),
               ("volume_eng_unit", _U8), ("flow_rate_eng_unit", _U8)],
    # Rtu.Models.AutoPilotPro.ProSensorCalibration (bu firmware yubormaydi, lekin ochiladi)
    "pro/cal/dp": [("timestamp", _DT), ("timestamp_rtc", _DT), ("status", _U8),
                   ("counter", _U16)] + [(n, _FLOAT) for n in (
                       "eu_zero", "raw_zero", "eu_mid", "raw_mid", "eu_span", "raw_span",
                       "prev_eu_zero", "prev_raw_zero", "prev_eu_mid", "prev_raw_mid",
                       "prev_eu_span", "prev_raw_span")],
}
# Kontroller ishga tushgach GET qiladigan va keyin o'zgarganda POST qiladigan turlar:
# GET javobi = shu turning oxirgi tanasi (yo'q bo'lsa 404).
CACHED_KINDS = ("fm/cfg", "fm/gc", "pro/cfg", "pro/eu")
ALARM_NAMES = {1: "qurilma bilan aloqa uzildi", 2: "qurilma bilan aloqa tiklandi"}


def _f32(v: float):
    """float32 ni toza ko'rinishga keltiradi (62.65 -> 62.65, 62.650001525... emas)."""
    if math.isnan(v) or math.isinf(v):
        return None
    return float(f"{v:.7g}")


def mx_decode(schema, body: bytes) -> dict:
    """MxSerializer tanasini sxema bo'yicha ochadi. Tana qisqa bo'lsa ValueError."""
    out, off = {}, 0
    try:
        for name, kind in schema:
            if kind == _DT:
                y, mo, d, h, mi, s = struct.unpack_from("<HBBBBB", body, off)
                out[name] = f"{y:04d}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}:{s:02d}"
                off += 7
            elif kind == _FLOAT:
                out[name] = _f32(struct.unpack_from("<f", body, off)[0])
                off += 4
            elif kind == _U8:
                out[name] = body[off]
                off += 1
            elif kind == _U16:
                out[name] = struct.unpack_from("<H", body, off)[0]
                off += 2
            elif kind == _I32:
                out[name] = struct.unpack_from("<i", body, off)[0]
                off += 4
            elif kind == _STR:
                (n,) = struct.unpack_from("<i", body, off)
                off += 4
                if n < 0 or off + 2 * n > len(body):
                    raise ValueError(f"{name}: satr uzunligi {n} noto'g'ri")
                out[name] = body[off:off + 2 * n].decode("utf-16-le", "replace")
                off += 2 * n
    except (struct.error, IndexError) as exc:
        raise ValueError(f"tana qisqa ({len(body)} bayt): {exc}") from None
    return out


def parse_path(path: str):
    """'/pro/cal/dp/5' -> ('pro', 'cal/dp', 5); '/alarm/5' -> ('alarm', '', 5); boshqasi -> None."""
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2 or parts[0] not in FM_PORT_SECTIONS or not parts[-1].isdigit():
        return None
    return parts[0], "/".join(parts[1:-1]), int(parts[-1])


def _device(legacy_id):
    from .models import Device
    return Device.objects.filter(legacy_id=legacy_id).first()


def _save_message(kind, legacy_id, body, data):
    from .models import FlowmeterMessage
    return FlowmeterMessage.objects.create(kind=kind, legacy_device_id=legacy_id,
                                           device=_device(legacy_id), body=body, data=data)


def _latest_body(kind, legacy_id):
    from .models import FlowmeterMessage
    msg = (FlowmeterMessage.objects.filter(kind=kind, legacy_device_id=legacy_id)
           .order_by("-received_at", "-id").only("body").first())
    return None if msg is None else bytes(msg.body)


def _archive_pointer(kind, legacy_id):
    """GET archive/hap|dap: oxirgi yozuvning xom baytlari yoki ro'yxatdan o'tish tanasi."""
    from .models import ArchiveRecord
    last = (ArchiveRecord.objects.filter(kind=kind, legacy_device_id=legacy_id)
            .order_by("-last_seen", "-id").only("pointer").first())
    if last is not None:
        try:
            return bytes.fromhex(last.pointer)
        except ValueError:
            return last.pointer.encode("ascii", "replace")
    # POST archive/hap (int 0) kelgan bo'lsa: 00 00 00 00 hech qaysi yozuvga teng emas ->
    # kontroller oxirgi 48 ta yozuvni yuboradi (birinchi ulanish).
    return _latest_body("archive/" + ("hap" if kind == "H" else "dap"), legacy_id)


def _save_archive(kind, legacy_id, body):
    from django.db import IntegrityError, transaction
    from django.utils import timezone
    from .models import ArchiveRecord

    rec = mx_decode(SCHEMAS["archive"], body)
    pointer = (rec.get("pointer") or "").strip()
    if not pointer:
        raise ValueError("arxiv yozuvida Pointer bo'sh")
    now = timezone.now()
    fields = {k: rec[k] for k in ("timestamp", "volume", "pressure", "differential_pressure",
                                  "temperature", "flow_time")}
    try:
        with transaction.atomic():
            ArchiveRecord.objects.create(kind=kind, legacy_device_id=legacy_id, pointer=pointer,
                                         device=_device(legacy_id), last_seen=now,
                                         raw_hex=body.hex(), **fields)
        new = True
    except IntegrityError:   # shu yozuv avval kelgan (kontroller qayta yubordi)
        ArchiveRecord.objects.filter(kind=kind, legacy_device_id=legacy_id,
                                     pointer=pointer).update(last_seen=now)
        new = False
    log.info("ARCHIVE %s ID=%s %s V=%s P=%s DP=%s T=%s%s", "HA" if kind == "H" else "DA",
             legacy_id, rec["timestamp"], rec["volume"], rec["pressure"],
             rec["differential_pressure"], rec["temperature"], "" if new else " (takror)")


def _save_instant(legacy_id, body):
    from .models import FlowmeterInstant
    rec = mx_decode(SCHEMAS["fm/instant"], body)
    FlowmeterInstant.objects.create(legacy_device_id=legacy_id, device=_device(legacy_id),
                                    raw_hex=body.hex(), **rec)
    log.info("FM INSTANT ID=%s %s P=%s DP=%s T=%s Q=%s bugun=%s kecha=%s U=%s", legacy_id,
             rec["timestamp"], rec["pressure"], rec["differential_pressure"],
             rec["temperature"], rec["current_flow"], rec["today_flow"],
             rec["yesterday_flow"], rec["voltage"])


def handle(method: str, path: str, body: bytes):
    """2082-port so'rovi: (status, javob_tanasi) yoki None (bu bo'limga tegishli emas)."""
    parsed = parse_path(path)
    if parsed is None:
        return None
    section, sub, legacy_id = parsed
    kind = f"{section}/{sub}" if sub else section

    if method == "GET":
        if kind in CACHED_KINDS:
            data = _latest_body(kind, legacy_id)
        elif kind in ("archive/hap", "archive/dap"):
            data = _archive_pointer("H" if kind == "archive/hap" else "D", legacy_id)
        else:
            data = None           # noma'lum GET: 404 = "ma'lumot yo'q" (xato emas)
        return (404, b"") if data is None else (200, data)

    if method != "POST":
        return 404, b""
    # POST: xom tana RawRequest'da baribir saqlanadi. Ochib bo'lmasa ham 200 qaytaramiz —
    # aks holda kontroller shu tanani cheksiz qayta yuboradi.
    try:
        if kind == "fm/instant":
            _save_instant(legacy_id, body)
        elif kind in ("archive/ha", "archive/da"):
            _save_archive("H" if kind == "archive/ha" else "D", legacy_id, body)
        elif kind == "alarm":
            data = mx_decode(SCHEMAS["alarm"], body)
            data["name"] = ALARM_NAMES.get(data["alarm_type"], "noma'lum")
            _save_message(kind, legacy_id, body, data)
            log.warning("ALARM ID=%s %s: %s (tur %s)", legacy_id, data["timestamp"],
                        data["name"], data["alarm_type"])
        elif kind in SCHEMAS:
            data = mx_decode(SCHEMAS[kind], body)
            _save_message(kind, legacy_id, body, data)
            log.info("FM %s ID=%s %s", kind, legacy_id, data)
        else:
            # archive/hap|dap (int 0), ap/*, fb/* va boshqalar: xom holda saqlanadi.
            _save_message(kind, legacy_id, body, {"size": len(body)})
            log.info("FM %s ID=%s %s bayt (ochilmadi)", kind, legacy_id, len(body))
    except Exception:  # noqa: BLE001
        log.exception("FM %s ID=%s: tanani ochib/saqlab bo'lmadi (%s bayt)", kind, legacy_id,
                      len(body))
    return 200, b""
