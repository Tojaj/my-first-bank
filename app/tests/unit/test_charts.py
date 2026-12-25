"""Geometry of the chart of a balance (issue #152)."""

import pytest

from web.charts import BOTTOM, LEFT, RIGHT, TOP, balance_chart


def test_section_7_1_line_changes_only_with_operations():
    chart = balance_chart([(0, 100), (50, 300), (100, 200)])
    middle = (LEFT + RIGHT) / 2
    # The axis goes from 0 to 300, so each third of the height is 100.
    third = (BOTTOM - TOP) / 3
    assert chart.line == (
        f"M{LEFT:.1f} {BOTTOM - third:.1f} H{middle:.1f} V{TOP:.1f} H{RIGHT:.1f} V{TOP + third:.1f}"
    )


@pytest.mark.parametrize(
    ("highest", "ticks"),
    [
        (0, [0, 1]),
        (1, [0, 1]),
        (3, [0, 1, 2, 3]),
        (103_000, [0, 50_000, 100_000, 150_000]),
        (100_000, [0, 50_000, 100_000]),
        (9_999_999_999, [0, 5_000_000_000, 10_000_000_000]),
    ],
)
def test_section_7_1_few_round_grid_lines_from_zero(highest: int, ticks: list[int]):
    chart = balance_chart([(0, 0), (1, highest)])
    assert [tick.halers for tick in chart.ticks] == ticks
    assert (chart.ticks[0].y, chart.ticks[-1].y) == (BOTTOM, TOP)


def test_section_7_1_area_ends_at_the_axis():
    chart = balance_chart([(0, 100), (50, 300)])
    assert chart.area == f"{chart.line} V{BOTTOM} H{LEFT} Z"


def test_section_7_1_long_labels_move_the_drawing_to_the_right():
    assert balance_chart([(0, 0), (1, 50_000)]).left == LEFT
    chart = balance_chart([(0, 0), (1, 9_999_999_999)])
    # Room for "100,000,000".
    assert chart.label_x >= 11 * 7
    assert chart.line.startswith(f"M{chart.left:.1f} ")


def test_section_7_1_operations_at_one_moment():
    assert balance_chart([(5, 100), (5, 100)]).line.count(f"H{LEFT:.1f}") == 1
