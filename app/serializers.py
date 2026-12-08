"""Builds instrument responses from database rows."""

from datetime import date, timedelta

from sqlalchemy import desc, func
from sqlalchemy.orm import Session, object_session

from .models_financiera import Cotizacion, Instrumento, Scoring
from .schemas import (
    FactoresScore,
    FlujoFondo,
    InstrumentoListItem,
    InstrumentoOut,
    LecturaPerfil,
    NivelRiesgo,
    PerfilInversor,
    PesosPerfil,
    PlazoInversion,
    VariacionPeriodo,
)
from .cache_ttl import CacheTTL
from .lectura_perfil import armar_lectura, armar_retorno_esperado, dias_sin_cotizar, restricciones_operativas
from .resumen_texto import resumen_completo, resumen_corto
from .scoring import ajuste_para, condicion_scoring_real, es_scoring_real, score_base, score_de_fila

DIAS_VARIACION_PERIODO = (7, 14, 30, 90, 180, 365)


def _variaciones_periodo(
    cotizaciones: list[Cotizacion], precio_actual: float, hoy: date
) -> list[VariacionPeriodo]:
    """Price change for each window."""
    resultado = []
    for dias in DIAS_VARIACION_PERIODO:
        objetivo = hoy - timedelta(days=dias)
        candidatas = [c for c in cotizaciones if c.fecha <= objetivo]
        fila = max(candidatas, key=lambda c: c.fecha) if candidatas else None
        if fila is None or fila.precio == 0:
            resultado.append(VariacionPeriodo(dias=dias))
        else:
            variacion = round((precio_actual - fila.precio) / fila.precio * 100, 2)
            resultado.append(VariacionPeriodo(dias=dias, variacion=variacion, fechaReferencia=fila.fecha))
    return resultado

RIESGO_BUCKET_BAJO_MINIMO = 66.0
RIESGO_BUCKET_MEDIO_MINIMO = 33.0


def _riesgo_bucket(riesgo_score: float) -> NivelRiesgo:
    if riesgo_score >= RIESGO_BUCKET_BAJO_MINIMO:
        return "Bajo"
    if riesgo_score >= RIESGO_BUCKET_MEDIO_MINIMO:
        return "Medio"
    return "Alto"


def _ultima_cotizacion(instrumento: Instrumento):
    if not instrumento.cotizaciones:
        return None
    return max(instrumento.cotizaciones, key=lambda c: c.fecha)


def _ultimo_scoring(instrumento: Instrumento):
    reales = [s for s in instrumento.scores if es_scoring_real(s)]
    if not reales:
        return None
    return max(reales, key=lambda s: s.fecha_calculo)


def ultimas_cotizaciones(db: Session, tickers: list[str]) -> dict[str, Cotizacion]:
    """Latest quote of each ticker in one query."""
    if not tickers:
        return {}
    filas = (
        db.query(Cotizacion)
        .filter(Cotizacion.instrumento_ticker.in_(tickers))
        .order_by(Cotizacion.instrumento_ticker, desc(Cotizacion.fecha))
        .distinct(Cotizacion.instrumento_ticker)
        .all()
    )
    return {c.instrumento_ticker: c for c in filas}


def ultimos_scoring(db: Session, tickers: list[str]) -> dict[str, Scoring]:
    """Latest scoring of each ticker in one query."""
    if not tickers:
        return {}
    filas = (
        db.query(Scoring)
        .filter(Scoring.instrumento_ticker.in_(tickers), condicion_scoring_real())
        .order_by(Scoring.instrumento_ticker, desc(Scoring.fecha_calculo))
        .distinct(Scoring.instrumento_ticker)
        .all()
    )
    return {s.instrumento_ticker: s for s in filas}


def _score(
    sc,
    perfil: PerfilInversor,
    plazo: PlazoInversion = "mediano",
    pesos_base: dict[PerfilInversor, PesosPerfil] | None = None,
    instrumento: Instrumento | None = None,
) -> float | None:
    if sc is None:
        return None
    return score_de_fila(sc, instrumento, perfil, plazo, pesos_base)


_ULTIMA_RUEDA = CacheTTL(1800)


def _ultima_rueda(db: Session) -> date | None:
    """Latest date with quotes, cached."""
    return _ULTIMA_RUEDA.obtener_o_calcular(lambda: db.query(func.max(Cotizacion.fecha)).scalar())


def _lectura_perfil(
    sc,
    instrumento: Instrumento,
    perfil: PerfilInversor,
    plazo: PlazoInversion,
    pesos_base: dict[PerfilInversor, PesosPerfil] | None,
    cot: Cotizacion,
    tir_nominal_estimada: float | None,
) -> LecturaPerfil | None:
    """Verdict and text for a profile and horizon."""
    if sc is None:
        return None
    base = score_base(sc.rendimiento, sc.riesgo, sc.liquidez, sc.estabilidad, perfil, plazo, pesos_base)
    if base is None:
        return None
    ajuste = ajuste_para(instrumento, sc.fecha_calculo, perfil, plazo, sc.riesgo)
    factores = {"rendimiento": sc.rendimiento, "riesgo": sc.riesgo, "liquidez": sc.liquidez, "estabilidad": sc.estabilidad}
    anios = (instrumento.vencimiento - sc.fecha_calculo).days / 365.0
    retorno = armar_retorno_esperado(cot.tir, tir_nominal_estimada, instrumento.subtipo, cot.duration, anios, instrumento.moneda, plazo)
    antiguedad = dias_sin_cotizar(sc.fecha_calculo, cot.fecha, _ultima_rueda(object_session(instrumento)))
    restricciones = restricciones_operativas(instrumento.liquidez, bool(cot.precio_stale), antiguedad)
    return armar_lectura(base, ajuste, factores, perfil, plazo, retorno, restricciones)


VENTANA_NUEVO_DIAS = 14
_NUEVOS = CacheTTL(1800)


def tickers_nuevos(db: Session) -> frozenset[str]:
    """Recently listed tickers, cached."""

    def calcular() -> frozenset[str]:
        filas = db.query(Cotizacion.instrumento_ticker, func.min(Cotizacion.fecha)).group_by(Cotizacion.instrumento_ticker).all()
        hoy = date.today()
        if not filas or min(f for _, f in filas) > hoy - timedelta(days=2 * VENTANA_NUEVO_DIAS):
            return frozenset()
        corte = hoy - timedelta(days=VENTANA_NUEVO_DIAS)
        return frozenset(t for t, f in filas if f >= corte)

    return _NUEVOS.obtener_o_calcular(calcular)


def to_list_item(
    instrumento: Instrumento,
    perfil: PerfilInversor,
    plazo: PlazoInversion = "mediano",
    cot: Cotizacion | None = None,
    sc: Scoring | None = None,
    pesos_base: dict[PerfilInversor, PesosPerfil] | None = None,
    nuevos: frozenset[str] = frozenset(),
) -> InstrumentoListItem | None:
    """Builds a list item, reusing preloaded rows."""
    if cot is None:
        cot = _ultima_cotizacion(instrumento)
    if cot is None:
        return None
    if sc is None:
        sc = _ultimo_scoring(instrumento)
    return InstrumentoListItem(
        ticker=instrumento.ticker,
        nombre=instrumento.nombre,
        tipo=instrumento.tipo,
        subtipo=instrumento.subtipo,
        moneda=instrumento.moneda,
        emisor=instrumento.emisor,
        vencimiento=instrumento.vencimiento,
        precio=cot.precio,
        variacion=cot.variacion,
        volumen=cot.volumen,
        tir=cot.tir,
        tirSufijo=cot.tir_sufijo,
        riesgo=_riesgo_bucket(sc.riesgo) if sc is not None else instrumento.riesgo,
        liquidez=instrumento.liquidez,
        resumen=resumen_corto(instrumento.resumen),
        score=_score(sc, perfil, plazo, pesos_base, instrumento),
        nuevo=instrumento.ticker in nuevos,
    )


def _tir_nominal_estimada(instrumento: Instrumento, tir: float | None, rem_inflacion_12m: float | None) -> float | None:
    """Estimated nominal yield of CER bonds."""
    if instrumento.subtipo != "BONCER" or tir is None or rem_inflacion_12m is None:
        return None
    return round((1 + tir / 100) * (1 + rem_inflacion_12m / 100) * 100 - 100, 2)


def to_detail(
    instrumento: Instrumento,
    perfil: PerfilInversor,
    plazo: PlazoInversion = "mediano",
    rem_inflacion_12m: float | None = None,
    pesos_base: dict[PerfilInversor, PesosPerfil] | None = None,
) -> InstrumentoOut | None:
    cot = _ultima_cotizacion(instrumento)
    if cot is None:
        return None
    sc = _ultimo_scoring(instrumento)
    tir_nominal = _tir_nominal_estimada(instrumento, cot.tir, rem_inflacion_12m)
    return InstrumentoOut(
        ticker=instrumento.ticker,
        nombre=instrumento.nombre,
        tipo=instrumento.tipo,
        subtipo=instrumento.subtipo,
        moneda=instrumento.moneda,
        emisor=instrumento.emisor,
        legislacion=instrumento.legislacion,
        parLegislacion=instrumento.par_legislacion,
        vencimiento=instrumento.vencimiento,
        precio=cot.precio,
        variacion=cot.variacion,
        volumen=cot.volumen,
        operaciones=cot.operaciones,
        tir=cot.tir,
        tirSufijo=cot.tir_sufijo,
        tirNominalEstimada=tir_nominal,
        tna=cot.tna,
        duration=cot.duration,
        plazoResidual=cot.plazo_residual,
        paridad=cot.paridad,
        riesgo=_riesgo_bucket(sc.riesgo) if sc is not None else instrumento.riesgo,
        liquidez=instrumento.liquidez,
        precioStale=cot.precio_stale,
        fechaCotizacion=cot.fecha,
        factores=(
            FactoresScore(
                rendimiento=sc.rendimiento,
                riesgo=sc.riesgo,
                liquidez=sc.liquidez,
                estabilidad=sc.estabilidad,
                rendimientoDetalle=sc.rendimiento_detalle,
                riesgoDetalle=sc.riesgo_detalle,
                liquidezDetalle=sc.liquidez_detalle,
                estabilidadDetalle=sc.estabilidad_detalle,
                fechaCalculo=sc.fecha_calculo,
                modeloId=sc.modelo_id,
            )
            if sc is not None
            else None
        ),
        flujos=[FlujoFondo(fecha=f.fecha, tipo=f.tipo, importe=f.importe) for f in instrumento.flujos],
        resumen=resumen_corto(instrumento.resumen),
        resumenCompleto=resumen_completo(instrumento.resumen),
        score=_score(sc, perfil, plazo, pesos_base, instrumento),
        lecturaPerfil=_lectura_perfil(sc, instrumento, perfil, plazo, pesos_base, cot, tir_nominal),
        variacionesPeriodo=_variaciones_periodo(instrumento.cotizaciones, cot.precio, date.today()),
    )
