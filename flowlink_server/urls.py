"""Loyiha URL'lari.

Diqqat: tartib muhim. Avval admin va ko'ruvchi (viewer) yo'llari,
oxirida qurilmaning HAR QANDAY yo'lini ushlaydigan catch-all.
"""
from django.contrib import admin
from django.urls import path, re_path, include

from rtu import views

urlpatterns = [
    path("admin/", admin.site.urls),
    # Ko'ruvchi panel — qurilma yo'llariga xalaqit bermasligi uchun
    # noyob prefiks ishlatiladi.
    path("__viewer__/", views.dashboard, name="dashboard"),
    path("__viewer__/<int:pk>/", views.detail, name="detail"),
    path("__viewer__/<int:pk>/raw/", views.raw_body, name="raw_body"),
    # Monitoring (uptime) tekshiruvi — bazaga yozmaydi.
    path("__health__/", views.health, name="health"),
    # Qolgan HAMMA narsa (qurilma so'rovlari) shu yerga tushadi.
    re_path(r"^.*$", views.capture, name="capture"),
]
