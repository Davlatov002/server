from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html

import json

from .models import (TASK_UPDATE_DEVICES, ArchiveRecord, ControllerTask, Device,
                     FlowmeterInstant, FlowmeterMessage, RawRequest, Reading)
from . import protocol


@admin.register(RawRequest)
class RawRequestAdmin(admin.ModelAdmin):
    list_display = (
        "pk",
        "received_at",
        "method",
        "path",
        "body_size",
        "remote_addr",
        "content_type",
    )
    list_filter = ("method", "received_at", "content_type")
    search_fields = ("path", "remote_addr", "authorization", "user_agent", "query_string")
    readonly_fields = (
        "received_at",
        "remote_addr",
        "method",
        "path",
        "query_string",
        "content_type",
        "content_length",
        "authorization",
        "user_agent",
        "host_header",
        "headers",
        "body_size",
        "capture_file",
        "response_status",
        "hexdump_view",
        "strings_view",
    )
    exclude = ("body", "response_body")

    def get_queryset(self, request):
        # Ro'yxatda xom tanalar (50 MB gacha) yuklanmasin; detail sahifada
        # body_bytes murojaat qilinganda alohida o'qiladi.
        return super().get_queryset(request).defer("body", "response_body")

    def has_add_permission(self, request):
        # Yozuvlar faqat qurilmadan keladi.
        return False

    @admin.display(description="Tana (hex dump)")
    def hexdump_view(self, obj):
        dump = protocol.hexdump(obj.body_bytes, limit=2048)
        return format_html("<pre style='font-size:12px'>{}</pre>", dump)

    @admin.display(description="Ichidagi matnlar")
    def strings_view(self, obj):
        runs = protocol.ascii_runs(obj.body_bytes[: protocol.STRINGS_SCAN_LIMIT])
        text = "\n".join(f"@{off}: {s}" for off, s in runs) or "(yo'q)"
        return format_html("<pre style='font-size:12px'>{}</pre>", text)


REBOOT_HINT = ("Ro'yxat saqlandi. Kontroller uni faqat yoqilganda oladi: o'chirib-yoqing "
               "yoki <a href=\"{}\">\"ro'yxatni qayta olish\" vazifasini yuboring</a> "
               "(~60 soniyada oladi va qayta yuklanadi).")


def _reboot_hint(model_admin, request):
    # Bir nechta qator birdan saqlansa ham xabar bir marta chiqsin.
    if not getattr(request, "_flowlink_reboot_hint", False):
        request._flowlink_reboot_hint = True
        url = reverse("admin:rtu_controllertask_add") + f"?task_type={TASK_UPDATE_DEVICES}"
        model_admin.message_user(request, format_html(REBOOT_HINT, url), messages.WARNING)


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("name", "enabled", "position", "legacy_id", "type", "address",
                    "serial_summary", "timeout_ms", "divisor", "last_reading")
    list_display_links = ("name",)
    list_editable = ("enabled", "position")
    readonly_fields = ("descriptor_view",)
    fieldsets = (
        (None, {"fields": ("name", "enabled", "position", "legacy_id")}),
        ("RS-485 liniyasi (qurilmadagi sozlamalar bilan bir xil bo'lsin)", {
            "fields": ("type", "address", "baud", "databits", "parity", "stopbits",
                       "timeout_ms", "divisor"),
        }),
        ("Qo'shimcha (odatda o'zgartirilmaydi)", {
            "classes": ("collapse",),
            "fields": ("address_ex", "group", "group_ex", "handshake", "username", "password"),
        }),
        ("Kontrollerga yuboriladigan javob", {"fields": ("descriptor_view",)}),
    )

    @admin.display(description="port")
    def serial_summary(self, obj):
        return obj.serial_summary

    @admin.display(description="oxirgi o'lchov")
    def last_reading(self, obj):
        r = obj.readings.first()
        return str(r) if r else "—"

    @admin.display(description="GET /task/dev/{ADDR}/{n} tanasi (hex)")
    def descriptor_view(self, obj):
        if obj.pk is None:
            return "Saqlangandan keyin ko'rinadi."
        data = protocol.device_descriptor(obj.as_protocol_dict())
        return format_html("<pre style='font-size:12px'>{} bayt\n{}</pre>",
                           len(data), protocol.hexdump(data))

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        _reboot_hint(self, request)

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        _reboot_hint(self, request)

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        _reboot_hint(self, request)


@admin.register(Reading)
class ReadingAdmin(admin.ModelAdmin):
    list_display = ("received_at", "device", "legacy_device_id", "ok", "p1", "p2",
                    "reg2", "reg3", "fault", "rtu_time")
    list_filter = ("ok", "device", "received_at")
    date_hierarchy = "received_at"

    def has_add_permission(self, request):
        # O'lchovlar faqat kontrollerdan keladi.
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ControllerTask)
class ControllerTaskAdmin(admin.ModelAdmin):
    list_display = ("pk", "created_at", "controller", "task_type", "state", "deliveries",
                    "delivered_at", "updated_at", "note")
    list_filter = ("status", "task_type", "controller")
    fields = ("controller", "task_type", "note", "status", "deliveries", "delivered_at",
              "created_at", "updated_at")

    def get_readonly_fields(self, request, obj=None):
        ro = ["status", "deliveries", "delivered_at", "created_at", "updated_at"]
        return ro + ["controller", "task_type"] if obj is not None else ro

    @admin.display(description="holati")
    def state(self, obj):
        return obj.state

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change:
            self.message_user(request, "Vazifa navbatga qo'yildi. Kontroller uni ~60 soniyada "
                              "GET /task/{} orqali oladi; holati shu yerda yangilanadi."
                              .format(obj.controller), messages.SUCCESS)


class _ReadOnlyAdmin(admin.ModelAdmin):
    """Kontrollerdan keladigan yozuvlar: qo'lda qo'shilmaydi va tahrirlanmaydi."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(FlowmeterInstant)
class FlowmeterInstantAdmin(_ReadOnlyAdmin):
    list_display = ("received_at", "device", "legacy_device_id", "timestamp", "pressure",
                    "differential_pressure", "temperature", "current_flow", "today_flow",
                    "yesterday_flow", "voltage")
    list_filter = ("device", "received_at")
    date_hierarchy = "received_at"


@admin.register(ArchiveRecord)
class ArchiveRecordAdmin(_ReadOnlyAdmin):
    list_display = ("timestamp", "kind", "device", "legacy_device_id", "volume", "pressure",
                    "differential_pressure", "temperature", "flow_time", "received_at")
    list_filter = ("kind", "device")
    search_fields = ("timestamp", "pointer")


@admin.register(FlowmeterMessage)
class FlowmeterMessageAdmin(_ReadOnlyAdmin):
    list_display = ("received_at", "kind", "device", "legacy_device_id", "summary")
    list_filter = ("kind", "device")
    exclude = ("body",)
    readonly_fields = ("received_at", "kind", "device", "legacy_device_id", "data_view", "body_view")

    @admin.display(description="qiymatlar")
    def summary(self, obj):
        text = ", ".join(f"{k}={v}" for k, v in (obj.data or {}).items()
                         if k not in ("timestamp_rtc",))
        return text[:160] + ("…" if len(text) > 160 else "")

    @admin.display(description="ochilgan qiymatlar")
    def data_view(self, obj):
        return format_html("<pre style='font-size:12px'>{}</pre>",
                           json.dumps(obj.data, ensure_ascii=False, indent=2))

    @admin.display(description="xom tana (hex)")
    def body_view(self, obj):
        return format_html("<pre style='font-size:12px'>{}</pre>",
                           protocol.hexdump(bytes(obj.body or b""), limit=2048))
