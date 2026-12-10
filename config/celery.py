"""
The Celery application: background and scheduled work, outside requests.

Settings come from Django's settings, those starting with CELERY_. Tasks are
found in each app's tasks.py.

    celery -A config worker     # runs tasks
    celery -A config beat       # sends scheduled tasks; exactly one instance
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("catalog")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
