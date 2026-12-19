from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="RawRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("received_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("remote_addr", models.GenericIPAddressField(blank=True, null=True)),
                ("method", models.CharField(max_length=10)),
                ("path", models.CharField(max_length=2048)),
                ("query_string", models.TextField(blank=True)),
                ("content_type", models.CharField(blank=True, max_length=255)),
                ("content_length", models.IntegerField(default=0)),
                ("authorization", models.CharField(blank=True, max_length=512)),
                ("user_agent", models.CharField(blank=True, max_length=512)),
                ("host_header", models.CharField(blank=True, max_length=255)),
                ("headers", models.JSONField(default=dict)),
                ("body", models.BinaryField(blank=True)),
                ("body_size", models.IntegerField(default=0)),
                ("capture_file", models.CharField(blank=True, max_length=512)),
                ("response_status", models.IntegerField(default=200)),
                ("response_body", models.BinaryField(blank=True)),
                ("note", models.TextField(blank=True)),
            ],
            options={"ordering": ["-received_at"]},
        ),
    ]
