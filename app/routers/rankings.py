"""General and category rankings by investor profile."""

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..deps import get_db_financiera, solicitante_es_admin
from ..models_financiera import Instrumento, Modelo
from ..schemas import PaginatedInstrumentos, PerfilInversor, PlazoInversion, ScoreRentafyPesosOut
from ..scoring import pesos_vigentes
from ..serializers import tickers_nuevos, to_list_item, ultimas_cotizaciones, ultimos_scoring

router = APIRouter(tags=["rankings"])


@router.get("/rankings", response_model=PaginatedInstrumentos)
def ranking(
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
    moneda: str = Query("ARS"),
    tipo: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
):
    query = db.query(Instrumento).filter(Instrumento.moneda == moneda, Instrumento.activo.is_(True))
    if tipo and tipo != "TODOS":
        query = query.filter(Instrumento.tipo == tipo)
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
    items.sort(key=lambda i: i.score if i.score is not None else float("-inf"), reverse=True)

    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start : start + page_size]

    return PaginatedInstrumentos(items=page_items, total=total, page=page, pageSize=page_size)


@router.get("/score-rentafy/pesos", response_model=ScoreRentafyPesosOut)
def pesos_por_perfil(es_admin: bool = Depends(solicitante_es_admin), db: Session = Depends(get_db_financiera)):
    """Active scoring model information."""
    modelo_activo = db.query(Modelo).filter(Modelo.activo == True).first()  # noqa: E712
    modelo_id = modelo_activo.id if modelo_activo else "v1.4.0"
    publicado_en = modelo_activo.publicado_en if modelo_activo else None
    return ScoreRentafyPesosOut(modeloId=modelo_id, publicadoEn=publicado_en, pesos=pesos_vigentes(db) if es_admin else {})
