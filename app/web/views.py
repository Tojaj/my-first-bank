from django.http import HttpRequest, HttpResponse


def healthz(request: HttpRequest) -> HttpResponse:
    """Liveness probe: no DB access, no auth."""
    return HttpResponse(b"ok", content_type="text/plain")
