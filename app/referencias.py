"""Benchmark series: UVA inflation, MEP dollar and term deposit rate."""

import logging
from datetime import date, timedelta

import requests
from sqlalchemy.orm import Session

from .models_financiera import SerieReferencia

logger = logging.getLogger("rentafy.referencias")

BASE = "https://api.argentinadatos.com/v1"
FUENTES = {
    "uva": ("/finanzas/indices/uva", "valor"),
    "mep": ("/cotizaciones/dolares/bolsa", "venta"),
    "tasa_pf": ("/finanzas/tasas/depositos30Dias", "valor"),
}
DIAS_HISTORIA = 500
TIMEOUT_SEGUNDOS = 25


def _descargar(nombre: str) -> list[tuple[date, float]]:
    ruta, campo = FUENTES[nombre]
    respuesta = requests.get(BASE + ruta, timeout=TIMEOUT_SEGUNDOS)
    respuesta.raise_for_status()
    desde = date.today() - timedelta(days=DIAS_HISTORIA)
    filas = []
    for fila in respuesta.json():
        try:
            f = date.fromisoformat(fila["fecha"])
            v = float(fila[campo])
        except (KeyError, TypeError, ValueError):
            continue
        if f >= desde and v > 0:
            filas.append((f, v))
    return sorted(filas)


def actualizar(db: Session) -> dict[str, int]:
    """Downloads and stores new benchmark values; idempotent."""
    nuevas: dict[str, int] = {}
    for nombre in FUENTES:
        try:
            filas = _descargar(nombre)
        except Exception as exc:  # noqa: BLE001 — se registra y se sigue con las demás
            logger.warning("No se pudo descargar la serie «%s»: %s", nombre, exc)
            nuevas[nombre] = 0
            continue
        existentes = {f for (f,) in db.query(SerieReferencia.fecha).filter(SerieReferencia.nombre == nombre)}
        a_guardar = [SerieReferencia(nombre=nombre, fecha=f, valor=v) for f, v in filas if f not in existentes]
        db.add_all(a_guardar)
        db.commit()
        nuevas[nombre] = len(a_guardar)
    db.query(SerieReferencia).filter(SerieReferencia.fecha < date.today() - timedelta(days=DIAS_HISTORIA)).delete()
    db.commit()
    return nuevas


def asegurar(db: Session) -> None:
    """Downloads the series on first use."""
    if db.query(SerieReferencia).first() is None:
        actualizar(db)


def cargar(db: Session, nombre: str, desde: date) -> list[tuple[date, float]]:
    """Loads a series sorted by date."""
    filas = (
        db.query(SerieReferencia.fecha, SerieReferencia.valor)
        .filter(SerieReferencia.nombre == nombre, SerieReferencia.fecha >= desde - timedelta(days=10))
        .order_by(SerieReferencia.fecha)
        .all()
    )
    return [(f, v) for f, v in filas]


def valor_en(serie: list[tuple[date, float]], fecha: date) -> float | None:
    """Latest value on or before a date."""
    vigente = None
    for f, v in serie:
        if f > fecha:
            break
        vigente = v
    return vigente


def variacion(serie: list[tuple[date, float]], inicio: date, fin: date) -> float | None:
    """Percentage change between two dates."""
    a, b = valor_en(serie, inicio), valor_en(serie, fin)
    if a is None or b is None or a <= 0:
        return None
    return b / a - 1


def rendimiento_plazo_fijo(serie_tna: list[tuple[date, float]], inicio: date, fin: date) -> float | None:
    """Simple-interest return of a term deposit."""
    dias = (fin - inicio).days
    tramo = [v for f, v in serie_tna if inicio - timedelta(days=10) <= f <= fin]
    if dias <= 0 or not tramo:
        return None
    return (sum(tramo) / len(tramo)) / 100.0 * dias / 365.0
