"""
JSON answers for errors that happen outside the API views.

DRF formats the errors raised in its views, but Django answers on its own
for unknown URLs, rejected host names and unhandled exceptions, with HTML
pages by default. These give clients the same {"detail": ...} shape for every
error. Django uses them only when DEBUG is off.
"""

from django.http import JsonResponse


def bad_request(request, exception):
    return JsonResponse({"detail": "Bad request."}, status=400)


def not_found(request, exception):
    return JsonResponse({"detail": "Not found."}, status=404)


def server_error(request):
    return JsonResponse({"detail": "A server error occurred."}, status=500)
