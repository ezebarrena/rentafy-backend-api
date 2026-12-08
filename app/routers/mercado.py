"""Market data import and indicator endpoints."""

import logging
import threading
import time
from datetime import date, datetime

import requests
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..calificaciones import importar_calificaciones
from ..cauciones import importar_cauciones
from ..deps import get_db_financiera
from ..financial_utils import REM_INFLACION_12M_URL, obtener_indicador_mercado
from ..ingest import importar as importar_compararfondos
from ..models_financiera import Cotizacion
from ..schemas import IndicadorMercado
from ..tir_externo import completar_tir_faltante

router = APIRouter(prefix="/mercado", tags=["mercado"])

ARGENTINADATOS_INFLACION_URL = "https://api.argentinadatos.com/v1/finanzas/indices/inflacion"

_MESES_ES = [
    "ene.", "feb.", "mar.", "abr.", "may.", "jun.",
    "jul.", "ago.", "sep.", "oct.", "nov.", "dic.",
]


logger = logging.getLogger("rentafy.mercado")

TTL_FUENTE_MENSUAL_SEG = 3600
_cache_fuentes: dict[str, tuple[float, dict]] = {}
_lock_fuentes = threading.Lock()


def _con_cache_de_fuente(nombre: str):
    def decorador(funcion):
        def envuelta() -> dict:
            ahora = time.monotonic()
            with _lock_fuentes:
                guardado = _cache_fuentes.get(nombre)
            if guardado is not None and ahora - guardado[0] < TTL_FUENTE_MENSUAL_SEG:
                return guardado[1]
            try:
                dato = funcion()
            except requests.RequestException:
                if guardado is not None:
                    logger.warning("Fuente %s no disponible: se usa el último valor guardado (de hace %.0f min)", nombre, (ahora - guardado[0]) / 60)
                    return guardado[1]
                raise
            with _lock_fuentes:
                _cache_fuentes[nombre] = (ahora, dato)
            return dato

        envuelta.__name__, envuelta.__doc__ = funcion.__name__, funcion.__doc__
        envuelta.limpiar_cache = lambda: _cache_fuentes.pop(nombre, None)
        return envuelta

    return decorador


@_con_cache_de_fuente("inflacion_mensual")
def _inflacion_mensual() -> dict:
    """Latest published monthly CPI."""
    response = requests.get(ARGENTINADATOS_INFLACION_URL, timeout=5)
    response.raise_for_status()
    filas = response.json()

    ultimo, anterior = filas[-1], (filas[-2] if len(filas) > 1 else None)
    fecha = datetime.strptime(ultimo["fecha"], "%Y-%m-%d")
    mes_label = f"{_MESES_ES[fecha.month - 1]} {fecha.year}"

    detalle = None
    if anterior is not None:
        delta = ultimo["valor"] - anterior["valor"]
        tendencia = "positiva" if delta < 0 else ("negativa" if delta > 0 else "neutral")
        fecha_anterior = datetime.strptime(anterior["fecha"], "%Y-%m-%d")
        mes_anterior_label = f"{_MESES_ES[fecha_anterior.month - 1]} {fecha_anterior.year}"
        valor_anterior = f"{anterior['valor']:.1f}".replace(".", ",")
        detalle = f"vs. {valor_anterior}% ({mes_anterior_label})"
    else:
        tendencia = "neutral"

    return {"valor": ultimo["valor"], "mes_label": mes_label, "tendencia": tendencia, "detalle": detalle}


@_con_cache_de_fuente("rem_inflacion")
def _rem_inflacion_esperada() -> dict:
    """Expected 12-month inflation (REM)."""
    response = requests.get(REM_INFLACION_12M_URL, timeout=10)
    response.raise_for_status()
    detalle = response.json()["results"][0]["detalle"]
    ultimo, anterior = detalle[0], (detalle[1] if len(detalle) > 1 else None)
    fecha = datetime.strptime(ultimo["fecha"], "%Y-%m-%d")
    mes_label = f"{_MESES_ES[fecha.month - 1]} {fecha.year}"

    detalle_txt, tendencia = None, "neutral"
    if anterior is not None:
        delta = ultimo["valor"] - anterior["valor"]
        tendencia = "positiva" if delta < 0 else ("negativa" if delta > 0 else "neutral")
        fecha_anterior = datetime.strptime(anterior["fecha"], "%Y-%m-%d")
        mes_anterior_label = f"{_MESES_ES[fecha_anterior.month - 1]} {fecha_anterior.year}"
        valor_anterior = f"{anterior['valor']:.1f}".replace(".", ",")
        detalle_txt = f"vs. {valor_anterior}% ({mes_anterior_label})"

    return {"valor": ultimo["valor"], "mes_label": mes_label, "tendencia": tendencia, "detalle": detalle_txt}


@router.post("/importar/compararfondos")
def importar_bonos_compararfondos(db: Session = Depends(get_db_financiera)):
    """Triggers the live import from compararfondos.com.ar."""
    try:
        return importar_compararfondos(db)
    except requests.RequestException as exc:
        raise HTTPException(502, f"Fuente externa (compararfondos.com.ar) no disponible: {exc}") from exc


@router.post("/completar-tir")
def completar_tir(db: Session = Depends(get_db_financiera)):
    """Manually fills missing yields."""
    return completar_tir_faltante(db)


@router.post("/importar/cauciones")
def importar_cauciones_endpoint(db: Session = Depends(get_db_financiera)):
    """Manually updates repo rates."""
    return importar_cauciones(db)


@router.post("/importar/calificaciones")
def importar_calificaciones_endpoint(db: Session = Depends(get_db_financiera)):
    """Loads the curated credit ratings."""
    return importar_calificaciones(db)


@router.get("/cierre")
def fecha_de_cierre(db: Session = Depends(get_db_financiera)) -> dict[str, date | None]:
    """Date of the latest session with quotes."""
    return {"fecha": db.query(func.max(Cotizacion.fecha)).scalar()}


@router.get("/indicadores", response_model=list[IndicadorMercado])
def indicadores_mercado(db: Session = Depends(get_db_financiera)):
    """Dashboard market indicators."""

    indicadores = [
        IndicadorMercado(label="Inflación esperada 12 meses", valor="—", variacion="Sin datos", tendencia="neutral"),
        IndicadorMercado(label="Inflación mensual", valor="—", variacion="Sin datos", tendencia="neutral"),
        IndicadorMercado(label="Dólar CCL", valor="—", variacion="Sin datos", tendencia="neutral"),
        IndicadorMercado(label="Dólar MEP", valor="—", variacion="Sin datos", tendencia="neutral"),
        IndicadorMercado(label="Riesgo País", valor="—", variacion="Sin datos", tendencia="neutral"),
    ]

    try:
        inflacion = _inflacion_mensual()
        for ind in indicadores:
            if ind.label == "Inflación mensual":
                ind.valor = f"{inflacion['valor']:.1f}%".replace(".", ",")
                ind.variacion = inflacion["mes_label"]
                ind.tendencia = inflacion["tendencia"]
                ind.enVivo = True
                ind.detalle = inflacion["detalle"]
    except requests.RequestException:
        pass

    try:
        rem = _rem_inflacion_esperada()
        for ind in indicadores:
            if ind.label == "Inflación esperada 12 meses":
                ind.valor = f"{rem['valor']:.1f}%".replace(".", ",")
                ind.variacion = rem["mes_label"]
                ind.tendencia = rem["tendencia"]
                ind.enVivo = True
                ind.detalle = rem["detalle"]
    except requests.RequestException:
        pass

    for ind in indicadores:
        if ind.label in ("Dólar CCL", "Dólar MEP", "Riesgo País"):
            cache = obtener_indicador_mercado(db, ind.label)
            if cache is not None:
                ind.valor = cache.valor
                ind.variacion = cache.variacion
                ind.tendencia = cache.tendencia
                ind.enVivo = True
                ind.detalle = cache.detalle

    return indicadores
