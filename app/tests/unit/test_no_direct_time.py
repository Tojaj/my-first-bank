"""Domain code must read time only through the Clock (TIM-010)."""

import ast
from pathlib import Path

DOMAIN = Path(__file__).resolve().parents[2] / "domain"
FORBIDDEN = {("time", "time"), ("datetime", "now"), ("datetime", "utcnow")}


def _violations(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute):
            value = node.value
            if isinstance(value, ast.Name) and (value.id, node.attr) in FORBIDDEN:
                found.append(f"{value.id}.{node.attr}")
            elif (
                isinstance(value, ast.Attribute)
                and isinstance(value.value, ast.Name)
                and (value.attr, node.attr) in FORBIDDEN
            ):
                found.append(f"{value.attr}.{node.attr}")
        elif isinstance(node, ast.ImportFrom) and node.module in {"time", "datetime"}:
            for alias in node.names:
                if (node.module, alias.name) in FORBIDDEN:
                    found.append(f"{node.module}.{alias.name}")
    return found


def test_tim_010_domain_does_not_read_time_directly() -> None:
    offenders = {
        str(path.relative_to(DOMAIN)): bad
        for path in DOMAIN.rglob("*.py")
        if path.name != "clock.py" and (bad := _violations(path.read_text()))
    }
    assert offenders == {}


def test_tim_010_scanner_detects_violations() -> None:
    assert _violations("import time\ntime.time()") == ["time.time"]
    assert _violations("import datetime\ndatetime.datetime.now()") == ["datetime.now"]
    assert _violations("from datetime import datetime\ndatetime.utcnow()") == ["datetime.utcnow"]
    assert _violations("from time import time") == ["time.time"]
    assert _violations("x = 1") == []


def test_tim_010_scanner_detects_monotonic_and_nanosecond_clocks() -> None:
    assert _violations("import time\ntime.time_ns()") == ["time.time_ns"]
    assert _violations("import time\ntime.monotonic()") == ["time.monotonic"]
    assert _violations("import time\ntime.monotonic_ns()") == ["time.monotonic_ns"]


def test_tim_010_scanner_detects_today_methods() -> None:
    assert _violations("import datetime\ndatetime.datetime.today()") == ["datetime.today"]
    assert _violations("from datetime import date\ndate.today()") == ["date.today"]
    assert _violations("import datetime\ndatetime.date.today()") == ["date.today"]


def test_tim_010_scanner_follows_aliased_imports() -> None:
    assert _violations("import time as t\nt.time()") == ["time.time"]
    assert _violations("from datetime import datetime as dt\ndt.now()") == ["datetime.now"]
    assert _violations("from datetime import date as d\nd.today()") == ["date.today"]
    assert _violations("from time import time as now_ts") == ["time.time"]
    assert _violations("import datetime as dtm\ndtm.datetime.utcnow()") == ["datetime.utcnow"]
