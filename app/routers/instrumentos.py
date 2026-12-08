"""Instrument listing, search, filtering, sorting and detail endpoints."""

import math
import re
import statistics
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..financial_utils import NOMBRE_REM_INFLACION, obtener_rem_inflacion
from ..deps import get_db_financiera
from .. import referencias
from ..models_financiera import Caucion, Cotizacion, IndicadorMacro, Instrumento, Scoring
from ..schemas import (
    CurvaRendimiento,
    CurvaUnica,
    InstrumentoConsistente,
    InstrumentoEnAlza,
    InstrumentoListItem,
    InstrumentoOpcion,
    InstrumentoOut,
    PaginatedInstrumentos,
    PerfilInversor,
    PlazoInversion,
    PuntoCurva,
    PuntoCurvaUnica,
    ReferenciaCurvaUnica,
    PuntoHistorico,
    PuntoScore,
)
from ..regresion_curva import ajustar_curva
from ..scoring import condicion_scoring_real, pesos_vigentes, score_de_fila
from .mercado import _inflacion_mensual
from ..serializers import tickers_nuevos, to_detail, to_list_item, ultimas_cotizaciones, ultimos_scoring

DIAS_SCORING_HISTORICO = 20
DIAS_SCORING_HISTORICO_MAX = 500
CONSISTENCIA_DIAS = 10
CONSISTENCIA_MINIMO_DIAS = 5
CONSISTENCIA_TOP_N = 10
UMBRAL_R2_EN_ALZA = 0.7
CONSISTENCIA_SALTO_MAXIMO = 10
PENDIENTE_MINIMA_EN_ALZA = 0.5
CURVA_MINIMO_PUNTOS = 3
CURVA_DURATION_MINIMA = 0.15
CURVA_RESIDUO_MINIMO = 1.5
CURVA_BONOS_EXCLUIDOS = {"GD46"}


def _bono_excluido_de_curva(ticker: str) -> bool:
    return ticker in CURVA_BONOS_EXCLUIDOS or (ticker[-1:] in ("C", "D") and ticker[:-1] in CURVA_BONOS_EXCLUIDOS)

_CURVA_LABELS = {
    "ON": "Obligaciones Negociables",
    "LECAP": "LECAP",
    "BONCAP": "BONCAP",
}

_CURVA_ORDEN = ["Bonos USD", "BONCER", "Obligaciones Negociables", "Letras", "LECAP", "BONCAP"]


def _curva_label(tipo: str, subtipo: Optional[str], moneda: str) -> str:
    if tipo == "BONO":
        if subtipo == "BONCER":
            return "BONCER"
        if subtipo and subtipo.startswith("Bono "):
            return f"Bonos {subtipo[len('Bono '):]}"
        if subtipo:
            return f"Bonos {subtipo}"
        return f"Bonos {moneda}"
    return _CURVA_LABELS.get(tipo, f"{tipo} {moneda}")


def _curva_orden_key(label: str) -> tuple[int, str]:
    try:
        return (_CURVA_ORDEN.index(label), "")
    except ValueError:
        return (len(_CURVA_ORDEN), label)


_ALIAS_BOPREAL = re.compile(r"^BPO([A-D]\d)([CD])?$", re.IGNORECASE)


def _alias_de_busqueda(q: str) -> str:
    """Maps other platforms' Bopreal tickers to ours."""
    m = _ALIAS_BOPREAL.match(q.strip())
    return f"BP{m.group(1)}{m.group(2) or ''}".upper() if m else q


router = APIRouter(prefix="/instrumentos", tags=["instrumentos"])

SortKey = Literal[
    "ticker", "tipo", "moneda", "precio", "score", "tir", "vencimiento", "variacion", "riesgo", "liquidez", "volumen"
]

_RIESGO_ORDEN = {"Bajo": 0, "Medio": 1, "Alto": 2}
_LIQUIDEZ_ORDEN = {"Baja": 0, "Media": 1, "Alta": 2}

_DIAS_CORTO_MAXIMO = 365
_DIAS_MEDIANO_MAXIMO = 365 * 3


def _lista(valor: str) -> list[str]:
    """Splits a comma-separated filter value."""
    return [v.strip() for v in valor.split(",") if v.strip()]


@router.get("", response_model=PaginatedInstrumentos)
def listar_instrumentos(
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
    tipo: Optional[str] = None,
    subtipo: Optional[str] = None,
    familia: Optional[str] = Query(None, pattern="^[A-Za-z]{1,4}(,[A-Za-z]{1,4})*$", description="Familia de bono por las primeras letras del ticker (GD, AL, AO…): el mismo prefijo del ticker; varias separadas por coma"),
    moneda: Optional[str] = None,
    riesgo: Optional[str] = None,
    liquidez: Optional[str] = None,
    plazo_vencimiento: Optional[Literal["corto", "mediano", "largo"]] = None,
    excluir_vencidos: bool = Query(
        False,
        description=(
            "Saca los instrumentos ya vencidos (vencimiento < hoy), aunque el backend los "
            "mantenga activo=True durante el mes de gracia post-vencimiento (ver "
            "ingest.py:_marcar_vencidos_como_inactivos). Pensado para rankings/listados de "
            "'oportunidades' donde un bono vencido no tiene sentido recomendar — el Comparador "
            "y otros usos que sí quieren ver vencidos simplemente no mandan este parámetro."
        ),
    ),
    ocultar_ccl: bool = Query(
        False,
        description=(
            "Saca los instrumentos en dólares cuyo ticker termina en C (dólar cable / CCL, ej. AL30C): es la preferencia «Activos» del perfil. "
            "Los de dólar MEP (D) y los de pesos no se tocan."
        ),
    ),
    emisor: Optional[str] = None,
    tir_min: Optional[float] = None,
    tir_max: Optional[float] = None,
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    q: Optional[str] = Query(None, description="Búsqueda por ticker o nombre (RF-16)"),
    sort: SortKey = "ticker",
    direction: Literal["asc", "desc"] = "asc",
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=1, le=100),
):
    query = db.query(Instrumento).filter(Instrumento.activo.is_(True))
    if tipo and tipo != "TODOS":
        query = query.filter(Instrumento.tipo.in_(_lista(tipo)))
    if subtipo and subtipo != "TODOS":
        query = query.filter(Instrumento.subtipo.in_(_lista(subtipo)))
    if familia:
        query = query.filter(or_(*[Instrumento.ticker.like(f"{f.upper()}%") for f in _lista(familia)]))
    if moneda:
        query = query.filter(Instrumento.moneda == moneda)
    if liquidez and liquidez != "TODOS":
        query = query.filter(Instrumento.liquidez == liquidez)
    hoy = date.today()
    if excluir_vencidos:
        query = query.filter(Instrumento.vencimiento >= hoy)
    if ocultar_ccl:
        query = query.filter(~((Instrumento.moneda == "USD") & Instrumento.ticker.like("%C")))
    if plazo_vencimiento:
        corte_corto = hoy + timedelta(days=_DIAS_CORTO_MAXIMO)
        corte_mediano = hoy + timedelta(days=_DIAS_MEDIANO_MAXIMO)
        if plazo_vencimiento == "corto":
            query = query.filter(Instrumento.vencimiento <= corte_corto)
        elif plazo_vencimiento == "mediano":
            query = query.filter(Instrumento.vencimiento > corte_corto, Instrumento.vencimiento <= corte_mediano)
        else:
            query = query.filter(Instrumento.vencimiento > corte_mediano)
    if emisor and emisor != "TODOS":
        query = query.filter(Instrumento.emisor == emisor)
    if q:
        patron = f"%{_alias_de_busqueda(q)}%"
        query = query.filter(Instrumento.ticker.ilike(patron) | Instrumento.nombre.ilike(patron))
    instrumentos = query.all()

    tickers = [i.ticker for i in instrumentos]
    cotizaciones = ultimas_cotizaciones(db, tickers)
    scorings = ultimos_scoring(db, tickers)
    pesos_base = pesos_vigentes(db)
    nuevos = tickers_nuevos(db)
    items = [
        item
        for item in (
            to_list_item(i, perfil, plazo, cot=cotizaciones.get(i.ticker), sc=scorings.get(i.ticker), pesos_base=pesos_base, nuevos=nuevos)
            for i in instrumentos
        )
        if item is not None
    ]

    if riesgo and riesgo != "TODOS":
        items = [i for i in items if i.riesgo == riesgo]
    if tir_min is not None:
        items = [i for i in items if i.tir is not None and i.tir >= tir_min]
    if tir_max is not None:
        items = [i for i in items if i.tir is not None and i.tir <= tir_max]
    if score_min is not None:
        items = [i for i in items if i.score is not None and i.score >= score_min]
    if score_max is not None:
        items = [i for i in items if i.score is not None and i.score <= score_max]

    def sort_key(item):
        if sort == "tipo":
            return item.subtipo or item.tipo
        if sort == "moneda":
            return item.moneda
        if sort == "precio":
            return item.precio
        if sort == "score":
            return item.score if item.score is not None else float("-inf")
        if sort == "tir":
            return item.tir if item.tir is not None else float("-inf")
        if sort == "vencimiento":
            return item.vencimiento
        if sort == "variacion":
            return item.variacion
        if sort == "riesgo":
            return _RIESGO_ORDEN.get(item.riesgo, -1)
        if sort == "liquidez":
            return _LIQUIDEZ_ORDEN.get(item.liquidez, -1)
        if sort == "volumen":
            return item.volumen
        return item.ticker

    items.sort(key=sort_key, reverse=(direction == "desc"))

    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start : start + page_size]

    return PaginatedInstrumentos(items=page_items, total=total, page=page, pageSize=page_size)


@router.get("/emisores", response_model=list[str])
def emisores_disponibles(
    db: Session = Depends(get_db_financiera),
    tipo: Optional[str] = None,
    subtipo: Optional[str] = None,
    moneda: Optional[Literal["ARS", "USD"]] = None,
):
    """Distinct issuers for the current filters."""
    consulta = db.query(Instrumento.emisor).filter(Instrumento.activo.is_(True))
    if tipo:
        consulta = consulta.filter(Instrumento.tipo.in_(_lista(tipo)))
    if subtipo:
        consulta = consulta.filter(Instrumento.subtipo.in_(_lista(subtipo)))
    if moneda:
        consulta = consulta.filter(Instrumento.moneda == moneda)
    filas = consulta.distinct().order_by(Instrumento.emisor).all()
    return [fila[0] for fila in filas]


@router.get("/subtipos", response_model=list[str])
def subtipos_disponibles(db: Session = Depends(get_db_financiera), tipo: Optional[str] = None):
    """Distinct subtypes in the catalog."""
    query = db.query(Instrumento.subtipo).filter(Instrumento.activo.is_(True), Instrumento.subtipo.isnot(None))
    if tipo and tipo != "TODOS":
        query = query.filter(Instrumento.tipo.in_(_lista(tipo)))
    filas = query.distinct().order_by(Instrumento.subtipo).all()
    return [fila[0] for fila in filas]


@router.get("/opciones", response_model=list[InstrumentoOpcion])
def opciones_instrumentos(db: Session = Depends(get_db_financiera)):
    """Unpaginated catalog for selectors."""
    instrumentos = (
        db.query(Instrumento).filter(Instrumento.activo.is_(True)).order_by(Instrumento.ticker).all()
    )
    return [
        InstrumentoOpcion(
            ticker=i.ticker, nombre=i.nombre, tipo=i.tipo, subtipo=i.subtipo, moneda=i.moneda,
            vencimiento=i.vencimiento,
        )
        for i in instrumentos
    ]


def _construir_curvas(
    instrumentos: list[Instrumento], cotizaciones: dict[str, Cotizacion]
) -> dict[tuple[str, Optional[str], str], CurvaRendimiento]:
    """Groups instruments by type, subtype and currency and fits each curve."""
    grupos: dict[tuple[str, Optional[str], str], list[PuntoCurva]] = defaultdict(list)
    for inst in instrumentos:
        cot = cotizaciones.get(inst.ticker)
        if cot is None or cot.tir is None:
            continue
        duration = cot.duration if cot.duration is not None else cot.plazo_residual
        if duration is None:
            continue
        duration_redondeada = round(duration, 2)
        if duration_redondeada <= 0:
            continue
        clave = (inst.tipo, inst.subtipo, inst.moneda)
        grupos[clave].append(
            PuntoCurva(ticker=inst.ticker, nombre=inst.nombre, duration=duration_redondeada, tir=round(cot.tir, 2), variacion=cot.variacion)
        )

    resultado: dict[tuple[str, Optional[str], str], CurvaRendimiento] = {}
    for clave, todos in grupos.items():
        tipo, subtipo, moneda = clave
        if len(todos) < CURVA_MINIMO_PUNTOS:
            continue
        ajuste_previo = ajustar_curva([(p.duration, p.tir) for p in todos])
        if ajuste_previo is None:
            continue
        a0, b0, _ = ajuste_previo

        puntos, excluidos = [], []
        for p in todos:
            candidato = p.duration < CURVA_DURATION_MINIMA
            desvio = abs(p.tir - (a0 + b0 * math.log(p.duration)))
            if _bono_excluido_de_curva(p.ticker) or (candidato and desvio > CURVA_RESIDUO_MINIMO):
                excluidos.append(p)
            else:
                puntos.append(p)

        if len(puntos) < CURVA_MINIMO_PUNTOS:
            continue
        ajuste = ajustar_curva([(p.duration, p.tir) for p in puntos])
        if ajuste is None:
            continue
        a, b, r2 = ajuste
        puntos.sort(key=lambda p: p.duration)
        resultado[clave] = CurvaRendimiento(
            tipo=tipo, subtipo=subtipo, moneda=moneda,
            label=_curva_label(tipo, subtipo, moneda),
            puntos=puntos, a=a, b=b, r2=r2,
            excluidos=sorted(excluidos, key=lambda p: p.duration),
        )

    return resultado


def _curva_cauciones(db: Session) -> Optional[CurvaRendimiento]:
    """Repo rate vs. term curve on the latest date."""
    ultima_fecha = db.query(func.max(Caucion.fecha)).scalar()
    if ultima_fecha is None:
        return None
    cauciones = db.query(Caucion).filter(Caucion.fecha == ultima_fecha).order_by(Caucion.plazo_dias).all()
    if not cauciones:
        return None
    puntos = [
        PuntoCurva(
            ticker=f"CAUC{c.plazo_dias}D",
            nombre=f"Caución {c.plazo_dias}d{'e' if c.plazo_dias == 1 else 'ías'}",
            duration=c.plazo_dias / 365.0,
            tir=c.tna
        )
        for c in cauciones
    ]
    return CurvaRendimiento(
        tipo='CAUCION',
        subtipo=None,
        moneda='ARS',
        label='Cauciones',
        puntos=puntos,
        a=0.0,
        b=0.0,
        r2=0.0,
        excluidos=[]
    )


@router.get("/curvas", response_model=list[CurvaRendimiento])
def curvas_rendimiento(db: Session = Depends(get_db_financiera)):
    """Yield curves of peer groups with enough data."""
    instrumentos = db.query(Instrumento).filter(Instrumento.activo.is_(True), Instrumento.vencimiento >= date.today()).all()
    cotizaciones = ultimas_cotizaciones(db, [i.ticker for i in instrumentos])
    resultado = list(_construir_curvas(instrumentos, cotizaciones).values())
    curvas_letras = [c for c in resultado if c.tipo in ("LECAP", "BONCAP")]
    if len(curvas_letras) == 2:
        puntos = sorted((p for c in curvas_letras for p in c.puntos), key=lambda p: p.duration)
        ajuste = ajustar_curva([(p.duration, p.tir) for p in puntos])
        if ajuste is not None:
            a, b, r2 = ajuste
            resultado.append(CurvaRendimiento(
                tipo="LECAP", subtipo=None, moneda="ARS", label="Letras", puntos=puntos, a=a, b=b, r2=r2,
                excluidos=sorted((p for c in curvas_letras for p in c.excluidos), key=lambda p: p.duration),
            ))
    curva_cauciones = _curva_cauciones(db)
    if curva_cauciones:
        resultado.append(curva_cauciones)
    resultado.sort(key=lambda c: _curva_orden_key(c.label))
    return resultado


CURVA_UNICA_PLAZO_MIN_DIAS = 10
CURVA_UNICA_PLAZO_MAX_DIAS = {"ARS": 30 * 365, "USD": 30 * 365}
_FAMILIA_CURVA_UNICA: dict[tuple[str, Optional[str], str], tuple[str, str]] = {
    ("LECAP", None, "ARS"): ("fija", "nominal"),
    ("BONCAP", None, "ARS"): ("fija", "nominal"),
    ("BONO", "Bono ARS", "ARS"): ("fija", "nominal"),
    ("BONO", "BONCER", "ARS"): ("cer", "real"),
    ("BONO", "TAMAR", "ARS"): ("tamar", "nominal"),
    ("BONO", "DUAL", "ARS"): ("tamar", "nominal"),
    ("BONO", "Dólar Linked", "ARS"): ("dolar_linked", "usd"),
    ("BONO", "Bono USD", "USD"): ("soberano", "nominal"),
    ("ON", None, "USD"): ("on", "nominal"),
}


def _puntos_curva_unica(
    instrumentos: list[Instrumento], cotizaciones: dict[str, Cotizacion], moneda: str
) -> list[PuntoCurvaUnica]:
    plazo_max = CURVA_UNICA_PLAZO_MAX_DIAS[moneda]
    puntos = []
    for inst in instrumentos:
        clasificacion = _FAMILIA_CURVA_UNICA.get((inst.tipo, inst.subtipo, inst.moneda))
        cot = cotizaciones.get(inst.ticker)
        if inst.moneda != moneda or clasificacion is None or cot is None or cot.tir is None or cot.precio_stale:
            continue
        plazo = (inst.vencimiento - cot.fecha).days
        if not CURVA_UNICA_PLAZO_MIN_DIAS <= plazo <= plazo_max:
            continue
        familia, base = clasificacion
        puntos.append(
            PuntoCurvaUnica(
                ticker=inst.ticker,
                nombre=inst.nombre,
                familia=familia,
                subtipo=inst.subtipo,
                plazoDias=plazo,
                duration=round(cot.duration, 3) if cot.duration else None,
                tir=round(cot.tir, 2),
                baseTir=base,
            )
        )
    puntos.sort(key=lambda p: p.plazoDias)
    return puntos


def _referencias_curva_unica(db: Session) -> list[ReferenciaCurvaUnica]:
    """Term deposit rate used as peso reference."""
    refs: list[ReferenciaCurvaUnica] = []
    pf = referencias.cargar(db, "tasa_pf", date.today() - timedelta(days=15))
    if pf:
        refs.append(ReferenciaCurvaUnica(nombre="Plazo fijo 30 d", plazoDias=30, tna=round(pf[-1][1], 2)))
    return refs


_IPC_CACHE_SEG = 3600
_ipc_cache: dict = {"hasta": 0.0, "dato": None}


def _ultima_inflacion_mensual() -> Optional[dict]:
    """Latest monthly CPI, cached."""
    ahora = time.monotonic()
    if ahora >= _ipc_cache["hasta"]:
        try:
            _ipc_cache["dato"] = _inflacion_mensual()
            _ipc_cache["hasta"] = ahora + _IPC_CACHE_SEG
        except Exception:  # noqa: BLE001 — fuente externa: se sigue sin el dato, no se rompe la curva
            _ipc_cache["hasta"] = ahora + 300
    return _ipc_cache["dato"]


@router.get("/curva-unica", response_model=CurvaUnica)
def curva_unica(moneda: Literal["ARS", "USD"] = "ARS", db: Session = Depends(get_db_financiera)):
    """Data of the single peso or dollar curve."""
    instrumentos = db.query(Instrumento).filter(Instrumento.activo.is_(True), Instrumento.moneda == moneda).all()
    cotizaciones = ultimas_cotizaciones(db, [i.ticker for i in instrumentos])
    rem = db.query(IndicadorMacro).filter(IndicadorMacro.nombre == NOMBRE_REM_INFLACION).first()
    ipc = _ultima_inflacion_mensual() if moneda == "ARS" else None
    return CurvaUnica(
        instrumentos=_puntos_curva_unica(instrumentos, cotizaciones, moneda),
        referencias=_referencias_curva_unica(db) if moneda == "ARS" else [],
        plazoMinDias=CURVA_UNICA_PLAZO_MIN_DIAS,
        plazoMaxDias=CURVA_UNICA_PLAZO_MAX_DIAS[moneda],
        inflacionEsperadaAnual=rem.valor if rem else None,
        inflacionEsperadaFecha=rem.fecha if rem else None,
        inflacionMensualUltima=ipc["valor"] if ipc else None,
        inflacionMensualMes=ipc["mes_label"] if ipc else None,
    )


def _historial_scoring_reciente(db: Session, dias: int) -> dict[str, list]:
    """Recent scoring rows per instrument in one query."""
    rn = func.row_number().over(
        partition_by=Scoring.instrumento_ticker, order_by=Scoring.fecha_calculo.desc()
    ).label("rn")
    subq = (
        db.query(
            Scoring.instrumento_ticker,
            Scoring.fecha_calculo,
            Scoring.rendimiento,
            Scoring.riesgo,
            Scoring.liquidez,
            Scoring.estabilidad,
            rn,
        )
        .join(Instrumento, Instrumento.ticker == Scoring.instrumento_ticker)
        .filter(Instrumento.activo.is_(True), condicion_scoring_real())
        .subquery()
    )
    filas = (
        db.query(subq)
        .filter(subq.c.rn <= dias)
        .order_by(subq.c.instrumento_ticker, subq.c.fecha_calculo)
        .all()
    )

    por_ticker: dict[str, list] = defaultdict(list)
    for fila in filas:
        por_ticker[fila.instrumento_ticker].append(fila)
    return por_ticker


def _salto_maximo(scores: list[int]) -> float:
    """Largest change between consecutive sessions."""
    return max(abs(b - a) for a, b in zip(scores, scores[1:]))


def _pendiente_y_ajuste(scores: list[int]) -> tuple[float, float]:
    """Slope and fit of a linear regression over the scores."""
    n = len(scores)
    xs = range(n)
    x_prom = statistics.mean(xs)
    y_prom = statistics.mean(scores)
    numerador = sum((x - x_prom) * (y - y_prom) for x, y in zip(xs, scores))
    denominador = sum((x - x_prom) ** 2 for x in xs)
    pendiente = numerador / denominador if denominador else 0.0
    intercepto = y_prom - pendiente * x_prom
    ss_res = sum((y - (intercepto + pendiente * x)) ** 2 for x, y in zip(xs, scores))
    ss_tot = sum((y - y_prom) ** 2 for y in scores)
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    return pendiente, r2


@router.get("/consistentes", response_model=list[InstrumentoConsistente])
def instrumentos_consistentes(
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
):
    """Instruments with a high and stable Score."""
    por_ticker = _historial_scoring_reciente(db, CONSISTENCIA_DIAS)
    instrumentos = {
        i.ticker: i
        for i in db.query(Instrumento).filter(Instrumento.ticker.in_(por_ticker.keys())).all()
    }
    pesos_base = pesos_vigentes(db)

    candidatos: list[InstrumentoConsistente] = []
    for ticker, filas_ticker in por_ticker.items():
        if len(filas_ticker) < CONSISTENCIA_MINIMO_DIAS:
            continue
        instrumento = instrumentos.get(ticker)
        if instrumento is None:
            continue
        scores = [
            s
            for f in filas_ticker
            if (s := score_de_fila(f, instrumento, perfil, plazo, pesos_base))
            is not None
        ]
        if len(scores) < CONSISTENCIA_MINIMO_DIAS:
            continue
        if _salto_maximo(scores) > CONSISTENCIA_SALTO_MAXIMO:
            continue
        candidatos.append(
            InstrumentoConsistente(
                ticker=ticker,
                nombre=instrumento.nombre,
                tipo=instrumento.tipo,
                subtipo=instrumento.subtipo,
                scorePromedio=round(statistics.mean(scores), 1),
                desvio=round(statistics.pstdev(scores), 1),
                saltoMaximo=_salto_maximo(scores),
                scores=scores,
            )
        )

    candidatos.sort(key=lambda c: (-c.scorePromedio, c.saltoMaximo))
    return candidatos[:CONSISTENCIA_TOP_N]


@router.get("/en-alza", response_model=list[InstrumentoEnAlza])
def instrumentos_en_alza(
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
):
    """Instruments whose Score is rising."""
    por_ticker = _historial_scoring_reciente(db, CONSISTENCIA_DIAS)
    instrumentos = {
        i.ticker: i
        for i in db.query(Instrumento).filter(Instrumento.ticker.in_(por_ticker.keys())).all()
    }
    pesos_base = pesos_vigentes(db)

    candidatos: list[InstrumentoEnAlza] = []
    for ticker, filas_ticker in por_ticker.items():
        if len(filas_ticker) < CONSISTENCIA_MINIMO_DIAS:
            continue
        instrumento = instrumentos.get(ticker)
        if instrumento is None:
            continue
        scores = [
            s
            for f in filas_ticker
            if (s := score_de_fila(f, instrumento, perfil, plazo, pesos_base))
            is not None
        ]
        if len(scores) < CONSISTENCIA_MINIMO_DIAS:
            continue
        pendiente, r2 = _pendiente_y_ajuste(scores)
        if pendiente < PENDIENTE_MINIMA_EN_ALZA or r2 < UMBRAL_R2_EN_ALZA:
            continue
        candidatos.append(
            InstrumentoEnAlza(
                ticker=ticker,
                nombre=instrumento.nombre,
                tipo=instrumento.tipo,
                subtipo=instrumento.subtipo,
                pendiente=round(pendiente, 2),
                scores=scores,
            )
        )

    candidatos.sort(key=lambda c: c.pendiente, reverse=True)
    return candidatos[:CONSISTENCIA_TOP_N]


_PLAZO_LABEL = lambda dias: f"{dias} día" if dias == 1 else f"{dias} días"  # noqa: E731


@router.get("/cauciones", response_model=list[InstrumentoListItem])
def listar_cauciones(db: Session = Depends(get_db_financiera)):
    """Peso repos shaped as instrument list items."""
    ultima_fecha = db.query(func.max(Caucion.fecha)).scalar()
    if ultima_fecha is None:
        return []
    filas = db.query(Caucion).filter(Caucion.fecha == ultima_fecha).order_by(Caucion.plazo_dias).all()
    hoy = date.today()
    return [
        InstrumentoListItem(
            ticker=f"CAUC{fila.plazo_dias}D",
            nombre=f"Caución a {_PLAZO_LABEL(fila.plazo_dias)}" + (" (estimado)" if fila.estimado else ""),
            tipo="CAUCION",
            subtipo=None,
            moneda="ARS",
            emisor="BYMA",
            vencimiento=hoy + timedelta(days=fila.plazo_dias),
            precio=100.0,
            variacion=0.0,
            volumen=0,
            tir=fila.tna,
            tirSufijo=None,
            riesgo="Bajo",
            liquidez="Alta",
            resumen="Colocación garantizada por BYMA — sin fluctuación de precio de mercado como un bono.",
            score=None,
        )
        for fila in filas
    ]


@router.get("/{ticker}/curva", response_model=Optional[CurvaRendimiento])
def curva_instrumento(ticker: str, db: Session = Depends(get_db_financiera)):
    """Peer curve of one instrument."""
    instrumento = db.query(Instrumento).filter(Instrumento.ticker == ticker.upper()).first()
    if instrumento is None:
        raise HTTPException(404, f"No se encontró el instrumento «{ticker}»")
    pares = (
        db.query(Instrumento)
        .filter(
            Instrumento.activo.is_(True),
            Instrumento.tipo == instrumento.tipo,
            Instrumento.subtipo == instrumento.subtipo,
            Instrumento.moneda == instrumento.moneda,
        )
        .all()
    )
    cotizaciones = ultimas_cotizaciones(db, [i.ticker for i in pares])
    clave = (instrumento.tipo, instrumento.subtipo, instrumento.moneda)
    return _construir_curvas(pares, cotizaciones).get(clave)


@router.get("/{ticker}/historico", response_model=list[PuntoHistorico])
def historico_instrumento(ticker: str, db: Session = Depends(get_db_financiera)):
    """Daily closing price series."""
    filas = (
        db.query(Cotizacion)
        .filter(Cotizacion.instrumento_ticker == ticker.upper())
        .order_by(Cotizacion.fecha)
        .all()
    )
    return [
        PuntoHistorico(fecha=f.fecha, precio=f.precio, volumen=f.volumen, operaciones=f.operaciones, tir=f.tir)
        for f in filas
    ]


@router.get("/{ticker}/scoring-historico", response_model=list[PuntoScore])
def scoring_historico(
    ticker: str,
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
    dias: int = Query(DIAS_SCORING_HISTORICO, ge=1, le=DIAS_SCORING_HISTORICO_MAX),
):
    """Score history for the last days."""
    filas = (
        db.query(Scoring)
        .filter(Scoring.instrumento_ticker == ticker.upper(), condicion_scoring_real())
        .order_by(Scoring.fecha_calculo.desc())
        .limit(dias)
        .all()
    )
    filas.reverse()
    pesos_base = pesos_vigentes(db)
    instrumento = db.query(Instrumento).filter(Instrumento.ticker == ticker.upper()).first()
    puntos = [
        (f.fecha_calculo, score_de_fila(f, instrumento, perfil, plazo, pesos_base))
        for f in filas
    ]
    return [PuntoScore(fecha=fecha, score=score) for fecha, score in puntos if score is not None]


@router.get("/{ticker}", response_model=InstrumentoOut)
def detalle_instrumento(
    ticker: str,
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
):
    instrumento = db.query(Instrumento).filter(Instrumento.ticker == ticker.upper()).first()
    if instrumento is None:
        raise HTTPException(404, f"No se encontró el instrumento «{ticker}»")
    rem_inflacion_12m = obtener_rem_inflacion(db) if instrumento.subtipo == "BONCER" else None
    detalle = to_detail(instrumento, perfil, plazo, rem_inflacion_12m, pesos_vigentes(db))
    if detalle is None:
        raise HTTPException(409, f"El instrumento «{ticker}» todavía no tiene una cotización cargada")
    detalle.nuevo = instrumento.ticker in tickers_nuevos(db)
    return detalle
