"""Score weighting by investor profile and horizon."""

import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy import true
from sqlalchemy.orm import Session

from . import config
from .models_financiera import PLACEHOLDER_MODELO_ID, Modelo, PesoPerfil, Scoring
from .schemas import PerfilInversor, PesosPerfil, PlazoInversion

PESOS_PERFIL: dict[PerfilInversor, PesosPerfil] = {
    "conservador": PesosPerfil(rendimiento=0.15, riesgo=0.30, liquidez=0.20, estabilidad=0.35),
    "moderado": PesosPerfil(rendimiento=0.27, riesgo=0.27, liquidez=0.20, estabilidad=0.26),
    "agresivo": PesosPerfil(rendimiento=0.60, riesgo=0.10, liquidez=0.15, estabilidad=0.15),
}


def pesos_vigentes(db: Session) -> dict[PerfilInversor, PesosPerfil]:
    """Weights published by the AI service for the active model."""
    filas = db.query(PesoPerfil).join(Modelo, Modelo.id == PesoPerfil.modelo_id).filter(Modelo.activo.is_(True)).all()
    pesos = {
        fila.perfil: PesosPerfil(
            rendimiento=fila.w_rendimiento, riesgo=fila.w_riesgo, liquidez=fila.w_liquidez, estabilidad=fila.w_estabilidad
        )
        for fila in filas
        if fila.perfil in PESOS_PERFIL
    }
    return pesos if len(pesos) == len(PESOS_PERFIL) else PESOS_PERFIL

AJUSTE_PLAZO: dict[PlazoInversion, dict[str, float]] = {
    "corto": {"rendimiento": -0.05, "riesgo": 0.03, "liquidez": 0.0, "estabilidad": 0.02},
    "mediano": {"rendimiento": 0.0, "riesgo": 0.0, "liquidez": 0.0, "estabilidad": 0.0},
    "largo": {"rendimiento": 0.06, "riesgo": -0.03, "liquidez": -0.01, "estabilidad": -0.02},
}


def _pesos_ajustados(perfil: PerfilInversor, plazo: PlazoInversion, pesos_base: dict[PerfilInversor, PesosPerfil]) -> dict[str, float]:
    """Profile weights with the horizon adjustment, renormalized."""
    w = pesos_base[perfil]
    ajuste = AJUSTE_PLAZO[plazo]
    base = {
        "rendimiento": max(0.0, w.rendimiento + ajuste["rendimiento"]),
        "riesgo": max(0.0, w.riesgo + ajuste["riesgo"]),
        "liquidez": max(0.0, w.liquidez + ajuste["liquidez"]),
        "estabilidad": max(0.0, w.estabilidad + ajuste["estabilidad"]),
    }
    total = sum(base.values())
    return {k: v / total for k, v in base.items()}


AJUSTE_HORIZONTE_ACTIVO = config.SCORE_AJUSTE_HORIZONTE
BANDA_ANIOS: dict[PlazoInversion, tuple[float, float]] = {"corto": (0.0, 1.0), "mediano": (1.0, 3.0), "largo": (1.0, 99.0)}
TOPE_AFINIDAD = 10.0
MAX_RESTA_AJUSTE, FRACCION_PISO = 25.0, 0.5
MIN_ANIOS_AFINIDAD: dict[PlazoInversion, float] = {"corto": 0.0, "mediano": 1.0, "largo": 1.0}
DESCALCE: dict[PlazoInversion, dict[str, tuple[float, float]]] = {
    "corto": {"antes": (0.0, 0.0), "despues": (6.0, 15.0)},
    "mediano": {"antes": (24.0, 24.0), "despues": (3.0, 10.0)},
    "largo": {"antes": (0.0, 0.0), "despues": (0.0, 0.0)},
}
DESCUENTO_LARGO_PUNTOS_POR_ANIO_QUE_FALTA, DESCUENTO_LARGO_TOPE = 30.0, 24.0
MULT_DESCALCE_DESPUES: dict[PerfilInversor, float] = {"conservador": 1.0, "moderado": 0.8, "agresivo": 0.5}
AFINIDAD: dict[PerfilInversor, dict[PlazoInversion, dict[str, float]]] = {
    "conservador": {
        "corto": {"LECAP": 10, "BONCAP": 10, "BONCER": 10, "TAMAR": 4, "DUAL": 3, "Dólar Linked": -2, "Bono ARS": -3, "Bono USD": -4, "ON": -4},
        "mediano": {"LECAP": 5, "BONCAP": 5, "BONCER": 10, "TAMAR": 4, "DUAL": 3},
        "largo": {"BONCER": 10, "TAMAR": 4, "DUAL": 3, "Bono USD": 2, "ON": 2},
    },
    "moderado": {
        "corto": {"LECAP": 4, "BONCAP": 4, "BONCER": 4, "TAMAR": 2, "DUAL": 1, "Dólar Linked": 1},
        "mediano": {},
        "largo": {"Bono USD": 3, "ON": 2},
    },
    "agresivo": {
        "corto": {"Dólar Linked": 3, "DUAL": 1, "Bono USD": 2, "ON": 1},
        "mediano": {"Dólar Linked": 2, "DUAL": 1, "Bono ARS": 1, "Bono USD": 1, "ON": 1},
        "largo": {"BONCER": 1, "DUAL": 1, "Dólar Linked": 1, "Bono ARS": 3, "Bono USD": 4, "ON": 2},
    },
}
CLASES = ("LECAP", "BONCAP", "BONCER", "TAMAR", "DUAL", "Dólar Linked", "Bono ARS", "Bono USD", "ON")
SIN_INCLINACION_A_PROPOSITO: dict[tuple[str, str], tuple[str, ...]] = {
    ("conservador", "mediano"): ("Dólar Linked", "Bono ARS", "Bono USD", "ON"),
    ("conservador", "largo"): ("LECAP", "BONCAP", "Dólar Linked", "Bono ARS"),
    ("moderado", "corto"): ("Bono ARS", "Bono USD", "ON"),
    ("moderado", "mediano"): CLASES,
    ("moderado", "largo"): ("LECAP", "BONCAP", "BONCER", "TAMAR", "DUAL", "Dólar Linked", "Bono ARS"),
    ("agresivo", "corto"): ("LECAP", "BONCAP", "BONCER", "TAMAR", "Bono ARS"),
    ("agresivo", "mediano"): ("LECAP", "BONCAP", "BONCER", "TAMAR"),
    ("agresivo", "largo"): ("LECAP", "BONCAP", "TAMAR"),
}
CLASES_CON_RIESGO_DE_EMISOR = ("ON", "Bono USD")
RIESGO_ATENUA_DESDE, RIESGO_ATENUA_TOTAL, FACTOR_MINIMO_CALIDAD = 40.0, 75.0, 0.25
PREMIO_CALIDAD_MAX: dict[tuple[str, str], float] = {("moderado", "mediano"): 10.0, ("moderado", "largo"): 10.0}
PREMIO_RIESGO_DESDE, PREMIO_RIESGO_HASTA = 50.0, 80.0


def premio_por_calidad(clase: str, anios: float, perfil: PerfilInversor, plazo: PlazoInversion, riesgo: float | None) -> float:
    maximo = PREMIO_CALIDAD_MAX.get((perfil, plazo), 0.0)
    if not maximo or riesgo is None or clase not in CLASES_CON_RIESGO_DE_EMISOR:
        return 0.0
    tramo = min(1.0, max(0.0, (riesgo - PREMIO_RIESGO_DESDE) / (PREMIO_RIESGO_HASTA - PREMIO_RIESGO_DESDE)))
    return maximo * tramo * min(1.0, max(0.0, anios) / MIN_ANIOS_AFINIDAD[plazo])


def atenuacion_por_calidad(clase: str, riesgo: float | None) -> float:
    """Multiplier of the affinity penalty based on instrument risk."""
    if riesgo is None or clase not in CLASES_CON_RIESGO_DE_EMISOR:
        return 1.0
    tramo = min(1.0, max(0.0, (riesgo - RIESGO_ATENUA_DESDE) / (RIESGO_ATENUA_TOTAL - RIESGO_ATENUA_DESDE)))
    return 1.0 - (1.0 - FACTOR_MINIMO_CALIDAD) * tramo


MINIMO_FACTORES_AUSENTES_PARA_ANULAR = 2


@dataclass(frozen=True)
class AjusteHorizonte:
    """Points added by affinity and subtracted by term mismatch."""

    clase: str
    anios: float
    afinidad: float
    descalce: float
    atenuacion_calidad: float = 1.0


logger = logging.getLogger("rentafy.scoring")
_CLASES_AVISADAS: set[str] = set()


def clase_instrumento(tipo: str, subtipo: str | None) -> str:
    """Affinity table key of an instrument."""
    return subtipo or tipo


def _descalce(anios: float, perfil: PerfilInversor, plazo: PlazoInversion) -> float:
    if plazo == "largo":
        return min(DESCUENTO_LARGO_TOPE, DESCUENTO_LARGO_PUNTOS_POR_ANIO_QUE_FALTA * max(0.0, 1.0 - anios))
    desde, hasta = BANDA_ANIOS[plazo]
    if anios < desde:
        pendiente, tope = DESCALCE[plazo]["antes"]
        return min(tope, (desde - anios) * pendiente)
    if anios > hasta:
        pendiente, tope = DESCALCE[plazo]["despues"]
        mult = MULT_DESCALCE_DESPUES[perfil]
        return min(tope * mult, (anios - hasta) * pendiente * mult)
    return 0.0


def ajuste_horizonte(clase: str, anios: float, perfil: PerfilInversor, plazo: PlazoInversion, riesgo: float | None = None) -> AjusteHorizonte:
    """Computes the horizon adjustment."""
    anios = max(0.0, anios)
    if clase not in CLASES and clase not in _CLASES_AVISADAS:
        _CLASES_AVISADAS.add(clase)
        logger.warning("Clase de activo sin regla de afinidad: %r (se usa afinidad 0). Definirla en scoring.AFINIDAD y composicion.AFINIDAD.", clase)
    afinidad = max(-TOPE_AFINIDAD, min(TOPE_AFINIDAD, AFINIDAD[perfil][plazo].get(clase, 0.0)))
    minimo = MIN_ANIOS_AFINIDAD[plazo]
    if afinidad > 0 and minimo:
        afinidad *= min(1.0, anios / minimo)
    if afinidad < 0 and plazo != "largo":
        afinidad *= min(1.0, 0.5 + 0.5 * anios)
    calidad = atenuacion_por_calidad(clase, riesgo) if afinidad < 0 else 1.0
    afinidad *= calidad
    afinidad += premio_por_calidad(clase, anios, perfil, plazo, riesgo)
    return AjusteHorizonte(clase=clase, anios=anios, afinidad=afinidad, descalce=_descalce(anios, perfil, plazo), atenuacion_calidad=calidad)


def ajuste_para(instrumento, fecha: date, perfil: PerfilInversor, plazo: PlazoInversion, riesgo: float | None = None) -> AjusteHorizonte | None:
    """Adjustment of an instrument on its Score date."""
    if not config.SCORE_AJUSTE_HORIZONTE or instrumento is None or instrumento.vencimiento is None:
        return None
    anios = (instrumento.vencimiento - fecha).days / 365.0
    return ajuste_horizonte(clase_instrumento(instrumento.tipo, instrumento.subtipo), anios, perfil, plazo, riesgo)


def aplicar_ajuste(base: float, ajuste: AjusteHorizonte | None) -> float:
    """Applies the adjustment within its limits."""
    if ajuste is None:
        return base
    return min(100.0, max(base + ajuste.afinidad - ajuste.descalce, base - MAX_RESTA_AJUSTE, base * FRACCION_PISO))


def score_base(
    rendimiento: float | None,
    riesgo: float,
    liquidez: float,
    estabilidad: float | None,
    perfil: PerfilInversor,
    plazo: PlazoInversion = "mediano",
    pesos_base: dict[PerfilInversor, PesosPerfil] | None = None,
) -> float | None:
    """Weighted sum of the four factors."""
    w = _pesos_ajustados(perfil, plazo, pesos_base or PESOS_PERFIL)
    factores = {
        "rendimiento": (rendimiento, w["rendimiento"]),
        "riesgo": (riesgo, w["riesgo"]),
        "liquidez": (liquidez, w["liquidez"]),
        "estabilidad": (estabilidad, w["estabilidad"]),
    }
    presentes = [(valor, peso) for valor, peso in factores.values() if valor is not None]
    if len(factores) - len(presentes) >= MINIMO_FACTORES_AUSENTES_PARA_ANULAR:
        return None
    peso_total = sum(peso for _, peso in presentes)
    score = sum(valor * peso for valor, peso in presentes) / peso_total
    return score


def compute_score(
    rendimiento: float | None,
    riesgo: float,
    liquidez: float,
    estabilidad: float | None,
    perfil: PerfilInversor,
    plazo: PlazoInversion = "mediano",
    pesos_base: dict[PerfilInversor, PesosPerfil] | None = None,
    ajuste: AjusteHorizonte | None = None,
) -> int | None:
    """Score for a profile and horizon."""
    base = score_base(rendimiento, riesgo, liquidez, estabilidad, perfil, plazo, pesos_base)
    if base is None:
        return None
    return round(aplicar_ajuste(base, ajuste))


def score_de_fila(fila, instrumento, perfil: PerfilInversor, plazo: PlazoInversion = "mediano", pesos_base: dict[PerfilInversor, PesosPerfil] | None = None) -> int | None:
    """Entry point for an instrument's Score on a date."""
    ajuste = ajuste_para(instrumento, fila.fecha_calculo, perfil, plazo, fila.riesgo)
    return compute_score(fila.rendimiento, fila.riesgo, fila.liquidez, fila.estabilidad, perfil, plazo, pesos_base, ajuste)


def es_scoring_real(fila) -> bool:
    """False for the random fallback Score."""
    return config.MOSTRAR_SCORE_PLACEHOLDER or fila.modelo_id != PLACEHOLDER_MODELO_ID


def condicion_scoring_real():
    """SQL condition equivalent to es_scoring_real()."""
    return true() if config.MOSTRAR_SCORE_PLACEHOLDER else Scoring.modelo_id != PLACEHOLDER_MODELO_ID
