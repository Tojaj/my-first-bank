"""Geometry of the charts, which are SVG made on the server."""

from collections.abc import Sequence
from dataclasses import dataclass

# The drawing in units of its viewBox. On the left is room for the labels of the grid lines.
WIDTH, HEIGHT = 318, 198
LEFT, RIGHT, TOP, BOTTOM = 46, 302, 12, 168
# Between a label and the drawing, and the width of a character of a label.
_LABEL_GAP, _LABEL_CHARACTER = 9, 9


@dataclass(frozen=True)
class Tick:
    """A horizontal grid line with its amount."""

    y: int
    halers: int


@dataclass(frozen=True)
class BalanceChart:
    # The `d` of SVG paths: the balance itself, and the area below it.
    line: str
    area: str
    ticks: tuple[Tick, ...]
    # Where the drawing starts: `LEFT`, or more for amounts with long labels.
    left: int
    # Height of the last balance.
    last_y: str

    @property
    def label_x(self) -> int:
        """Where the labels of the grid lines end."""
        return self.left - _LABEL_GAP


def balance_chart(points: Sequence[tuple[int, int]]) -> BalanceChart:
    """A stepped line through (time, halers), because a balance changes only with operations.

    The times must not go back.
    """
    step = _tick_step(max(halers for _, halers in points))
    count = max(1, -(-max(halers for _, halers in points) // step))
    top = step * count
    start = points[0][0]
    length = max(1, points[-1][0] - start)

    ticks = [step * n for n in range(count + 1)]
    left = max(LEFT, _LABEL_GAP + _LABEL_CHARACTER * max(map(_label_length, ticks)))

    def y(halers: int) -> float:
        return BOTTOM - (BOTTOM - TOP) * halers / top

    line = [f"M{left:.1f} {y(points[0][1]):.1f}"]
    for time, halers in points[1:]:
        x = left + (RIGHT - left) * (time - start) / length
        line.append(f"H{x:.1f} V{y(halers):.1f}")
    drawn = " ".join(line)
    return BalanceChart(
        line=drawn,
        area=f"{drawn} V{BOTTOM} H{left} Z",
        ticks=tuple(Tick(round(y(halers)), halers) for halers in ticks),
        left=left,
        last_y=f"{y(points[-1][1]):.1f}",
    )


def _label_length(halers: int) -> int:
    """Characters of an amount such as `1 000` or `0,50`."""
    return len(f"{halers // 100:,}") + (3 if halers % 100 else 0)


def _tick_step(highest: int) -> int:
    """The smallest of 1, 2, 5, 10, 20... that needs at most 4 steps."""
    power = 1
    while True:
        for digit in (1, 2, 5):
            if digit * power * 4 >= highest:
                return digit * power
        power *= 10


@dataclass(frozen=True)
class RingPart:
    """A part of the half ring: values of `stroke-dasharray` and `stroke-dashoffset`."""

    # The class of its color.
    look: str
    dash: str
    offset: str


@dataclass(frozen=True)
class SourceRing:
    """Where the money of an envelope or a child came from, as parts of a half ring."""

    total_halers: int
    parts: tuple[RingPart, ...]


def source_ring(own_halers: int, bonus_halers: int, interest_halers: int) -> SourceRing | None:
    """None if nothing came in, or if a correction made one of the totals negative."""
    sources = {"own": own_halers, "bonus": bonus_halers, "interest": interest_halers}
    total = sum(sources.values())
    if total <= 0 or min(sources.values()) < 0:
        return None
    parts = []
    before = 0.0
    for look, halers in sources.items():
        percent = 100 * halers / total
        if halers:
            # 1 % is the gap between two parts; a tiny part must still be seen.
            parts.append(RingPart(look, f"{max(percent - 1, 0.5):.1f} 200", f"{-before:.1f}"))
        before += percent
    return SourceRing(total, tuple(parts))
