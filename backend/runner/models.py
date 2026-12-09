from django.conf import settings
from django.db import models
from django.utils import timezone


class Job(models.Model):
    """A long action running in a child process; the page polls this row for real progress."""

    class State(models.TextChoices):
        QUEUED = "queued"     # waiting for a free slot
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"

    kind = models.CharField(max_length=32)
    target = models.CharField(max_length=200, db_index=True)   # for example "change:135"
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="jobs")
    state = models.CharField(max_length=8, choices=State.choices, default=State.QUEUED, db_index=True)
    phase = models.CharField(max_length=32, default="queued")
    done = models.BigIntegerField(default=0)
    total = models.BigIntegerField(null=True, blank=True)
    item = models.CharField(max_length=200, null=True, blank=True)   # a table name, never a value
    stage_started = models.DateTimeField(null=True, blank=True)
    activity = models.JSONField(default=list)
    args = models.JSONField(default=dict)
    result = models.JSONField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True, default="")
    heartbeat = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
