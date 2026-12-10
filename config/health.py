"""
Whether this instance can serve requests, for Docker and load balancers.

Answers 200 only once the process is serving and the database answers, so
"healthy" means ready for traffic. That is a readiness check: an orchestrator
that restarts unhealthy instances (a Kubernetes liveness probe) should not use
it, or a database outage would restart every instance for nothing.
"""

import logging

from django.db import DatabaseError, connection
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)


@extend_schema(exclude=True)  # for the infrastructure, not part of the catalog API
class HealthView(APIView):
    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except DatabaseError as error:
            logger.warning(
                "Health check failed: database unavailable",
                extra={"event": "health_check_failed", "error": str(error)},
            )
            return self.answer("unavailable", status=503)
        return self.answer("ok", status=200)

    @staticmethod
    def answer(state, status):
        # Never from a cache: an old "ok" would hide an outage.
        return Response({"status": state}, status=status, headers={"Cache-Control": "no-store"})
