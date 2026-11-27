from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from reqcheck.config import load_settings
from reqcheck.document import SUPPORTED_EXTENSIONS
from reqcheck.pipeline import agent_version

from .models import Run
from .serializers import RunDetailSerializer, RunSerializer, UploadSerializer
from .services import start_run


class IndexView(TemplateView):
    template_name = "runs/index.html"


class StatusView(APIView):
    """Service readiness: whether the key is set and which model is used. The key itself is never returned."""

    def get(self, request):
        cfg = load_settings()
        return Response({
            "ready": bool(cfg.api_key),
            "model": cfg.model,
            "agent_version": agent_version(),
            "max_upload_mb": settings.REQCHECK_MAX_UPLOAD_MB,
            "formats": sorted(SUPPORTED_EXTENSIONS),
        })


def _expire_if_stale(run: Run) -> Run:
    """A run that has not been updated for too long (e.g. the server restarted) is treated as interrupted."""
    limit = timedelta(minutes=settings.REQCHECK_STALE_MINUTES)
    if run.status in (Run.Status.QUEUED, Run.Status.RUNNING) and timezone.now() - run.updated_at > limit:
        run.status = Run.Status.FAILED
        run.error = "Run interrupted: the server was restarted or the run did not respond for too long."
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error", "finished_at", "updated_at"])
    return run


class RunListCreateView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def get_throttles(self):
        if self.request.method == "POST":
            self.throttle_scope = "runs_create"
            return [ScopedRateThrottle()]
        return []

    def get(self, request):
        runs = [_expire_if_stale(r) for r in Run.objects.all()[:15]]
        return Response(RunSerializer(runs, many=True).data)

    def post(self, request):
        ser = UploadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        if not load_settings().api_key:
            return Response(
                {"detail": "GEMINI_API_KEY is not set on the server. Add the key to the .env file and restart the server."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE)

        upload = ser.validated_data["file"]
        run = Run.objects.create(original_name=get_valid_filename(upload.name)[:255] or "document",
                                 no_cache=ser.validated_data["no_cache"])
        run_dir = Path(settings.MEDIA_ROOT) / "runs" / str(run.id)
        run_dir.mkdir(parents=True, exist_ok=True)
        target = run_dir / ("input" + Path(upload.name).suffix.lower())  # our own file name: no path traversal
        with open(target, "wb") as out:
            for chunk in upload.chunks():
                out.write(chunk)
        run.input_path = str(target)
        run.save(update_fields=["input_path", "updated_at"])
        start_run(run.id)
        return Response(RunSerializer(run).data, status=status.HTTP_202_ACCEPTED)


class RunDetailView(APIView):
    def get(self, request, pk):
        run = _expire_if_stale(get_object_or_404(Run, pk=pk))
        data = RunDetailSerializer(run).data if run.status == Run.Status.DONE else RunSerializer(run).data
        return Response(data)


class RunReportView(APIView):
    """The finished Markdown report. ?download=1 - as a downloadable file."""

    def get(self, request, pk):
        run = get_object_or_404(Run, pk=pk)
        if run.status != Run.Status.DONE:
            return Response({"detail": "The report is not ready yet."}, status=status.HTTP_409_CONFLICT)
        resp = HttpResponse(run.report_md, content_type="text/markdown; charset=utf-8")
        if request.query_params.get("download"):
            resp["Content-Disposition"] = f'attachment; filename="report-{str(run.id)[:8]}.md"'
        return resp
