import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from .models import Device, RawRequest, Reading
from . import protocol


class TempCapturesMixin:
    """Testlar xom fayllarni loyiha captures/ papkasiga emas, vaqtinchalik papkaga yozadi."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        override = override_settings(CAPTURES_DIR=Path(tmp.name))
        override.enable()
        cls.addClassCleanup(override.disable)


class CaptureTests(TempCapturesMixin, TestCase):
    def test_post_works_with_csrf_checks_enabled(self):
        # Qurilma CSRF token yubormaydi — capture baribir 200 qaytarishi kerak.
        from django.test import Client
        resp = Client(enforce_csrf_checks=True).post(
            "/upload", data=b"\x00\x01", content_type="application/octet-stream"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(RawRequest.objects.count(), 1)

    def test_any_path_and_method_is_captured(self):
        body = b"\x01\x02MxSerializer\x00\xff"
        resp = self.client.post(
            "/api/v1/handshake?id=7",
            data=body,
            content_type="application/octet-stream",
            HTTP_AUTHORIZATION="Basic dGVzdDp0ZXN0",
            HTTP_USER_AGENT="RTU-GSM900",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("X-Server-Time", resp)

        rec = RawRequest.objects.get()
        self.assertEqual(rec.method, "POST")
        self.assertEqual(rec.path, "/api/v1/handshake")
        self.assertEqual(rec.query_string, "id=7")
        self.assertEqual(rec.body_bytes, body)
        self.assertEqual(rec.body_size, len(body))
        self.assertEqual(rec.authorization, "Basic dGVzdDp0ZXN0")
        self.assertEqual(rec.user_agent, "RTU-GSM900")
        self.assertTrue(rec.capture_file.endswith("__POST__api_v1_handshake.bin"))

    def test_get_without_body(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        rec = RawRequest.objects.get()
        self.assertEqual(rec.body_size, 0)
        self.assertEqual(rec.capture_file, "")

    def test_hostile_path_gives_safe_filename(self):
        resp = self.client.post(
            "/../../etc/%00passwd/" + "a" * 500,
            data=b"x",
            content_type="application/octet-stream",
        )
        self.assertEqual(resp.status_code, 200)
        rec = RawRequest.objects.get()
        name = rec.capture_file.replace("\\", "/").rsplit("/", 1)[-1]
        self.assertLess(len(name), 160)
        self.assertNotIn("..", name.split("__", 2)[2])
        self.assertNotIn("\x00", name)

    @override_settings(BEHIND_PROXY=True)
    def test_real_ip_behind_proxy_and_proxy_headers_dropped(self):
        self.client.post(
            "/data", data=b"1", content_type="application/octet-stream",
            HTTP_X_REAL_IP="203.0.113.5", HTTP_X_FORWARDED_PROTO="http",
        )
        rec = RawRequest.objects.get()
        self.assertEqual(rec.remote_addr, "203.0.113.5")
        self.assertNotIn("X-Real-Ip", rec.headers)
        self.assertNotIn("X-Forwarded-Proto", rec.headers)

    @override_settings(BEHIND_PROXY=False)
    def test_proxy_headers_kept_when_not_behind_proxy(self):
        self.client.post(
            "/data", data=b"1", content_type="application/octet-stream",
            HTTP_X_REAL_IP="203.0.113.5",
        )
        rec = RawRequest.objects.get()
        self.assertEqual(rec.remote_addr, "127.0.0.1")
        self.assertEqual(rec.headers.get("X-Real-Ip"), "203.0.113.5")


# Productionда manifest storage collectstatic talab qiladi; testda oddiy storage.
PLAIN_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=PLAIN_STORAGES)
class ViewerTests(TempCapturesMixin, TestCase):
    def setUp(self):
        self.client.post("/x", data=b"abc", content_type="application/octet-stream")
        self.rec = RawRequest.objects.get()

    def test_viewer_requires_login(self):
        for url in ("/__viewer__/", f"/__viewer__/{self.rec.pk}/"):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertIn("/admin/login/", resp["Location"])
        # Login sahifasiga yo'naltirish qurilma yozuvi sifatida saqlanmaydi.
        self.assertEqual(RawRequest.objects.count(), 1)

    def test_viewer_for_staff(self):
        User.objects.create_user("admin", password="pw", is_staff=True)
        self.client.login(username="admin", password="pw")
        self.assertContains(self.client.get("/__viewer__/"), "/x")
        self.assertContains(self.client.get(f"/__viewer__/{self.rec.pk}/"), "61 62 63")
        # Dashboard har 5 soniyada yangilanadi: /favicon.ico so'rovlari yozuvlarni to'ldirib yubormasin.
        for url in ("/__viewer__/", f"/__viewer__/{self.rec.pk}/"):
            self.assertContains(self.client.get(url), '<link rel="icon" href="data:,">')
        self.assertEqual(RawRequest.objects.count(), 1)

    def test_raw_download(self):
        url = f"/__viewer__/{self.rec.pk}/raw/"
        self.assertEqual(self.client.get(url).status_code, 302)
        User.objects.create_user("admin", password="pw", is_staff=True)
        self.client.login(username="admin", password="pw")
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"abc")
        self.assertIn(f"flowlink_{self.rec.pk}.bin", resp["Content-Disposition"])
        self.assertContains(self.client.get(f"/__viewer__/{self.rec.pk}/"), url)

    def test_admin_pages_for_superuser(self):
        User.objects.create_superuser("root", password="pw")
        self.client.login(username="root", password="pw")
        self.assertEqual(self.client.get("/admin/rtu/rawrequest/").status_code, 200)
        resp = self.client.get(f"/admin/rtu/rawrequest/{self.rec.pk}/change/")
        self.assertContains(resp, "61 62 63")
        self.assertEqual(self.client.get("/admin/rtu/rawrequest/add/").status_code, 403)

    def test_health(self):
        resp = self.client.get("/__health__/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"ok")
        self.assertEqual(RawRequest.objects.count(), 1)


class ProtocolTests(TestCase):
    def test_timestamp_scan_is_bounded(self):
        data = b"\x00" * (5 * 1024 * 1024)
        self.assertEqual(protocol.guess_timestamps(data), [])

    def test_timestamp_found(self):
        import struct
        data = b"\xaa\xbb" + struct.pack("<I", 1_700_000_000) + b"\xcc"
        found = protocol.guess_timestamps(data)
        self.assertTrue(any(off == 2 and fmt == "<I" for off, _, fmt, _, _ in found))


class DeviceProtocolTests(TempCapturesMixin, TestCase):
    """Firmware (Rtu.Api) kutadigan javoblar: har birida Content-Length bo'lishi shart."""

    def _get(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp["Content-Length"], str(len(resp.content)), path)
        return resp

    def test_time_is_7_byte_mx_datetime(self):
        import struct
        from django.utils import timezone
        resp = self._get("/task/time/2")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.content), 7)
        year, month, day, hour, minute, second = struct.unpack("<HBBBBB", resp.content)
        now = timezone.localtime()
        self.assertEqual((year, month, day), (now.year, now.month, now.day))
        self.assertTrue(0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60)

    def test_mx_datetime_layout(self):
        import datetime as dt
        self.assertEqual(protocol.mx_datetime(dt.datetime(2026, 12, 20, 9, 5, 7)),
                         bytes([0xEA, 0x07, 12, 20, 9, 5, 7]))

    def test_device_count_is_one_byte(self):
        resp = self._get("/task/dev/count/2")
        self.assertEqual((resp.status_code, resp.content), (200, bytes([1])))

    @staticmethod
    def _firmware_from_bytes(buf, off=0):
        """RTU.Controller.Core.Device::FromBytes (firmware IL) ning aynan takrori."""
        import struct
        f = {}
        f["id"], f["type"], f["address"], f["address_ex"], f["group"], f["group_ex"] = \
            struct.unpack_from("<iHHHHH", buf, off)
        f["baud"] = struct.unpack_from("<i", buf, off + 14)[0]
        f["databits"], f["stopbits"], f["parity"], f["handshake"] = buf[off + 18:off + 22]
        f["timeout_ms"] = struct.unpack_from("<i", buf, off + 22)[0]
        n = buf[off + 26]
        username = buf[off + 27:off + 27 + n].decode("utf-8") or None   # NETMF: bo'sh -> null
        if username is None:
            raise AttributeError("NullReferenceException: Username.Length (IL 0x00b5)")
        k = 2 * len(username)
        password = buf[off + 27 + k:off + 27 + k + buf[off + 26 + k]].decode("utf-8") or None
        f["username"], f["password"] = username, password
        return f

    def test_device_descriptor_parses_like_firmware(self):
        # Haqiqiy qurilma (ADDR=2) 0-qurilmani shunday so'raydi: /task/dev/{ADDR}/{n}.
        resp = self._get("/task/dev/2/0")
        self.assertEqual(resp.status_code, 200)
        parsed = self._firmware_from_bytes(resp.content)
        d = protocol.active_devices()[0]
        for key in ("id", "type", "address", "baud", "databits", "stopbits", "parity", "timeout_ms"):
            self.assertEqual(parsed[key], d[key], key)
        self.assertTrue(parsed["username"] and parsed["password"])
        self.assertEqual(self._get("/task/dev/2/1").status_code, 404)

    def test_descriptor_long_credentials_and_old_bug(self):
        d = dict(protocol.active_devices()[0], username="admin", password="secret")
        parsed = self._firmware_from_bytes(protocol.device_descriptor(d))
        self.assertEqual((parsed["username"], parsed["password"]), ("admin", "secret"))
        # Eski 28 baytli tavsif (login uzunligi 0) firmware'da yiqilardi — shu xato qaytmasin.
        import struct
        old = protocol.device_descriptor(protocol.active_devices()[0])[:26] + b"\0\0"
        with self.assertRaises(AttributeError):
            self._firmware_from_bytes(old)

    @staticmethod
    def _instant_body(reg2, reg3, fw="JP2.22.6.26", dev_id=1):
        import struct
        return (struct.pack("<HBBBBB", 2026, 12, 20, 1, 30, 0) + struct.pack("<HH", reg2, reg3)
                + bytes([1, 0]) + struct.pack("<i", len(fw)) + fw.encode("utf-16-le")
                + struct.pack("<i", dev_id))

    def test_instant_is_decoded_into_readings_csv(self):
        import csv
        with tempfile.TemporaryDirectory() as tmp, override_settings(DATA_DIR=Path(tmp)):
            resp = self.client.post("/instant/2", data=self._instant_body(6265, 16742),
                                    content_type="application/octet-stream")
            self.assertEqual((resp.status_code, resp["Content-Length"]), (200, "0"))
            rows = list(csv.DictReader(open(Path(tmp) / "readings.csv", encoding="utf-8")))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["p1"], rows[0]["p2"], rows[0]["device_id"]), ("62.65", "167.42", "1"))
        self.assertEqual(rows[0]["rtu_time"], "2026-12-20 01:30:00")
        self.assertEqual(RawRequest.objects.get(path="/instant/2").body_size, 43)
        reading = Reading.objects.get()
        self.assertEqual((reading.p1, reading.p2, reading.ok), (62.65, 167.42, True))
        self.assertEqual(reading.device, Device.objects.get(legacy_id=1))

    def test_real_instant_without_modbus_reply(self):
        """Haqiqiy qurilmadan kelgan 39 bayt (#3069): ПР200 javob bermagan -> -1.0, Fault=1."""
        import csv
        body = bytes.fromhex("ea070c14020231000080bf00010900000032002e00320032002e0036002e0032003600"
                             "01000000")
        rec = protocol.decode_instant(body)
        self.assertEqual((rec["ok"], rec["p1"], rec["p2"], rec["fault"]), (False, None, None, 1))
        self.assertEqual((rec["rtu_time"], rec["firmware"], rec["device_id"]),
                         ("2026-12-20 02:02:49", "2.22.6.26", 1))
        with tempfile.TemporaryDirectory() as tmp, override_settings(DATA_DIR=Path(tmp)):
            with self.assertLogs("flowlink", level="WARNING") as logs:
                self.client.post("/instant/2", data=body, content_type="application/octet-stream")
            self.assertTrue(any("JAVOB YO'Q" in m for m in logs.output))
            row = list(csv.DictReader(open(Path(tmp) / "readings.csv", encoding="utf-8")))[0]
        self.assertEqual((row["p1"], row["p2"], row["fault"]), ("", "", "1"))

    def test_broken_instant_still_acknowledged(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(DATA_DIR=Path(tmp)):
            body = self._instant_body(1, 2)[:13] + b"\xff\xff\xff\x7f" + b"\x00" * 8
            with self.assertLogs("flowlink", level="ERROR"):
                resp = self.client.post("/instant/2", data=body, content_type="application/octet-stream")
            self.assertEqual(resp.status_code, 200)
            self.assertFalse((Path(tmp) / "readings.csv").exists())
        self.assertEqual(RawRequest.objects.filter(path="/instant/2").count(), 1)

    def test_no_task_no_device_no_update_is_404(self):
        for path in ("/task/2", "/update/info/2"):
            resp = self._get(path)
            self.assertEqual((resp.status_code, resp.content), (404, b""), path)

    def test_data_upload_is_recorded_and_acknowledged(self):
        resp = self.client.post("/archive/hap/2", data=b"\x01\x02\x03",
                                content_type="application/octet-stream")
        self.assertEqual((resp.status_code, resp.content, resp["Content-Length"]), (200, b"", "0"))
        rec = RawRequest.objects.get(path="/archive/hap/2")
        self.assertEqual((rec.body_bytes, rec.response_status), (b"\x01\x02\x03", 200))

    def test_dashboard_shows_response_status(self):
        User.objects.create_user("admin", password="pw", is_staff=True)
        self.client.login(username="admin", password="pw")
        self.client.get("/task/2")
        self.assertContains(self.client.get("/__viewer__/"), '<span class="pill bad">404</span>', html=False)

    def test_every_request_is_recorded_with_its_response(self):
        self.client.get("/task/time/2")
        self.client.get("/task/2")
        recs = {r.path: r for r in RawRequest.objects.all()}
        self.assertEqual(len(bytes(recs["/task/time/2"].response_body)), 7)
        self.assertEqual(recs["/task/2"].response_status, 404)



@override_settings(STORAGES=PLAIN_STORAGES)
class DeviceListTests(TempCapturesMixin, TestCase):
    """Ro'yxat admin paneldan yoziladi va kontrollerga /task/dev/... orqali yuboriladi."""

    parse = staticmethod(DeviceProtocolTests._firmware_from_bytes)

    def setUp(self):
        User.objects.create_superuser("root", password="pw")
        self.client.login(username="root", password="pw")

    def _form(self, **over):
        data = {"name": "ПР200 #2", "enabled": "on", "position": "1", "legacy_id": "2",
                "type": "255", "address": "5", "baud": "19200", "databits": "8",
                "parity": "2", "stopbits": "1", "timeout_ms": "500", "divisor": "10",
                "address_ex": "0", "group": "0", "group_ex": "0", "handshake": "0",
                "username": "-", "password": "-"}
        data.update(over)
        return data

    def test_migration_seeds_current_pr200(self):
        d = Device.objects.get()
        self.assertEqual((d.legacy_id, d.type, d.address, d.serial_summary, d.timeout_ms),
                         (1, 255, 1, "9600 8N1", 1000))

    def test_device_added_in_admin_is_sent_to_controller(self):
        resp = self.client.post("/admin/rtu/device/add/", self._form(), follow=True)
        self.assertContains(resp, "chirib-yoqing")
        self.assertContains(resp, 'href="/admin/rtu/controllertask/add/?task_type=3"')
        self.assertEqual(self.client.get("/task/dev/count/2").content, bytes([2]))
        parsed = self.parse(self.client.get("/task/dev/2/1").content)
        self.assertEqual(
            (parsed["id"], parsed["address"], parsed["baud"], parsed["parity"], parsed["timeout_ms"]),
            (2, 5, 19200, 2, 500))
        self.assertEqual(self.client.get("/task/dev/2/2").status_code, 404)

    def test_disabled_and_order(self):
        Device.objects.create(name="B", legacy_id=7, address=7, position=0)
        Device.objects.filter(legacy_id=1).update(position=5)
        self.assertEqual(self.parse(self.client.get("/task/dev/2/0").content)["id"], 7)
        Device.objects.update(enabled=False)
        self.assertEqual(self.client.get("/task/dev/count/2").content, bytes([0]))
        self.assertEqual(self.client.get("/task/dev/2/0").status_code, 404)

    def test_admin_rejects_values_controller_cannot_use(self):
        for field, value in (("address", "0"), ("address", "300"), ("address_ex", "33"),
                             ("username", ""), ("password", "parol’"), ("timeout_ms", "0"),
                             ("legacy_id", "1")):
            resp = self.client.post("/admin/rtu/device/add/", self._form(**{field: value}))
            self.assertEqual(resp.status_code, 200, field)
            self.assertTrue(resp.context["adminform"].form.errors.get(field), (field, value))
        self.assertEqual(Device.objects.count(), 1)

    def test_admin_pages_and_descriptor_preview(self):
        d = Device.objects.get()
        self.assertEqual(self.client.get("/admin/rtu/device/").status_code, 200)
        self.assertEqual(self.client.get("/admin/rtu/device/add/").status_code, 200)
        resp = self.client.get(f"/admin/rtu/device/{d.pk}/change/")
        self.assertContains(resp, "30 bayt")
        self.assertEqual(self.client.get("/admin/rtu/reading/").status_code, 200)

    def test_divisor_and_unknown_device_id(self):
        Device.objects.create(name="x10", legacy_id=3, address=3, divisor=10)
        body = DeviceProtocolTests._instant_body
        with tempfile.TemporaryDirectory() as tmp, override_settings(DATA_DIR=Path(tmp)):
            self.client.post("/instant/2", data=body(1234, 56, dev_id=3),
                             content_type="application/octet-stream")
            with self.assertLogs("flowlink", level="WARNING") as logs:
                self.client.post("/instant/2", data=body(1, 2, dev_id=99),
                                 content_type="application/octet-stream")
        self.assertTrue(any("99" in m and "yo'q" in m for m in logs.output))
        scaled, unknown = Reading.objects.order_by("id")
        self.assertEqual((scaled.p1, scaled.p2, scaled.device.name), (123.4, 5.6, "x10"))
        self.assertEqual((unknown.device, unknown.legacy_device_id, unknown.p1), (None, 99, 0.01))

    def test_dashboard_lists_devices_and_readings(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(DATA_DIR=Path(tmp)):
            self.client.post("/instant/2", data=DeviceProtocolTests._instant_body(6265, 16742),
                             content_type="application/octet-stream")
        resp = self.client.get("/__viewer__/")
        self.assertContains(resp, "9600 8N1")
        self.assertContains(resp, "<b>62.65</b>", html=False)
        Device.objects.all().delete()
        self.assertContains(self.client.get("/__viewer__/"), "Ro'yxat bo'sh")

    def test_database_error_gives_503_not_empty_list(self):
        from unittest import mock
        with mock.patch.object(protocol, "active_devices", side_effect=RuntimeError("db")):
            with self.assertLogs("flowlink", level="ERROR"):
                resp = self.client.get("/task/dev/count/2")
        self.assertEqual((resp.status_code, resp.content, resp["Content-Length"]), (503, b"", "0"))

@override_settings(STORAGES=PLAIN_STORAGES)
class ControllerTaskTests(TempCapturesMixin, TestCase):
    """GET/POST /task/{ADDR}: firmware Controller::ProcessRtuTasks bo'yicha."""

    def test_task_lifecycle(self):
        from .models import TASK_REBOOT, ControllerTask
        task = ControllerTask.objects.create(controller=2, task_type=TASK_REBOOT)
        self.assertEqual(self.client.get("/task/5").status_code, 404)   # boshqa kontroller
        resp = self.client.get("/task/2")
        self.assertEqual((resp.status_code, resp["Content-Length"]), (200, "9"))
        rec = protocol.decode_controller_task(resp.content)              # Mx: 7 + u8 + u8
        self.assertEqual((rec["task_type"], rec["status"]), (TASK_REBOOT, 1))
        # Kontroller: holat 3 (qabul qildi) -> navbatdan chiqadi, keyin 4 (bajarildi).
        accepted = resp.content[:8] + bytes([3])
        self.assertEqual(self.client.post("/task/2", data=accepted,
                                          content_type="application/octet-stream").status_code, 200)
        self.assertEqual(self.client.get("/task/2").status_code, 404)
        self.client.post("/task/2", data=resp.content[:8] + bytes([4]),
                         content_type="application/octet-stream")
        task.refresh_from_db()
        self.assertEqual((task.status, task.deliveries, task.state), (4, 1, "bajarildi"))

    def test_unanswered_task_is_given_at_most_3_times(self):
        from .models import ControllerTask
        ControllerTask.objects.create(controller=2)
        codes = [self.client.get("/task/2").status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 404])
        self.assertIn("javob kelmadi", ControllerTask.objects.get().state)

    def test_admin_task_pages(self):
        from django.contrib.auth.models import User
        User.objects.create_superuser("root", "", "pw-123456")
        self.client.login(username="root", password="pw-123456")
        self.assertContains(self.client.get("/admin/rtu/controllertask/add/?task_type=3"),
                            "qayta olish")
        self.client.post("/admin/rtu/controllertask/add/",
                         {"controller": 2, "task_type": 3, "note": ""})
        resp = self.client.post("/admin/rtu/controllertask/add/",
                                {"controller": 2, "task_type": 2, "note": ""})
        self.assertContains(resp, "bajarilmagan vazifa bor")              # ikkinchisi rad etiladi
        self.assertContains(self.client.get("/admin/rtu/controllertask/"), "navbatda")


def _mx_dt(y, mo, d, h=0, mi=0, s=0):
    import struct
    return struct.pack("<HBBBBB", y, mo, d, h, mi, s)


def _mx_f(*vals):
    import struct
    return b"".join(struct.pack("<f", v) for v in vals)


def _mx_str(text):
    import struct
    return struct.pack("<i", len(text)) + text.encode("utf-16-le")


@override_settings(STORAGES=PLAIN_STORAGES)
class AutoPilotProTests(TempCapturesMixin, TestCase):
    """2082-port: firmware AutoPilotProDriver / FlowmeterDriver xatti-harakati bo'yicha."""

    def setUp(self):
        self.dev = Device.objects.create(name="AutoPilot Pro", type=1, address=1, legacy_id=5)

    def post(self, path, body):
        return self.client.post(path, data=body, content_type="application/octet-stream")

    def test_instant_is_decoded_and_shown(self):
        from .models import FlowmeterInstant
        body = (_mx_dt(2026, 12, 20, 14, 0, 5) + _mx_dt(2026, 12, 20, 13, 59, 58)
                + _mx_f(5.25, 120.5, 18.75, 1520.25, 830.5, 36500.0, 13.2))
        self.assertEqual(len(body), 42)                       # Rtu.Models.Flowmeters.Instant
        resp = self.post("/fm/instant/5", body)
        self.assertEqual((resp.status_code, resp["Content-Length"]), (200, "0"))
        r = FlowmeterInstant.objects.get()
        self.assertEqual((r.device, r.timestamp, r.pressure, r.differential_pressure, r.temperature,
                          r.current_flow, r.yesterday_flow, r.voltage),
                         (self.dev, "2026-12-20 13:59:58", 5.25, 120.5, 18.75, 1520.25, 36500.0, 13.2))
        User.objects.create_superuser("root", password="pw")
        self.client.login(username="root", password="pw")
        self.assertContains(self.client.get("/__viewer__/"), "<b>1520.25</b>", html=False)

    def test_config_get_returns_last_posted_body(self):
        from .models import FlowmeterMessage
        self.assertEqual(self.client.get("/pro/cfg/5").status_code, 404)   # -> kontroller POST qiladi
        body = (_mx_dt(2026, 12, 1) + _mx_dt(2026, 12, 20, 14) + _mx_str("GRS-1") + _mx_str("A77")
                + _mx_f(7.0) + bytes([8]) + _mx_f(100.0, 50.0, 101.325, 20.0, 0.5, 98.0, 0, 0, 0.03)
                + bytes([1, 0, 1, 2, 3, 0, 0, 0]) + _mx_f(2.5))
        self.assertEqual(self.post("/pro/cfg/5", body).status_code, 200)
        data = FlowmeterMessage.objects.get(kind="pro/cfg").data
        self.assertEqual((data["meter_name"], data["meter_number"], data["contract_hour"],
                          data["base_pressure"], data["fpv_calculation_method"]),
                         ("GRS-1", "A77", 8, 101.325, 3))
        resp = self.client.get("/pro/cfg/5")                   # endi solishtirish uchun qaytadi
        self.assertEqual((resp.status_code, resp.content), (200, body))
        self.assertEqual(self.client.get("/pro/cfg/6").status_code, 404)   # boshqa qurilma

    def test_archive_pointer_protocol(self):
        from .models import ArchiveRecord
        self.assertEqual(self.client.get("/archive/hap/5").status_code, 404)
        self.post("/archive/hap/5", b"\0\0\0\0")                  # kontroller: PostHAP(id, 0)
        self.assertEqual(self.client.get("/archive/hap/5").content, b"\0\0\0\0")
        rec = lambda ts, v, ptr: _mx_dt(*ts) + _mx_f(v, 5.1, 110.0, 18.0, 60.0) + _mx_str(ptr)
        self.post("/archive/ha/5", rec((2026, 12, 20, 12), 61.5, "0A0B0C01"))
        self.post("/archive/ha/5", rec((2026, 12, 20, 13), 62.0, "0A0B0C02"))
        resp = self.client.get("/archive/hap/5")              # oxirgi yozuvning xom baytlari
        self.assertEqual((resp.status_code, resp.content), (200, bytes.fromhex("0A0B0C02")))
        self.post("/archive/ha/5", rec((2026, 12, 20, 13), 62.0, "0A0B0C02"))   # takror
        self.assertEqual(ArchiveRecord.objects.filter(kind="H").count(), 2)
        self.assertEqual(self.client.get("/archive/dap/5").status_code, 404)   # kunlik alohida
        last = ArchiveRecord.objects.first()
        self.assertEqual((last.timestamp, last.volume, last.device), ("2026-12-20 13:00:00", 62.0, self.dev))

    def test_alarm_and_bad_bodies(self):
        from .models import FlowmeterInstant, FlowmeterMessage
        with self.assertLogs("flowlink", level="WARNING") as logs:
            self.post("/alarm/5", _mx_dt(2026, 12, 20, 14, 5) + bytes([1]))
        self.assertTrue(any("aloqa uzildi" in m for m in logs.output))
        self.assertEqual(FlowmeterMessage.objects.get(kind="alarm").data["alarm_type"], 1)
        with self.assertLogs("flowlink", level="ERROR"):
            self.assertEqual(self.post("/fm/instant/5", b"\x01\x02").status_code, 200)
        self.assertFalse(FlowmeterInstant.objects.exists())
        self.assertEqual(self.client.get("/fm/gc/5").status_code, 404)
        self.assertEqual(self.client.get("/ap/ea/5").status_code, 404)

    def test_admin_rules_for_autopilot_pro(self):
        from django.core.exceptions import ValidationError
        d = Device(name="x", type=1, address=300, legacy_id=9, username="123456789")
        with self.assertRaises(ValidationError) as cm:
            d.full_clean()
        self.assertEqual(set(cm.exception.message_dict) >= {"address", "username"}, True)
        d = dict(self.dev.as_protocol_dict(), username="user", password="pass1234")
        parsed = DeviceProtocolTests._firmware_from_bytes(protocol.device_descriptor(d))
        self.assertEqual((parsed["type"], parsed["username"], parsed["password"]),
                         (1, "user", "pass1234"))


class EnsureSuperuserTests(TestCase):
    def _run(self, **env):
        from io import StringIO
        from unittest import mock
        from django.core.management import call_command
        out = StringIO()
        with mock.patch.dict("os.environ", env):
            call_command("ensure_superuser", stdout=out)
        return out.getvalue()

    def test_creates_admin_once(self):
        env = {"DJANGO_SUPERUSER_USERNAME": "admin", "DJANGO_SUPERUSER_PASSWORD": "pw-1"}
        self.assertIn("yaratildi", self._run(**env))
        user = User.objects.get(username="admin")
        self.assertTrue(user.is_superuser and user.is_staff)
        self.assertTrue(user.check_password("pw-1"))
        # Ikkinchi marta: yangi foydalanuvchi yaratilmaydi, parol o'zgarmaydi.
        env["DJANGO_SUPERUSER_PASSWORD"] = "pw-2"
        self.assertIn("mavjud", self._run(**env))
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(User.objects.get(username="admin").check_password("pw-1"))

    def test_skips_without_env(self):
        self.assertIn("o'tkazib", self._run(DJANGO_SUPERUSER_USERNAME="", DJANGO_SUPERUSER_PASSWORD=""))
        self.assertEqual(User.objects.count(), 0)


@override_settings(STORAGES=PLAIN_STORAGES)
class CookieIsolationTests(TestCase):
    """Shu IP dagi boshqa Django loyihalarning cookie'lari login'ga xalaqit bermasin."""

    def test_login_with_csrf_ignores_other_projects_cookies(self):
        from django.test import Client
        User.objects.create_superuser("admin", password="pw")
        client = Client(enforce_csrf_checks=True)

        resp = client.get("/admin/login/?next=/__viewer__/")
        self.assertIn("flowlink_csrftoken", resp.cookies)
        self.assertNotIn("csrftoken", resp.cookies)
        token = resp.cookies["flowlink_csrftoken"].value

        # Boshqa loyiha (masalan, shu IP ning 80-portidagi sayt) qo'ygan cookie'lar.
        client.cookies["csrftoken"] = "x" * 32
        client.cookies["sessionid"] = "other-project-session"

        resp = client.post(
            "/admin/login/?next=/__viewer__/",
            {"csrfmiddlewaretoken": token, "username": "admin",
             "password": "pw", "next": "/__viewer__/"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/__viewer__/")
        self.assertIn("flowlink_sessionid", resp.cookies)
        self.assertNotIn("sessionid", resp.cookies)
        self.assertEqual(client.get("/__viewer__/").status_code, 200)
        # Boshqa loyihaning sessiya cookie'siga tegilmadi.
        self.assertEqual(client.cookies["sessionid"].value, "other-project-session")


PROXY_SSL = ("HTTP_X_FORWARDED_PROTO", "https")


@override_settings(STORAGES=PLAIN_STORAGES, SECURE_PROXY_SSL_HEADER=PROXY_SSL,
                   ALLOWED_HOSTS=["*"], CSRF_TRUSTED_ORIGINS=[])
class DomainProxyTests(TestCase):
    """https://DOMEN -> boshqa loyiha nginx'i -> FlowLink nginx (8081) -> Django."""

    DOMAIN = "flowlink.example.uz"

    def _login(self, *, proto_header=True):
        from django.test import Client
        User.objects.create_superuser("admin", password="pw")
        client = Client(enforce_csrf_checks=True)
        extra = {"HTTP_HOST": self.DOMAIN}
        if proto_header:
            extra["HTTP_X_FORWARDED_PROTO"] = "https"
        resp = client.get("/admin/login/", **extra)
        token = resp.cookies["flowlink_csrftoken"].value
        return client.post(
            "/admin/login/",
            {"csrfmiddlewaretoken": token, "username": "admin", "password": "pw",
             "next": "/__viewer__/"},
            HTTP_ORIGIN=f"https://{self.DOMAIN}",
            HTTP_REFERER=f"https://{self.DOMAIN}/admin/login/",
            **extra,
        )

    def test_https_login_via_proxy(self):
        resp = self._login()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/__viewer__/")

    def test_https_login_without_proto_header_needs_trusted_origin(self):
        # "https" sarlavhasi yo'qolsa: FLOWLINK_DOMAIN bo'lmasa 403, bo'lsa ishlaydi.
        self.assertEqual(self._login(proto_header=False).status_code, 403)
        User.objects.all().delete()
        with self.settings(CSRF_TRUSTED_ORIGINS=[f"https://{self.DOMAIN}"]):
            self.assertEqual(self._login(proto_header=False).status_code, 302)

    def test_flowlink_domain_setting(self):
        import os
        import subprocess
        import sys
        from django.conf import settings
        env = dict(os.environ, FLOWLINK_DOMAIN="FlowLink.Example.uz",
                   DJANGO_ALLOWED_HOSTS="10.0.0.5", DJANGO_CSRF_TRUSTED_ORIGINS="",
                   DJANGO_SETTINGS_MODULE="flowlink_server.settings")
        code = ("import django; django.setup(); from django.conf import settings as s; "
                "print(s.ALLOWED_HOSTS); print(s.CSRF_TRUSTED_ORIGINS)")
        out = subprocess.run([sys.executable, "-c", code], env=env, cwd=settings.BASE_DIR,
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("flowlink.example.uz", out.splitlines()[0])
        self.assertEqual(out.splitlines()[1], "['https://flowlink.example.uz']")
