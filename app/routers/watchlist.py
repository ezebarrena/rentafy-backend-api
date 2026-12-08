"""Watchlist (favorites) endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db_financiera, get_db_no_financiera
from ..models_financiera import Instrumento
from ..models_no_financiera import Favorito, Usuario
from ..planes import NOMBRE_PLAN, PLAN_CASUAL, limite_favoritos, plan_de
from ..schemas import InstrumentoListItem, PerfilInversor, PlazoInversion
from ..scoring import pesos_vigentes
from ..serializers import tickers_nuevos, to_list_item, ultimas_cotizaciones, ultimos_scoring

router = APIRouter(prefix="/watchlist", tags=["watchlist"])


@router.get("", response_model=list[InstrumentoListItem])
def obtener_watchlist(
    perfil: PerfilInversor = "moderado",
    plazo: PlazoInversion = "mediano",
    usuario: Usuario = Depends(get_current_user),
    db_financiera: Session = Depends(get_db_financiera),
):
    tickers = [f.instrumento_ticker for f in usuario.favoritos]
    instrumentos = db_financiera.query(Instrumento).filter(Instrumento.ticker.in_(tickers)).all()
    cotizaciones = ultimas_cotizaciones(db_financiera, tickers)
    scorings = ultimos_scoring(db_financiera, tickers)
    pesos_base = pesos_vigentes(db_financiera)
    nuevos = tickers_nuevos(db_financiera)
    return [
        item
        for item in (
            to_list_item(
                i, perfil, plazo, cot=cotizaciones.get(i.ticker), sc=scorings.get(i.ticker), pesos_base=pesos_base, nuevos=nuevos
            )
            for i in instrumentos
        )
        if item is not None
    ]


@router.post("/{ticker}", status_code=204)
def agregar_a_watchlist(
    ticker: str,
    usuario: Usuario = Depends(get_current_user),
    db_financiera: Session = Depends(get_db_financiera),
    db_no_financiera: Session = Depends(get_db_no_financiera),
):
    ticker = ticker.upper()
    instrumento = db_financiera.query(Instrumento).filter(Instrumento.ticker == ticker).first()
    if instrumento is None:
        raise HTTPException(404, f"No se encontró el instrumento «{ticker}»")

    ya_existe = db_no_financiera.query(Favorito).filter(
        Favorito.usuario_id == usuario.id, Favorito.instrumento_ticker == ticker
    ).first()
    if ya_existe is None:
        cantidad = db_no_financiera.query(Favorito).filter(Favorito.usuario_id == usuario.id).count()
        limite = limite_favoritos(usuario)
        if cantidad >= limite:
            plan = plan_de(usuario)
            sugerencia = " o pasate a Pro para llegar a 30" if plan == PLAN_CASUAL else ""
            raise HTTPException(
                409, f"Llegaste al máximo de {limite} favoritos del plan {NOMBRE_PLAN[plan]}: quitá alguno{sugerencia} para sumar otro."
            )
        db_no_financiera.add(Favorito(usuario_id=usuario.id, instrumento_ticker=ticker))
        db_no_financiera.commit()


@router.delete("/{ticker}", status_code=204)
def quitar_de_watchlist(
    ticker: str,
    usuario: Usuario = Depends(get_current_user),
    db_no_financiera: Session = Depends(get_db_no_financiera),
):
    ticker = ticker.upper()
    favorito = db_no_financiera.query(Favorito).filter(
        Favorito.usuario_id == usuario.id, Favorito.instrumento_ticker == ticker
    ).first()
    if favorito is not None:
        db_no_financiera.delete(favorito)
        db_no_financiera.commit()
