import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Run",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("original_name", models.CharField(max_length=255)),
                ("input_path", models.CharField(blank=True, max_length=500)),
                ("status", models.CharField(
                    choices=[("queued", "Queued"), ("running", "Running"), ("done", "Done"),
                             ("failed", "Failed")],
                    default="queued", max_length=10)),
                ("stage", models.CharField(blank=True, max_length=40)),
                ("message", models.CharField(blank=True, max_length=300)),
                ("progress", models.FloatField(default=0.0)),
                ("no_cache", models.BooleanField(default=False)),
                ("model_name", models.CharField(blank=True, max_length=100)),
                ("agent_version", models.CharField(blank=True, max_length=100)),
                ("result", models.JSONField(blank=True, null=True)),
                ("report_md", models.TextField(blank=True)),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={"ordering": ["-created_at"]},
        ),
    ]
