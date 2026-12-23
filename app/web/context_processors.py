"""Values available in every template."""

from typing import Any

from django.http import HttpRequest

from web.session import has_write_mode, write_mode_minutes


def write_mode(request: HttpRequest) -> dict[str, Any]:
    return {
        "write_mode": has_write_mode(request),
        "write_mode_minutes": write_mode_minutes(request),
    }
