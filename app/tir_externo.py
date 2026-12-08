"""Fills yields missing from the main source using external sites."""

import json
import logging
import re
import time
from datetime import date, timedelta

import requests
from sqlalchemy.orm import Session

from .models_financiera import Cotizacion, Instrumento

logger = logging.getLogger("rentafy.tir_externo")

BONISTAS_URL = "https://bonistas.com/bono-cotizacion-rendimiento-precio-hoy/{ticker}"
_NEXT_DATA_RE = re.compile(r'__NEXT_DATA__" type="application/json">(.*?)</script>')


def _obtener_tir_bonistas(ticker: str) -> float | None:
    """Reads the yield from bonistas.com."""
    try:
        respuesta = requests.get(
            BONISTAS_URL.format(ticker=ticker),
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
            allow_redirects=False,
        )
        if respuesta.status_code != 200:
            return None

        match = _NEXT_DATA_RE.search(respuesta.text)
        if match is None:
            return None

        bono = json.loads(match.group(1))["props"]["pageProps"]["bondData"]["bond"]
        tir_fraccion = bono.get("tir_t0")
        if tir_fraccion is None:
            tir_fraccion = bono.get("tir")
        if tir_fraccion is None:
            return None

        return round(float(tir_fraccion) * 100, 2)
    except (requests.RequestException, KeyError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("bonistas.com: no se pudo obtener TIR de %s (%s)", ticker, exc)
        return None


FUENTES = [_obtener_tir_bonistas]


INTENTOS_POR_TICKER = 2
ESPERA_ENTRE_INTENTOS_SEG = 1.0
DIAS_ARRASTRE_TIR = 7


def obtener_tir_externo(ticker: str) -> float | None:
    """Tries each external source with retries."""
    for intento in range(INTENTOS_POR_TICKER):
        for fuente in FUENTES:
            tir = fuente(ticker)
            if tir is not None:
                return tir
        if intento < INTENTOS_POR_TICKER - 1:
            time.sleep(ESPERA_ENTRE_INTENTOS_SEG)
    return None


def _ultima_tir_conocida(db: Session, tickers: list[str], hoy: date) -> dict[str, float]:
    """Last known yield of each ticker."""
    if not tickers:
        return {}
    filas = (
        db.query(Cotizacion.instrumento_ticker, Cotizacion.tir)
        .filter(
            Cotizacion.instrumento_ticker.in_(tickers),
            Cotizacion.tir.is_not(None),
            Cotizacion.fecha < hoy,
            Cotizacion.fecha >= hoy - timedelta(days=DIAS_ARRASTRE_TIR),
        )
        .order_by(Cotizacion.fecha.asc())
        .all()
    )
    return {ticker: tir for ticker, tir in filas}


def completar_tir_faltante(db: Session) -> dict:
    """Fills today's quotes that lack a yield."""
    hoy = date.today()
    filas = (
        db.query(Cotizacion)
        .join(Instrumento, Instrumento.ticker == Cotizacion.instrumento_ticker)
        .filter(Cotizacion.fecha == hoy, Cotizacion.tir.is_(None), Instrumento.activo.is_(True))
        .all()
    )

    completados = 0
    sin_tir = []
    for fila in filas:
        tir = obtener_tir_externo(fila.instrumento_ticker)
        if tir is not None:
            fila.tir = tir
            completados += 1
        else:
            sin_tir.append(fila)

    arrastrados = 0
    ultimas = _ultima_tir_conocida(db, [f.instrumento_ticker for f in sin_tir], hoy)
    for fila in sin_tir:
        tir = ultimas.get(fila.instrumento_ticker)
        if tir is not None:
            fila.tir = tir
            arrastrados += 1
            logger.info("TIR de %s: la fuente no respondió, se arrastra la última conocida (%s%%)", fila.instrumento_ticker, tir)

    db.commit()
    return {
        "procesados": len(filas),
        "completados": completados,
        "arrastrados": arrastrados,
        "sinFuente": len(filas) - completados - arrastrados,
    }
