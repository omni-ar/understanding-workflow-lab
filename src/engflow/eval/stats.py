"""Small, exact statistics for pass/fail results on matched scenarios.

Two questions only:

1. How sure are we about one arm's pass rate?  -> Wilson score interval.
   Better than "p +/- 1.96*sqrt(p(1-p)/n)", which gives nonsense (like 0 +/- 0) when every
   scenario passes or fails, exactly the situation small agent benchmarks are often in.

2. Does arm B pass more scenarios than arm A on the *same* scenarios?  -> exact McNemar test.
   Scenarios both arms pass, or both fail, say nothing about the difference. Only the
   discordant ones count: b = "A passed, B failed", c = "A failed, B passed". If the arms were
   equally good, each discordant scenario would be a fair coin flip, so the p-value is a
   two-sided binomial test on min(b, c) out of b + c.

Assumption behind both: scenarios are independent units. Repeated runs of one scenario are not
independent and must not be counted as extra scenarios.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Z_95 = 1.959963984540054


def wilson(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Two-sided Wilson score interval for a binomial proportion."""
    if n <= 0 or not 0 <= successes <= n:
        raise ValueError("need 0 <= successes <= n and n > 0")
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    # At 0 or n successes the bound is exactly 0 or 1 in theory; avoid float residue.
    low = 0.0 if successes == 0 else max(0.0, centre - half)
    high = 1.0 if successes == n else min(1.0, centre + half)
    return low, high


def mcnemar_exact(only_a: int, only_b: int) -> float:
    """Two-sided exact McNemar p-value from the two discordant counts."""
    if only_a < 0 or only_b < 0:
        raise ValueError("counts must be non-negative")
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (1 << n)
    return min(1.0, 2 * tail)


@dataclass(frozen=True)
class Paired:
    both: int
    only_a: int  # A passed, B failed
    only_b: int  # A failed, B passed
    neither: int
    p_value: float
    missing: tuple[str, ...]  # scenarios present in only one result set


def paired(a: dict[str, bool], b: dict[str, bool]) -> Paired:
    """Compare two arms scenario by scenario; ignore scenarios not run by both."""
    shared = sorted(set(a) & set(b))
    both = sum(1 for s in shared if a[s] and b[s])
    only_a = sum(1 for s in shared if a[s] and not b[s])
    only_b = sum(1 for s in shared if b[s] and not a[s])
    neither = len(shared) - both - only_a - only_b
    return Paired(
        both,
        only_a,
        only_b,
        neither,
        mcnemar_exact(only_a, only_b),
        tuple(sorted(set(a) ^ set(b))),
    )
