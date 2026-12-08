"""Shared logarithmic regression."""

import math
from typing import Optional

Ajuste = tuple[float, float, float]


def ajuste_logaritmico(puntos: list[tuple[float, float]]) -> Optional[Ajuste]:
    """Fits y = a + b·ln(x); returns (a, b, r²) or None."""
    if not puntos:
        return None
    xs = [math.log(x) for x, _ in puntos]
    ys = [y for _, y in puntos]
    n = len(xs)
    xbar, ybar = sum(xs) / n, sum(ys) / n
    sxx = sum((x - xbar) ** 2 for x in xs)
    syy = sum((y - ybar) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - xbar) * (y - ybar) for x, y in zip(xs, ys))
    b = sxy / sxx
    a = ybar - b * xbar
    r2 = (sxy**2) / (sxx * syy)
    return a, b, r2


def ajustar_curva(puntos: list[tuple[float, float]]) -> Optional[Ajuste]:
    """Same fit rounded to 4 decimals."""
    ajuste = ajuste_logaritmico(puntos)
    if ajuste is None:
        return None
    a, b, r2 = ajuste
    return round(a, 4), round(b, 4), round(r2, 4)
