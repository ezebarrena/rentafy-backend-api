"""Internal testing tool that breaks down a Score."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import get_db_financiera, require_admin
from ..ia_cliente import consultar_ia
from ..models_financiera import Instrumento, Scoring
from ..scoring import MINIMO_FACTORES_AUSENTES_PARA_ANULAR, AJUSTE_PLAZO, PESOS_PERFIL, _pesos_ajustados, ajuste_para, aplicar_ajuste, pesos_vigentes, score_base, score_de_fila
from ..schemas import PerfilInversor, PlazoInversion
from ..serializers import ultimas_cotizaciones, ultimos_scoring

router = APIRouter(prefix="/instrumentos", tags=["debug"], dependencies=[Depends(require_admin)])


def _pesos_explicado(db: Session, ticker: str, perfil: PerfilInversor, plazo: PlazoInversion) -> dict:
    ticker = ticker.upper()
    instrumento = db.query(Instrumento).filter(Instrumento.ticker == ticker).first()
    if instrumento is None:
        raise HTTPException(404, f"No se encontró el instrumento «{ticker}»")

    sc: Scoring | None = ultimos_scoring(db, [ticker]).get(ticker)
    if sc is None:
        raise HTTPException(409, f"«{ticker}» todavía no tiene Scoring calculado")
    cot = ultimas_cotizaciones(db, [ticker]).get(ticker)

    pesos_base = pesos_vigentes(db)
    pesos_hipotesis = PESOS_PERFIL[perfil]
    ajuste = AJUSTE_PLAZO[plazo]
    pesos_finales = _pesos_ajustados(perfil, plazo, pesos_base)

    factores = {
        "rendimiento": sc.rendimiento,
        "riesgo": sc.riesgo,
        "liquidez": sc.liquidez,
        "estabilidad": sc.estabilidad,
    }
    presentes = {k: v for k, v in factores.items() if v is not None}
    faltantes = [k for k, v in factores.items() if v is None]
    peso_total = sum(pesos_finales[k] for k in presentes)
    numerador = sum(v * pesos_finales[k] for k, v in presentes.items())
    base = score_base(sc.rendimiento, sc.riesgo, sc.liquidez, sc.estabilidad, perfil, plazo, pesos_base)
    ajuste_h = ajuste_para(instrumento, sc.fecha_calculo, perfil, plazo, sc.riesgo)
    score = score_de_fila(sc, instrumento, perfil, plazo, pesos_base)

    terminos = " + ".join(f"{v:.2f}×{pesos_finales[k]:.4f}" for k, v in presentes.items())
    formula_final = (
        f"({terminos}) / ({' + '.join(f'{pesos_finales[k]:.4f}' for k in presentes)}) "
        f"= {numerador:.4f} / {peso_total:.4f} = {numerador / peso_total:.4f} (Score base)"
        if peso_total
        else "sin factores presentes"
    )
    if len(faltantes) >= MINIMO_FACTORES_AUSENTES_PARA_ANULAR:
        formula_final += f" → {len(faltantes)} factores sin calcular: el producto NO muestra Score (MINIMO_FACTORES_AUSENTES_PARA_ANULAR = {MINIMO_FACTORES_AUSENTES_PARA_ANULAR})"
    elif ajuste_h is not None and base is not None:
        formula_final += (
            f" + afinidad {ajuste_h.afinidad:+.2f} − descalce {ajuste_h.descalce:.2f} (acotado, ver scoring.aplicar_ajuste) = {aplicar_ajuste(base, ajuste_h):.2f} → round → {score}"
        )
    elif base is not None:
        formula_final += f" → round → {score}"

    return {
        "ticker": ticker,
        "perfil": perfil,
        "plazo": plazo,
        "factoresVigentes": {
            "fechaCalculo": sc.fecha_calculo.isoformat(),
            "modeloId": sc.modelo_id,
            **factores,
        },
        "factoresFaltantes": faltantes,
        "pesos": {
            "hipotesisPerfil": pesos_hipotesis.model_dump(),
            "vigentesPublicadosPorEntrenamiento": pesos_base[perfil].model_dump(),
            "ajustePlazo": ajuste,
            "formulaAjuste": (
                f"peso_ajustado[factor] = max(0, peso_vigente[factor] + ajuste_plazo[factor]), "
                f"luego renormalizado a que la suma dé 1 (plazo='{plazo}')"
            ),
            "finalesTrasAjusteYRenormalizacion": pesos_finales,
        },
        "redistribucion": {
            "notas": "Los factores faltantes NO se promedian en partes iguales: el peso_total "
            "de la fórmula de abajo ya excluye su peso, así que los presentes se combinan en la "
            "MISMA proporción relativa que ya tenían entre sí (ver score_base en scoring.py). Con 2 o más factores faltantes no hay Score.",
            "pesoTotalPresentes": peso_total,
        },
        "ajusteHorizonte": (
            None
            if ajuste_h is None
            else {
                "clase": ajuste_h.clase,
                "aniosAlVencimiento": round(ajuste_h.anios, 3),
                "afinidad": round(ajuste_h.afinidad, 2),
                "descalce": round(ajuste_h.descalce, 2),
                "atenuacionPorCalidad": round(ajuste_h.atenuacion_calidad, 2),
                "scoreBase": None if base is None else round(base, 2),
            }
        ),
        "scoreFinal": {"formula": formula_final, "valor": score},
        "precioActual": cot.precio if cot else None,
    }


@router.get("/{ticker}/pesos-explicado")
def pesos_explicado(
    ticker: str,
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
):
    """Internal: how the factors combine into the Score for a profile."""
    return _pesos_explicado(db, ticker, perfil, plazo)


@router.get("/{ticker}/debug-completo")
def debug_completo(
    ticker: str,
    db: Session = Depends(get_db_financiera),
    perfil: PerfilInversor = Query("moderado"),
    plazo: PlazoInversion = Query("mediano"),
):
    """Internal: full Score breakdown including AI service details."""
    ticker = ticker.upper()
    pesos = _pesos_explicado(db, ticker, perfil, plazo)
    factores = consultar_ia(f"/debug/{ticker}", timeout=10)
    return {"factores": factores, "pesos": pesos}
