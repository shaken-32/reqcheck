from django.urls import path

from . import views

urlpatterns = [
    path("", views.IndexView.as_view(), name="index"),
    path("api/status/", views.StatusView.as_view(), name="status"),
    path("api/runs/", views.RunListCreateView.as_view(), name="run-list"),
    path("api/runs/<uuid:pk>/", views.RunDetailView.as_view(), name="run-detail"),
    path("api/runs/<uuid:pk>/report/", views.RunReportView.as_view(), name="run-report"),
]
