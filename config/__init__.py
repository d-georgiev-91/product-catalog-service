# Loaded with Django, so that tasks find the Celery application and its settings.
from config.celery import app as celery_app

__all__ = ["celery_app"]
