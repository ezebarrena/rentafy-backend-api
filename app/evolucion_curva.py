"""Yield curve evolution of a group over time."""

import math
from datetime import date, timedelta
from typing import Optional

from .regresion_curva import ajuste_logaritmico

DURATION_MINIMA = 0.15
MINIMO_PUNTOS = 3
UMBRAL_FORMA_PP = 0.25
TOLERANCIA_DIAS = 5
COMPARACIONES = (("1 semana", 7), ("1 mes", 30))


def ajustar(puntos: list[tuple[float, float]]) -> Optional[tuple[float, float, float]]:
    """Fits yield = a + b·ln(duration); returns (a, b, r²) or None."""
    validos = [(d, t) for d, t in puntos if d >= DURATION_MINIMA]
    if len(validos) < MINIMO_PUNTOS:
        return None
    return ajuste_logaritmico(validos)


def fecha_de_comparacion(fechas: list[date], hoy: date, dias: int) -> Optional[date]:
    """Closest earlier session to compare against."""
    objetivo = hoy - timedelta(days=dias)
    candidatas = [f for f in fechas if objetivo - timedelta(days=TOLERANCIA_DIAS) <= f <= objetivo]
    return max(candidatas) if candidatas else None


def _percentil(valores: list[float], p: float) -> float:
    v = sorted(valores)
    i = (len(v) - 1) * p
    lo, hi = math.floor(i), math.ceil(i)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


def _lectura(delta_pendiente: float) -> str:
    if delta_pendiente > UMBRAL_FORMA_PP:
        return "empinó"
    if delta_pendiente < -UMBRAL_FORMA_PP:
        return "aplanó"
    return "sin cambios"


def evolucion_de_grupo(por_fecha: dict[date, list[tuple[float, float]]], hoy: date, fechas_disponibles: list[date]) -> Optional[dict]:
    """Today's and past curves of a group."""
    ajuste_hoy = ajustar(por_fecha.get(hoy, []))
    if ajuste_hoy is None:
        return None
    durations = [d for d, _ in por_fecha[hoy] if d >= DURATION_MINIMA]
    corto, largo = _percentil(durations, 0.2), _percentil(durations, 0.8)
    if largo <= corto:
        return None
    d_min, d_max = min(durations), max(durations)

    def describir(etiqueta: str, fecha: date, ajuste: tuple[float, float, float], n: int) -> dict:
        a, b, r2 = ajuste
        f = lambda d: a + b * math.log(d)  # noqa: E731
        muestras = [d_min * (d_max / d_min) ** (i / 24) for i in range(25)]
        return {
            "etiqueta": etiqueta,
            "fecha": fecha.isoformat(),
            "n": n,
            "r2": round(r2, 3),
            "tirCorto": round(f(corto), 2),
            "tirLargo": round(f(largo), 2),
            "pendiente": round(f(largo) - f(corto), 2),
            "curva": [{"duration": round(d, 3), "tir": round(f(d), 2)} for d in muestras],
        }

    curvas = [describir("Hoy", hoy, ajuste_hoy, len(por_fecha[hoy]))]
    comparaciones = []
    for nombre, dias in COMPARACIONES:
        fecha = fecha_de_comparacion(fechas_disponibles, hoy, dias)
        ajuste = ajustar(por_fecha.get(fecha, [])) if fecha else None
        if fecha is None or ajuste is None:
            continue
        previa = describir(f"Hace {nombre}", fecha, ajuste, len(por_fecha[fecha]))
        curvas.append(previa)
        delta_pend = curvas[0]["pendiente"] - previa["pendiente"]
        nivel_hoy = (curvas[0]["tirCorto"] + curvas[0]["tirLargo"]) / 2
        nivel_previo = (previa["tirCorto"] + previa["tirLargo"]) / 2
        comparaciones.append(
            {
                "contra": previa["etiqueta"],
                "fecha": previa["fecha"],
                "cambioPendiente": round(delta_pend, 2),
                "cambioNivel": round(nivel_hoy - nivel_previo, 2),
                "cambioCorto": round(curvas[0]["tirCorto"] - previa["tirCorto"], 2),
                "cambioLargo": round(curvas[0]["tirLargo"] - previa["tirLargo"], 2),
                "lectura": _lectura(delta_pend),
            }
        )
    return {"durationCorta": round(corto, 2), "durationLarga": round(largo, 2), "curvas": curvas, "comparaciones": comparaciones}
