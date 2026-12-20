import logging
import re
from datetime import datetime

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse
from django.shortcuts import render, get_object_or_404
from django.views.decorators.csrf import csrf_exempt

from .models import ArchiveRecord, Device, FlowmeterInstant, FlowmeterMessage, RawRequest, Reading
from . import protocol

log = logging.getLogger("flowlink")

# nginx (reverse proxy) qo'shadigan sarlavhalar — qurilma yuborgan
# sarlavhalar qatoriga aralashmasligi uchun saqlashdan oldin olib tashlanadi.
PROXY_HEADERS = {"X-Real-Ip", "X-Forwarded-Proto"}

_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def _collect_headers(request) -> dict:
    """request.META dan barcha HTTP sarlavhalarini chiqaradi."""
    headers = {}
    for key, value in request.META.items():
        if key.startswith("HTTP_"):
            name = key[5:].replace("_", "-").title()
            headers[name] = value
    for key in ("CONTENT_TYPE", "CONTENT_LENGTH"):
        if request.META.get(key):
            name = key.replace("_", "-").title()
            headers[name] = request.META[key]
    if settings.BEHIND_PROXY:
        for name in PROXY_HEADERS:
            headers.pop(name, None)
    return headers


def _client_ip(request) -> str | None:
    """Qurilmaning haqiqiy IP manzili (nginx ortida bo'lsa X-Real-IP dan)."""
    if settings.BEHIND_PROXY:
        real_ip = request.META.get("HTTP_X_REAL_IP", "").strip()
        if real_ip:
            return real_ip
    return request.META.get("REMOTE_ADDR") or None


def _safe_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _save_capture_file(method: str, path: str, body: bytes) -> str:
    """Xom tanani captures/ papkasiga .bin fayl qilib yozadi."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    safe = _UNSAFE_FILENAME_CHARS.sub("_", path.strip("/")).strip("._")[:80] or "root"
    safe_method = _UNSAFE_FILENAME_CHARS.sub("_", method)[:10]
    full = settings.CAPTURES_DIR / f"{stamp}__{safe_method}__{safe}.bin"
    try:
        full.write_bytes(body)
    except (OSError, ValueError):
        log.exception("Xom tanani diskka yozib bo'lmadi: %s", full)
        return ""
    return str(full)


@csrf_exempt
def capture(request):
    """Qurilmadan kelgan HAR QANDAY so'rovni to'liq qabul qiladi va saqlaydi."""
    body = request.body or b""
    headers = _collect_headers(request)

    remote = _client_ip(request)
    path = request.path
    query = request.META.get("QUERY_STRING", "")

    # Xom tanani diskka ham yozamiz (offline tahlil uchun).
    capture_file = _save_capture_file(request.method, path, body) if body else ""

    # Javobni quramiz.
    status, content_type, resp_body, extra_headers = protocol.build_response(
        request, body
    )

    # Bazaga yozamiz. Baza xatosi bo'lsa ham qurilmaga javob qaytaramiz —
    # xom tana diskda saqlanib qoladi.
    rec_id = None
    try:
        rec = RawRequest.objects.create(
            remote_addr=remote,
            method=request.method[:10],
            path=path[:2048],
            query_string=query,
            content_type=request.META.get("CONTENT_TYPE", "")[:255],
            content_length=_safe_int(request.META.get("CONTENT_LENGTH")),
            authorization=headers.get("Authorization", "")[:512],
            user_agent=headers.get("User-Agent", "")[:512],
            host_header=headers.get("Host", "")[:255],
            headers=headers,
            body=body,
            body_size=len(body),
            capture_file=capture_file,
            response_status=status,
            response_body=resp_body,
        )
        rec_id = rec.pk
    except Exception:
        log.exception(
            "So'rovni bazaga yozib bo'lmadi (%s %s, fayl=%s)",
            request.method, path, capture_file or "-",
        )

    log.info(
        "#%s  %s %s  from=%s  %d bayt  auth=%r  ct=%r",
        rec_id,
        request.method,
        path,
        remote,
        len(body),
        headers.get("Authorization", ""),
        request.META.get("CONTENT_TYPE", ""),
    )
    if body:
        # Logga qisqa hex preview.
        preview = protocol.hexdump(body, limit=256)
        log.info("tana (ilk 256 bayt):\n%s", preview)

    response = HttpResponse(resp_body, status=status, content_type=content_type)
    for name, value in extra_headers.items():
        response[name] = value
    return response


def health(request):
    """Monitoring uchun: server va baza ishlayaptimi. Bazaga yozmaydi."""
    try:
        RawRequest.objects.exists()
    except Exception:
        log.exception("Health check: baza javob bermadi")
        return HttpResponse("db error", status=503, content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")


@staff_member_required
def dashboard(request):
    """Oxirgi so'rovlar ro'yxati."""
    # Xom tanalar (har biri 50 MB gacha) ro'yxat uchun kerak emas.
    requests = RawRequest.objects.defer("body", "response_body")[:200]
    return render(request, "rtu/dashboard.html", {
        "requests": requests,
        "devices": Device.objects.all(),
        "readings": Reading.objects.select_related("device")[:20],
        # AutoPilot Pro (2082-port)
        "fm_instants": FlowmeterInstant.objects.select_related("device")[:10],
        "fm_archive": ArchiveRecord.objects.select_related("device").order_by("-received_at", "-id")[:10],
        "fm_messages": FlowmeterMessage.objects.select_related("device").defer("body")[:10],
    })


@staff_member_required
def detail(request, pk):
    """Bitta so'rovning to'liq tahlili."""
    rec = get_object_or_404(RawRequest, pk=pk)
    body = rec.body_bytes
    analysis = protocol.analyze(body)
    return render(
        request,
        "rtu/detail.html",
        {"rec": rec, "analysis": analysis, "headers": rec.headers},
    )


@staff_member_required
def raw_body(request, pk):
    """Xom tanani .bin fayl qilib yuklab olish (hex muharrirda tahlil uchun)."""
    rec = get_object_or_404(RawRequest, pk=pk)
    response = HttpResponse(rec.body_bytes, content_type="application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="flowlink_{rec.pk}.bin"'
    return response
