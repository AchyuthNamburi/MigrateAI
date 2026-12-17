"""Trusted fixture for the Django UTC alias migration."""

from datetime import datetime

from django.db import models
from django.http import JsonResponse
from django.urls import path
from django.utils.timezone import utc


class Event(models.Model):
    at = models.DateTimeField()

    class Meta:
        app_label = "migration_example"


def record(_request):
    event = Event.objects.create(at=datetime(2025, 1, 1, 12, 30, tzinfo=utc))
    event.refresh_from_db()
    return JsonResponse({"at": event.at.isoformat()}, status=201)


urlpatterns = [path("events/", record)]
