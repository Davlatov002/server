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
