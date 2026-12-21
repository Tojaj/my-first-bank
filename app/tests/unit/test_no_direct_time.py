"""Domain code must read time only through the Clock (TIM-010)."""

import ast
from pathlib import Path

DOMAIN = Path(__file__).resolve().parents[2] / "domain"
FORBIDDEN = frozenset(
    {
        "time.time",
        "time.time_ns",
        "time.monotonic",
        "time.monotonic_ns",
        "datetime.datetime.now",
        "datetime.datetime.utcnow",
        "datetime.datetime.today",
        "datetime.date.today",
    }
)


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Map each local name to the dotted name it was imported as."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
                else:
                    root = alias.name.split(".")[0]
                    names[root] = root
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _short(canonical: str) -> str:
    return ".".join(canonical.split(".")[-2:])


def _violations(source: str) -> list[str]:
    tree = ast.parse(source)
    names = _aliases(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            dotted = _dotted(node)
            if dotted is None:
                continue
            root, _, rest = dotted.partition(".")
            canonical = f"{names.get(root, root)}.{rest}"
            if canonical in FORBIDDEN:
                found.append(_short(canonical))
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                canonical = f"{node.module}.{alias.name}"
                if canonical in FORBIDDEN:
                    found.append(_short(canonical))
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
