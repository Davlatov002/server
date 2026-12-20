from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class RawRequest(models.Model):
    """Qurilmadan kelgan bitta xom HTTP so'rov — hamma bayt bilan."""

    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    remote_addr = models.GenericIPAddressField(null=True, blank=True)

    method = models.CharField(max_length=10)
    path = models.CharField(max_length=2048)
    query_string = models.TextField(blank=True)

    # Muhim sarlavhalar alohida — tez qidirish uchun.
    content_type = models.CharField(max_length=255, blank=True)
    content_length = models.IntegerField(default=0)
    authorization = models.CharField(max_length=512, blank=True)
    user_agent = models.CharField(max_length=512, blank=True)
    host_header = models.CharField(max_length=255, blank=True)

    # Barcha sarlavhalar JSON ko'rinishida.
    headers = models.JSONField(default=dict)

    # Xom tana — har bir bayt saqlanadi.
    body = models.BinaryField(blank=True)
    body_size = models.IntegerField(default=0)

    # Diskka saqlangan nusxa yo'li (offline tahlil uchun).
    capture_file = models.CharField(max_length=512, blank=True)

    # Biz qaytargan javob.
    response_status = models.IntegerField(default=200)
    response_body = models.BinaryField(blank=True)

    # Protokolni ochish uchun qo'lda izoh.
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return f"#{self.pk} {self.method} {self.path} ({self.body_size} B)"

    @property
    def body_bytes(self) -> bytes:
        if self.body is None:
            return b""
        # Django BinaryField ba'zan memoryview qaytaradi.
        return bytes(self.body)


# --------------------------------------------------------------------------
# RS-485 qurilmalari: server kontrollerga GET /task/dev/... orqali beradigan ro'yxat.
# Admin panelda tahrirlanadi (/admin/rtu/device/). Kontroller ro'yxatni faqat
# yoqilganda oladi: o'zgarishdan keyin uni o'chirib-yoqing.
# --------------------------------------------------------------------------
TYPE_PS = 255
DEVICE_TYPES = [
    (TYPE_PS, "255 — PS (Modbus RTU, func 03, reg 0..5) — ПР200 uchun"),
    (1, "1 — AutoPilot Pro"),
    (2, "2 — AutoPilot"),
    (4, "4 — FloBoss 103"),
    (5, "5 — FloBoss 107"),
    (6, "6 — FloBoss 407"),
    (1000, "1000 — soxta (test)"),
]
BAUD_RATES = [(b, str(b)) for b in (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)]
DATA_BITS = [(8, "8"), (7, "7")]
PARITIES = [(0, "yo'q (None)"), (1, "toq (Odd)"), (2, "juft (Even)")]
STOP_BITS = [(1, "1"), (2, "2")]
HANDSHAKES = [(0, "yo'q (None)"), (1, "XOn/XOff"), (2, "RTS"), (3, "RTS + XOn/XOff")]
# Kontroller platasi o'z kuchlanishini shu AddressEx bilan o'qiydi.
RESERVED_ADDRESS_EX = 33

_UINT16 = [MinValueValidator(0), MaxValueValidator(65535)]


def _ascii(value):
    if not value.isascii():
        raise ValidationError("Faqat lotin harflari, raqam va belgilar (ASCII).")


def next_legacy_id():
    top = Device.objects.aggregate(m=models.Max("legacy_id"))["m"]
    return (top or 0) + 1


class Device(models.Model):
    """RS-485 liniyasidagi bitta qurilma (masalan, OWEN ПР200)."""

    name = models.CharField("nomi", max_length=100, default="ПР200",
                            help_text="O'zingiz uchun izoh, kontrollerga yuborilmaydi.")
    enabled = models.BooleanField("yoqilgan", default=True,
                                  help_text="O'chirilsa, ro'yxatga kirmaydi.")
    position = models.PositiveSmallIntegerField(
        "tartib", default=0, help_text="Ro'yxatdagi o'rni (kichigi oldin).")
    legacy_id = models.PositiveIntegerField(
        "server ID", unique=True, default=next_legacy_id,
        validators=[MinValueValidator(1), MaxValueValidator(2**31 - 1)],
        help_text="Kontroller o'lchovlarni shu ID bilan qaytaradi (POST /instant).")

    type = models.PositiveIntegerField("turi", choices=DEVICE_TYPES, default=TYPE_PS)
    address = models.PositiveIntegerField(
        "Modbus manzili", default=1, validators=_UINT16,
        help_text="ПР200 dagi slave manzil bilan bir xil bo'lsin (1..247).")
    baud = models.PositiveIntegerField("tezlik", choices=BAUD_RATES, default=9600)
    databits = models.PositiveSmallIntegerField("ma'lumot bitlari", choices=DATA_BITS, default=8)
    parity = models.PositiveSmallIntegerField("juftlik", choices=PARITIES, default=0)
    stopbits = models.PositiveSmallIntegerField("stop bit", choices=STOP_BITS, default=1)
    timeout_ms = models.PositiveIntegerField(
        "javob kutish, ms", default=1000,
        validators=[MinValueValidator(50), MaxValueValidator(60000)])
    divisor = models.PositiveIntegerField(
        "bo'luvchi", default=100, validators=[MinValueValidator(1)],
        help_text="P1 = reg2 / bo'luvchi, P2 = reg3 / bo'luvchi. ПР200: 100.")

    address_ex = models.PositiveIntegerField(
        "AddressEx", default=0, validators=_UINT16,
        help_text=f"{RESERVED_ADDRESS_EX} bo'lmasin: bu plataning o'z kuchlanishi.")
    group = models.PositiveIntegerField("Group", default=0, validators=_UINT16)
    group_ex = models.PositiveIntegerField("GroupEx", default=0, validators=_UINT16)
    handshake = models.PositiveSmallIntegerField("Handshake", choices=HANDSHAKES, default=0)
    username = models.CharField(
        "login", max_length=100, default="-", validators=[_ascii],
        help_text="Bo'sh bo'lmasin (firmware bo'sh satrda yiqiladi). PS turi ishlatmaydi.")
    password = models.CharField(
        "parol", max_length=255, default="-", validators=[_ascii],
        help_text="Bo'sh bo'lmasin. PS turi ishlatmaydi.")

    class Meta:
        ordering = ["position", "id"]
        verbose_name = "RS-485 qurilma"
        verbose_name_plural = "RS-485 qurilmalar (kontrollerga beriladigan ro'yxat)"

    def __str__(self):
        return f"{self.name} (manzil {self.address}, {self.serial_summary})"

    @property
    def serial_summary(self) -> str:
        return f"{self.baud} {self.databits}{'NOE'[self.parity]}{self.stopbits}"

    def clean(self):
        errors = {}
        if self.type == TYPE_PS and not 1 <= (self.address or 0) <= 247:
            errors["address"] = "Modbus RTU manzili 1..247 oralig'ida bo'ladi."
        if self.address_ex == RESERVED_ADDRESS_EX:
            errors["address_ex"] = (f"{RESERVED_ADDRESS_EX} band: kontroller bu bilan "
                                    "plataning o'z kuchlanishini o'qiydi.")
        if errors:
            raise ValidationError(errors)

    def as_protocol_dict(self) -> dict:
        """rtu.protocol.device_descriptor() kutadigan ko'rinish."""
        return {
            "id": self.legacy_id, "type": self.type, "address": self.address,
            "address_ex": self.address_ex, "group": self.group, "group_ex": self.group_ex,
            "baud": self.baud, "databits": self.databits, "stopbits": self.stopbits,
            "parity": self.parity, "handshake": self.handshake,
            "timeout_ms": self.timeout_ms, "username": self.username,
            "password": self.password,
        }


class Reading(models.Model):
    """Kontroller yuborgan bitta o'lchov (POST /instant/{ADDR})."""

    received_at = models.DateTimeField("server vaqti", auto_now_add=True, db_index=True)
    rtu_time = models.CharField("kontroller vaqti", max_length=19, blank=True)
    device = models.ForeignKey(Device, verbose_name="qurilma", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="readings")
    legacy_device_id = models.IntegerField("server ID")
    ok = models.BooleanField("javob bor", default=True,
                             help_text="Yo'q: kontroller qurilmadan Modbus javobini ololmadi.")
    p1 = models.FloatField("P1", null=True, blank=True)
    p2 = models.FloatField("P2", null=True, blank=True)
    reg2 = models.PositiveIntegerField("reg2", default=0)
    reg3 = models.PositiveIntegerField("reg3", default=0)
    ac = models.PositiveSmallIntegerField("AC", default=0)
    fault = models.PositiveSmallIntegerField("Fault", default=0)
    firmware = models.CharField("firmware", max_length=64, blank=True)
    raw_hex = models.TextField("xom tana (hex)", blank=True)

    class Meta:
        ordering = ["-received_at", "-id"]
        verbose_name = "o'lchov"
        verbose_name_plural = "o'lchovlar (ПР200 dan kelgan P1/P2)"

    def __str__(self):
        if not self.ok:
            return f"{self.received_at:%Y-%m-%d %H:%M} ID {self.legacy_device_id}: javob yo'q"
        return f"{self.received_at:%Y-%m-%d %H:%M} ID {self.legacy_device_id}: P1={self.p1} P2={self.p2}"


# --------------------------------------------------------------------------
# Vazifalar (masofaviy buyruqlar): GET /task/{ADDR} javobi, 9 bayt
# (Rtu.Tasks.Controllers.ControllerTask: Timestamp 7 bayt + taskType u8 + status u8).
# Firmware (Controller::ProcessRtuTasks): status=1 kelsa -> 3 ni POST /task ga yuboradi,
# bajaradi, keyin 4 (bajarildi) yoki 5 (bajarilmadi). 1-tur (OTA) server tomonda yo'q.
# --------------------------------------------------------------------------
TASK_REBOOT, TASK_UPDATE_DEVICES = 2, 3
TASK_TYPES = [
    (TASK_UPDATE_DEVICES, "3 — qurilmalar ro'yxatini qayta olish (keyin qayta yuklanadi)"),
    (TASK_REBOOT, "2 — qayta yuklash"),
]
TASK_NEW, TASK_ACCEPTED, TASK_DONE, TASK_FAILED = 1, 3, 4, 5
TASK_STATUSES = [(TASK_NEW, "yangi"), (TASK_ACCEPTED, "qabul qilindi"),
                 (TASK_DONE, "bajarildi"), (TASK_FAILED, "bajarilmadi")]
# Kontroller javob bermasa ham vazifa shuncha martadan ko'p berilmaydi
# (qayta yuklash buyrug'i cheksiz siklga aylanmasin).
TASK_MAX_DELIVERIES = 3


class ControllerTask(models.Model):
    """Kontrollerga beriladigan bitta buyruq."""

    created_at = models.DateTimeField("yaratilgan", auto_now_add=True, db_index=True)
    controller = models.PositiveIntegerField(
        "kontroller manzili (ADDR)", default=2, validators=_UINT16,
        help_text="Rtu.Config dagi Address (URL oxiridagi son, masalan /task/2).")
    task_type = models.PositiveSmallIntegerField("buyruq", choices=TASK_TYPES,
                                                 default=TASK_UPDATE_DEVICES)
    status = models.PositiveSmallIntegerField("holati", choices=TASK_STATUSES, default=TASK_NEW)
    deliveries = models.PositiveSmallIntegerField("necha marta berildi", default=0)
    delivered_at = models.DateTimeField("oxirgi berilgan", null=True, blank=True)
    updated_at = models.DateTimeField("o'zgargan", auto_now=True)
    note = models.CharField("izoh", max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "vazifa"
        verbose_name_plural = "vazifalar (kontrollerga buyruqlar)"

    def __str__(self):
        return f"#{self.pk} ADDR {self.controller}: {self.get_task_type_display()} — {self.state}"

    @property
    def pending(self) -> bool:
        return self.status == TASK_NEW and self.deliveries < TASK_MAX_DELIVERIES

    @property
    def state(self) -> str:
        if self.status == TASK_NEW and self.deliveries >= TASK_MAX_DELIVERIES:
            return f"javob kelmadi ({self.deliveries} marta berildi)"
        if self.status == TASK_NEW:
            return "navbatda" if not self.deliveries else f"berildi ({self.deliveries}), javob kutilmoqda"
        return dict(TASK_STATUSES).get(self.status, f"holat {self.status}")

    def clean(self):
        same = ControllerTask.objects.filter(controller=self.controller, status=TASK_NEW,
                                             deliveries__lt=TASK_MAX_DELIVERIES)
        if self.pk is None and same.exists():
            raise ValidationError("Bu kontroller uchun bajarilmagan vazifa bor — avval u tugasin "
                                  "yoki uni o'chiring.")
