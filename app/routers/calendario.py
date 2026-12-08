"""Calendar of payments, coupons and maturities."""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..deps import get_db_financiera
from ..models_financiera import FlujoFondo, Instrumento
from ..schemas import EventoCalendario

router = APIRouter(prefix="/calendario", tags=["calendario"])


@router.get("", response_model=list[EventoCalendario])
def eventos_calendario(
    db: Session = Depends(get_db_financiera),
    desde: Optional[date] = None,
    hasta: Optional[date] = None,
    limite: Optional[int] = Query(None, ge=1, le=5000),
):
    query = db.query(FlujoFondo, Instrumento).join(Instrumento, FlujoFondo.instrumento_ticker == Instrumento.ticker)
    if desde:
        query = query.filter(FlujoFondo.fecha >= desde)
    if hasta:
        query = query.filter(FlujoFondo.fecha <= hasta)

    eventos = [
        EventoCalendario(
            fecha=flujo.fecha,
            ticker=instrumento.ticker,
            tipo=flujo.tipo,
            importe=flujo.importe,
            emisor=instrumento.emisor,
            moneda=instrumento.moneda,
        )
        for flujo, instrumento in (
            query.order_by(FlujoFondo.fecha).limit(limite).all() if limite else query.order_by(FlujoFondo.fecha).all()
        )
    ]
    return eventos
