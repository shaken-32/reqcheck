from pathlib import Path

from django.conf import settings
from rest_framework import serializers

from reqcheck.document import SUPPORTED_EXTENSIONS

from .models import Run


class UploadSerializer(serializers.Serializer):
    file = serializers.FileField(max_length=255, allow_empty_file=False)
    no_cache = serializers.BooleanField(required=False, default=False)

    def validate_file(self, f):
        ext = Path(f.name).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            raise serializers.ValidationError(
                f"Format '{ext or 'no extension'}' is not supported. Supported: "
                f"{', '.join(sorted(SUPPORTED_EXTENSIONS))}.")
        limit = settings.REQCHECK_MAX_UPLOAD_MB * 1024 * 1024
        if f.size > limit:
            raise serializers.ValidationError(f"The file is larger than {settings.REQCHECK_MAX_UPLOAD_MB} MB.")
        return f


class RunSerializer(serializers.ModelSerializer):
    class Meta:
        model = Run
        fields = ["id", "original_name", "status", "stage", "message", "progress", "model_name",
                  "agent_version", "error", "created_at", "finished_at"]
        read_only_fields = fields


class RunDetailSerializer(RunSerializer):
    class Meta(RunSerializer.Meta):
        fields = RunSerializer.Meta.fields + ["result", "report_md"]
        read_only_fields = fields
