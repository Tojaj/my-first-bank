"""Geometry of the charts, which are SVG made on the server."""

from collections.abc import Sequence
from dataclasses import dataclass

# The drawing in units of its viewBox. Beside it is room for the labels of the grid lines.
WIDTH, HEIGHT = 360, 200
LEFT, RIGHT, TOP, BOTTOM = 4, 270, 12, 172


@dataclass(frozen=True)
class Tick:
    """A horizontal grid line with its amount."""

    y: int
    halers: int


@dataclass(frozen=True)
class BalanceChart:
    # The `d` of an SVG path.
    line: str
    ticks: tuple[Tick, ...]


def balance_chart(points: Sequence[tuple[int, int]]) -> BalanceChart:
    """A stepped line through (time, halers), because a balance changes only with operations.

    The times must not go back.
    """
    step = _tick_step(max(halers for _, halers in points))
    count = max(1, -(-max(halers for _, halers in points) // step))
    top = step * count
    start = points[0][0]
    length = max(1, points[-1][0] - start)

    def y(halers: int) -> float:
        return BOTTOM - (BOTTOM - TOP) * halers / top

    line = [f"M{LEFT:.1f} {y(points[0][1]):.1f}"]
    for time, halers in points[1:]:
        x = LEFT + (RIGHT - LEFT) * (time - start) / length
        line.append(f"H{x:.1f} V{y(halers):.1f}")
    ticks = tuple(Tick(round(y(step * n)), step * n) for n in range(count + 1))
    return BalanceChart(" ".join(line), ticks)


def _tick_step(highest: int) -> int:
    """The smallest of 1, 2, 5, 10, 20... that needs at most 4 steps."""
    power = 1
    while True:
        for digit in (1, 2, 5):
            if digit * power * 4 >= highest:
                return digit * power
        power *= 10
