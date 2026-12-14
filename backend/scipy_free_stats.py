"""Exact two-sided McNemar test without SciPy."""
from math import comb
def exact_mcnemar(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return round(min(1.0, p), 6)
