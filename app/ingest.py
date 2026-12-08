"""Daily ingestion from the compararfondos.com.ar public API."""

import random
import re
from datetime import date, datetime, timedelta

import requests
from sqlalchemy.orm import Session

from .models_financiera import PLACEHOLDER_MODELO_ID, Cotizacion, FlujoFondo, FuenteDatos, Instrumento, Modelo, Scoring

BONOS_URL = "https://compararfondos.com.ar/api/bonos"

_TIPOS_EXCLUIDOS = {"International", "Treasury"}

_TIPO_MAP: dict[str, tuple[str, str | None]] = {
    "LECAP": ("LECAP", None),
    "BONCAP": ("BONCAP", None),
    "ON": ("ON", None),
    "CER": ("BONO", "BONCER"),
    "DUAL": ("BONO", "DUAL"),
    "TAMAR": ("BONO", "TAMAR"),
    "DL": ("BONO", "Dólar Linked"),
    "FIJA": ("BONO", None),
    "Soberano": ("BONO", None),
    "Provincial": ("BONO", None),
}

_LEY_MAP = {"Argentina": "Ley Argentina", "NY": "Ley Nueva York", "Nueva York": "Ley Nueva York"}


def _mapear_tipo(bond: dict) -> tuple[str, str | None]:
    tipo_raw = bond["tipo"]
    tipo, subtipo = _TIPO_MAP.get(tipo_raw, ("BONO", tipo_raw))
    if tipo == "BONO" and subtipo is None and tipo_raw in ("FIJA", "Soberano", "Provincial"):
        if tipo_raw == "Provincial" and "CER" in bond["nombre"].upper():
            subtipo = "BONCER"
        else:
            subtipo = "Bono USD" if bond["moneda"] == "USD" else "Bono ARS"
    return tipo, subtipo


_PROVINCIAS_POR_PREFIJO: list[tuple[str, str]] = [
    ("MUNICIPALIDAD DE CÓRDOBA", "Municipalidad de Córdoba"),
    ("PBA", "Provincia de Buenos Aires"),
    ("CABA", "Ciudad Autónoma de Buenos Aires"),
    ("CÓRDOBA", "Provincia de Córdoba"),
    ("CHUBUT", "Provincia de Chubut"),
    ("NEUQUÉN", "Provincia de Neuquén"),
    ("SANTA FE", "Provincia de Santa Fe"),
    ("MENDOZA", "Provincia de Mendoza"),
    ("RÍO NEGRO", "Provincia de Río Negro"),
]


def _derivar_emisor_provincial(nombre: str) -> str:
    """Provincial issuer from the name prefix."""
    nombre_upper = nombre.upper()
    for prefijo, canonico in _PROVINCIAS_POR_PREFIJO:
        if nombre_upper.startswith(prefijo):
            return canonico
    return "Gobierno provincial"


_EMISOR_ON_CORTE_RE = re.compile(
    r"""
    \bCl\.?\s*[IVXLC0-9]+\b   # marcador de clase/serie: "Cl.17", "Cl 2", "Cl. IV"
    | \((?:Clase|Serie)\b     # "(Clase D)", "(Serie III..."
    | \b(?:19|20)\d{2}\b      # año de vencimiento: 2027, 2034...
    | \b\d+[.,]?\d*\s*%       # cupón: "6,75%", "9.5%"
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _derivar_emisor(bond: dict) -> str:
    """Approximates the issuer from type and country."""
    tipo, moneda = bond["tipo"], bond["moneda"]
    if tipo in ("Soberano", "FIJA", "CER", "DUAL", "TAMAR", "DL", "LECAP", "BONCAP"):
        return "República Argentina" if moneda == "USD" else "Tesoro Nacional"
    if tipo == "Provincial":
        return _derivar_emisor_provincial(bond["nombre"])
    nombre = bond["nombre"]
    corte = _EMISOR_ON_CORTE_RE.search(nombre)
    emisor = nombre[: corte.start()] if corte else nombre
    return emisor.strip(" .,-") or nombre


def _derivar_riesgo(duration: float | None, plazo_residual: float | None) -> str:
    """Display heuristic for risk by term."""
    referencia = duration if duration is not None else plazo_residual
    if referencia is None:
        return "Medio"
    if referencia < 1:
        return "Bajo"
    if referencia < 3:
        return "Medio"
    return "Alto"


def _derivar_liquidez(operaciones: int) -> str:
    """Display heuristic for liquidity by trade count."""
    if operaciones >= 300:
        return "Alta"
    if operaciones >= 50:
        return "Media"
    return "Baja"


def _plazo_residual(vencimiento: date, hoy: date) -> float:
    return round((vencimiento - hoy).days / 365, 2)


def _parse_fecha(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _score_aleatorio_estatico(ticker: str) -> tuple[float, float, float, float]:
    """Deterministic placeholder score seeded by ticker."""
    rng = random.Random(ticker)
    return tuple(round(rng.uniform(30, 95), 1) for _ in range(4))  # type: ignore[return-value]


def _asegurar_modelo_placeholder(db: Session) -> None:
    if db.get(Modelo, PLACEHOLDER_MODELO_ID) is None:
        db.add(Modelo(id=PLACEHOLDER_MODELO_ID, publicado_en=date.today(), activo=False))


UMBRAL_CORRIDAS_AUSENTE = 5


def _marcar_ausentes_como_inactivos(db: Session) -> int:
    """Deactivates instruments missing from recent runs."""
    fechas_recientes = [
        fila[0]
        for fila in db.query(Cotizacion.fecha).distinct().order_by(Cotizacion.fecha.desc()).limit(
            UMBRAL_CORRIDAS_AUSENTE
        )
    ]
    if len(fechas_recientes) < UMBRAL_CORRIDAS_AUSENTE:
        return 0

    tickers_presentes = {
        fila[0]
        for fila in db.query(Cotizacion.instrumento_ticker)
        .filter(Cotizacion.fecha.in_(fechas_recientes))
        .distinct()
    }

    activos = db.query(Instrumento).filter(Instrumento.activo.is_(True)).all()
    marcados = 0
    for instrumento in activos:
        if instrumento.ticker not in tickers_presentes:
            instrumento.activo = False
            marcados += 1
    return marcados


DIAS_GRACIA_VENCIMIENTO = 30


def _marcar_vencidos_como_inactivos(db: Session, hoy: date) -> int:
    """Deactivates instruments past their maturity grace period."""
    limite = hoy - timedelta(days=DIAS_GRACIA_VENCIMIENTO)
    vencidos = (
        db.query(Instrumento).filter(Instrumento.activo.is_(True), Instrumento.vencimiento < limite).all()
    )
    for instrumento in vencidos:
        instrumento.activo = False
    return len(vencidos)


def importar(db: Session) -> dict:
    response = requests.get(BONOS_URL, timeout=10)
    response.raise_for_status()
    payload = response.json()
    bonds = payload["bonds"]
    hoy = date.today()

    _asegurar_modelo_placeholder(db)

    procesados = 0
    con_tir = 0
    con_par_legislacion = 0
    con_score_placeholder = 0
    excluidos_fuera_de_alcance = 0
    tipos_no_mapeados: set[str] = set()

    tickers_bonds = [b["ticker"] for b in bonds if b["tipo"] not in _TIPOS_EXCLUIDOS]
    if tickers_bonds:
        db.query(Cotizacion).filter(
            Cotizacion.instrumento_ticker.in_(tickers_bonds), Cotizacion.fecha == hoy
        ).delete(synchronize_session=False)
        db.query(FlujoFondo).filter(FlujoFondo.instrumento_ticker.in_(tickers_bonds)).delete(
            synchronize_session=False
        )
        tickers_con_scoring = {
            fila[0]
            for fila in db.query(Scoring.instrumento_ticker)
            .filter(Scoring.instrumento_ticker.in_(tickers_bonds))
            .distinct()
        }
    else:
        tickers_con_scoring = set()

    for bond in bonds:
        if bond["tipo"] in _TIPOS_EXCLUIDOS:
            excluidos_fuera_de_alcance += 1
            continue

        ticker = bond["ticker"]
        tipo, subtipo = _mapear_tipo(bond)
        if bond["tipo"] not in _TIPO_MAP:
            tipos_no_mapeados.add(bond["tipo"])

        vencimiento = _parse_fecha(bond["vencimiento"])
        duration = bond.get("duration")
        plazo_residual = _plazo_residual(vencimiento, hoy) if duration is None else None

        instrumento = db.get(Instrumento, ticker)
        if instrumento is None:
            instrumento = Instrumento(ticker=ticker)
            db.add(instrumento)

        instrumento.nombre = bond["nombre"]
        instrumento.tipo = tipo
        instrumento.subtipo = subtipo
        instrumento.moneda = bond["moneda"]
        instrumento.emisor = _derivar_emisor(bond)
        instrumento.legislacion = _LEY_MAP.get(bond.get("ley"))
        instrumento.par_legislacion = bond.get("parTicker") or bond.get("par")
        instrumento.vencimiento = vencimiento
        instrumento.riesgo = _derivar_riesgo(duration, plazo_residual)
        instrumento.liquidez = _derivar_liquidez(bond.get("operaciones") or 0)
        instrumento.resumen = instrumento.resumen or ""
        instrumento.activo = True

        db.add(
            Cotizacion(
                instrumento_ticker=ticker,
                fecha=hoy,
                precio=bond["precio"],
                variacion=bond.get("pctChange", 0.0),
                volumen=bond.get("volume") or 0,
                operaciones=bond.get("operaciones") or 0,
                tir=bond.get("tir"),
                tir_sufijo="+ CER" if tipo == "BONO" and subtipo == "BONCER" else None,
                tna=bond.get("tna"),
                duration=duration,
                plazo_residual=plazo_residual,
                paridad=bond.get("paridad"),
                precio_stale=bool(bond.get("precioStale", False)),
            )
        )

        flujos = bond.get("flujos") or []
        for flujo in flujos:
            es_ultimo = flujo is flujos[-1]
            db.add(
                FlujoFondo(
                    instrumento_ticker=ticker,
                    fecha=_parse_fecha(flujo["fecha"]),
                    tipo="Cupón y amortización" if es_ultimo else "Cupón",
                    importe=flujo["monto"],
                )
            )

        if ticker not in tickers_con_scoring:
            rendimiento, riesgo, liquidez, estabilidad = _score_aleatorio_estatico(ticker)
            db.add(
                Scoring(
                    instrumento_ticker=ticker,
                    modelo_id=PLACEHOLDER_MODELO_ID,
                    fecha_calculo=hoy,
                    rendimiento=rendimiento,
                    riesgo=riesgo,
                    liquidez=liquidez,
                    estabilidad=estabilidad,
                )
            )
            tickers_con_scoring.add(ticker)
            con_score_placeholder += 1

        procesados += 1
        if bond.get("tir") is not None:
            con_tir += 1
        if instrumento.par_legislacion:
            con_par_legislacion += 1

    fuente = db.query(FuenteDatos).filter(FuenteDatos.nombre == "compararfondos.com.ar").first()
    if fuente is None:
        fuente = FuenteDatos(nombre="compararfondos.com.ar")
        db.add(fuente)
    fuente.ultima_actualizacion = datetime.utcnow()

    marcados_inactivos = _marcar_ausentes_como_inactivos(db)
    marcados_vencidos = _marcar_vencidos_como_inactivos(db, hoy)

    db.commit()

    return {
        "procesados": procesados,
        "totalEnFuente": payload.get("count", len(bonds)),
        "excluidosFueraDeAlcance": excluidos_fuera_de_alcance,
        "conTir": con_tir,
        "conParLegislacion": con_par_legislacion,
        "conScorePlaceholder": con_score_placeholder,
        "marcadosInactivos": marcados_inactivos,
        "marcadosVencidos": marcados_vencidos,
        "tiposNoMapeadosExplicitamente": sorted(tipos_no_mapeados),
    }
