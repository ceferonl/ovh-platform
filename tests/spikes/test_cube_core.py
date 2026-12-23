# SPDX-License-Identifier: MPL-2.0
"""Spike #155: Cube Core as semantic layer on the HR tables."""

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import NamedTuple

FTE_QUANTUM = Decimal("0.0001")
NO_FIGURES = (0, Decimal("0.0000"))


class UnitFigures(NamedTuple):
    """Headcount figures of one organisational unit."""

    active_employees: int
    total_fte: Decimal


def to_fte(value: float | Decimal) -> Decimal:
    """Round an FTE value to four decimals.

    Args:
        value: FTE as a double from Cube or a Decimal from platinum.

    Returns:
        The value as a Decimal with four decimals.
    """
    return Decimal(str(value)).quantize(FTE_QUANTUM)


def _rounded(figures: UnitFigures) -> UnitFigures:
    return UnitFigures(figures.active_employees, to_fte(figures.total_fte))


def compare_figures(platinum: Mapping[str, UnitFigures], cube: Mapping[str, UnitFigures]) -> list[str]:
    """Compare Cube figures with platinum figures, exactly.

    A unit missing at Cube is correct only when platinum has no employees and no FTE.

    Args:
        platinum: Figures per unit from the platinum table.
        cube: Figures per unit from the Cube SQL API.

    Returns:
        One text per difference, empty when both sides are equal.
    """
    differences: list[str] = []
    for unit, raw in sorted(platinum.items()):
        expected = _rounded(raw)
        if unit not in cube:
            if expected != UnitFigures(*NO_FIGURES):
                differences.append(f"{unit}: missing at Cube, platinum has {expected}")
            continue
        actual = _rounded(cube[unit])
        if actual != expected:
            differences.append(f"{unit}: platinum {expected}, Cube {actual}")
    differences.extend(f"{unit}: only at Cube, {cube[unit]}" for unit in sorted(set(cube) - set(platinum)))
    return differences


def cube_rows(rows: Iterable[tuple[str, int, float]]) -> dict[str, UnitFigures]:
    """Turn SQL API rows into figures per unit.

    Args:
        rows: Tuples of unit, active employees and total FTE.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.
    """
    return {unit: UnitFigures(count, to_fte(fte)) for unit, count, fte in rows}


def test_compare_equal_is_empty() -> None:
    """Equal figures on both sides give no difference."""
    same = {"OU1": UnitFigures(3, Decimal("2.5000"))}
    assert compare_figures(same, same) == []


def test_compare_flags_fte_diff() -> None:
    """A total_fte off by 0.0001 is a difference."""
    platinum = {"OU1": UnitFigures(3, Decimal("12.3000"))}
    cube = {"OU1": UnitFigures(3, Decimal("12.3001"))}
    assert len(compare_figures(platinum, cube)) == 1


def test_compare_flags_count_diff() -> None:
    """A different active_employees is a difference."""
    platinum = {"OU1": UnitFigures(3, Decimal(1))}
    cube = {"OU1": UnitFigures(4, Decimal(1))}
    assert len(compare_figures(platinum, cube)) == 1


def test_compare_rounds_double() -> None:
    """A double sum like 0.1 + 0.2 equals 0.3000 after rounding."""
    platinum = {"OU1": UnitFigures(1, Decimal("0.3000"))}
    assert compare_figures(platinum, cube_rows([("OU1", 1, 0.1 + 0.2)])) == []


def test_compare_missing_zero_ok() -> None:
    """A unit missing at Cube is fine when platinum has 0 and 0."""
    assert compare_figures({"OU1": UnitFigures(0, Decimal(0))}, {}) == []


def test_compare_flags_missing_unit() -> None:
    """A unit missing at Cube with figures in platinum is a difference."""
    assert compare_figures({"OU1": UnitFigures(1, Decimal(1))}, {}) != []


def test_compare_flags_extra_unit() -> None:
    """A unit only at Cube is a difference."""
    assert compare_figures({}, {"OU9": UnitFigures(0, Decimal(0))}) != []
