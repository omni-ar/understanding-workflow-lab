"""Checked against values computed by hand and against standard references."""

from __future__ import annotations

import pytest

from engflow.eval.stats import mcnemar_exact, paired, wilson


def test_wilson_matches_known_values() -> None:
    # 0 of 50: the upper bound is z^2 / (n + z^2) = 3.8415 / 53.8415.
    low, high = wilson(0, 50)
    assert low == 0.0 and high == pytest.approx(0.07135, abs=1e-4)
    # 7 of 10, a common textbook example.
    low, high = wilson(7, 10)
    assert (low, high) == (pytest.approx(0.3968, abs=1e-3), pytest.approx(0.8922, abs=1e-3))
    assert wilson(10, 10)[1] == 1.0


def test_wilson_is_wide_for_small_samples() -> None:
    small = wilson(5, 9)
    large = wilson(50, 90)
    assert (small[1] - small[0]) > 2 * (large[1] - large[0]) * 0.9


@pytest.mark.parametrize("bad", [(1, 0), (-1, 5), (6, 5)])
def test_wilson_rejects_impossible_counts(bad: tuple[int, int]) -> None:
    with pytest.raises(ValueError):
        wilson(*bad)


def test_mcnemar_exact_values() -> None:
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(0, 5) == pytest.approx(0.0625)  # 2 * 0.5**5
    assert mcnemar_exact(5, 0) == pytest.approx(0.0625)  # symmetric
    assert mcnemar_exact(0, 6) == pytest.approx(0.03125)
    assert mcnemar_exact(3, 3) == 1.0
    assert mcnemar_exact(1, 9) == pytest.approx(0.021484375)  # 2 * 11 / 1024


def test_paired_counts_only_shared_scenarios() -> None:
    a = {"S1": True, "S2": True, "S3": False, "S4": False, "S5": True}
    b = {"S1": True, "S2": False, "S3": True, "S4": False, "S6": True}
    result = paired(a, b)
    assert (result.both, result.only_a, result.only_b, result.neither) == (1, 1, 1, 1)
    assert result.p_value == 1.0
    assert result.missing == ("S5", "S6")
