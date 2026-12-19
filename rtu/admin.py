from django.contrib import admin
from django.utils.html import format_html

from .models import RawRequest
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
