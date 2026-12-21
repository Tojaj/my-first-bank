from typing import cast

from django.http import HttpResponse
from django.test import Client


def test_healthz_returns_ok():
    # Django ships no type stubs, so the client's return type is not inferred.
    response = cast(HttpResponse, Client().get("/healthz"))
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    assert response.content == b"ok"
