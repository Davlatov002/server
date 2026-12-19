"""Admin foydalanuvchini .env dagi ma'lumotlardan yaratadi (agar hali bo'lmasa).

Konteyner har ishga tushganda docker/entrypoint.sh chaqiradi:
  DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_PASSWORD, DJANGO_SUPERUSER_EMAIL

Foydalanuvchi allaqachon bo'lsa, unga TEGILMAYDI: admin panelda o'zgartirilgan
parol qayta ishga tushirishda eski holiga qaytib qolmaydi.
"""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "DJANGO_SUPERUSER_USERNAME/PASSWORD dan admin yaratadi (bo'lmasa)."

    def handle(self, *args, **options):
        username = os.environ.get("DJANGO_SUPERUSER_USERNAME", "").strip()
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "").strip()

        if not username or not password:
            self.stdout.write(
                "ensure_superuser: DJANGO_SUPERUSER_USERNAME/PASSWORD berilmagan — o'tkazib yuborildi"
            )
            return

        User = get_user_model()
        if User.objects.filter(username=username).exists():
            self.stdout.write(f"ensure_superuser: '{username}' allaqachon mavjud")
            return

        User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"ensure_superuser: admin '{username}' yaratildi"))
