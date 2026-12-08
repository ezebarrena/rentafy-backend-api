"""Peso repo (caución) rates by term."""

import re
from datetime import date

import requests
from sqlalchemy.orm import Session

from .models_financiera import Caucion

RAVA_URL = "https://www.rava.com/perfil/CAUCION%20{plazo}D"
PLAZOS_REALES = [1, 7, 14, 30]
PLAZOS_CALCULADOS = [21, 60]

_PRECIO_RE = re.compile(r'<div class="p2-price">\s*([\d.,]+)\s*</div>')


def _obtener_tasa_rava(plazo_dias: int) -> float | None:
    """Rate for a term from Rava, or None if not quoted."""
    try:
        respuesta = requests.get(
            RAVA_URL.format(plazo=plazo_dias),
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if respuesta.status_code != 200:
            return None
        match = _PRECIO_RE.search(respuesta.text)
        if match is None:
            return None
        return float(match.group(1).replace(".", "").replace(",", "."))
    except requests.RequestException:
        return None


def _interpolar_lineal(plazos_reales: dict[int, float], plazo_objetivo: int) -> float | None:
    """Linear interpolation or extrapolation between quoted terms."""
    dias = sorted(plazos_reales)
    if len(dias) < 2:
        return None

    if plazo_objetivo >= dias[-1]:
        x0, x1 = dias[-2], dias[-1]
    elif plazo_objetivo <= dias[0]:
        x0, x1 = dias[0], dias[1]
    else:
        x0 = max(d for d in dias if d <= plazo_objetivo)
        x1 = min(d for d in dias if d >= plazo_objetivo)
        if x0 == x1:
            return plazos_reales[x0]

    y0, y1 = plazos_reales[x0], plazos_reales[x1]
    pendiente = (y1 - y0) / (x1 - x0)
    return round(y0 + pendiente * (plazo_objetivo - x0), 2)


def importar_cauciones(db: Session) -> dict:
    """Daily import of repo rates; idempotent."""
    hoy = date.today()
    tasas_reales: dict[int, float] = {}
    for plazo in PLAZOS_REALES:
        tasa = _obtener_tasa_rava(plazo)
        if tasa is not None:
            tasas_reales[plazo] = tasa

    filas_existentes = {fila.plazo_dias: fila for fila in db.query(Caucion).filter(Caucion.fecha == hoy).all()}

    def _guardar(plazo: int, tna: float, estimado: bool) -> None:
        fila = filas_existentes.get(plazo)
        if fila is None:
            fila = Caucion(fecha=hoy, plazo_dias=plazo)
            db.add(fila)
        fila.tna = tna
        fila.estimado = estimado

    for plazo, tasa in tasas_reales.items():
        _guardar(plazo, tasa, estimado=False)

    calculados = 0
    for plazo in PLAZOS_CALCULADOS:
        tasa = _interpolar_lineal(tasas_reales, plazo)
        if tasa is None:
            continue
        _guardar(plazo, tasa, estimado=True)
        calculados += 1

    db.commit()
    return {
        "fecha": hoy.isoformat(),
        "plazosReales": sorted(tasas_reales.keys()),
        "plazosCalculados": calculados,
        "guardados": len(tasas_reales) + calculados,
    }
