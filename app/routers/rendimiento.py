"""Instrument returns by type and for user favorites."""

from collections import Counter, defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import referencias, rendimientos
from ..cache_ttl import CacheTTL
from ..deps import get_db_financiera, require_pro
from ..models_financiera import Cotizacion, FlujoFondo, Instrumento
from ..models_no_financiera import Usuario

router = APIRouter(tags=["rendimiento"])

_cache = CacheTTL(600)


def _dias(ventana: str) -> int:
    if ventana not in rendimientos.VENTANAS_DIAS:
        raise HTTPException(400, f"Ventana inválida «{ventana}»: usá {', '.join(rendimientos.VENTANAS_DIAS)}")
    return rendimientos.VENTANAS_DIAS[ventana]


def _ultima_fecha(db: Session) -> date | None:
    return db.query(func.max(Cotizacion.fecha)).filter(Cotizacion.precio_stale.is_(False)).scalar()


def _precios_y_flujos(db: Session, tickers: list[str] | None, desde: date, hasta: date):
    """Prices and cash flows for the requested tickers and range."""
    consulta = db.query(Cotizacion.instrumento_ticker, Cotizacion.fecha, Cotizacion.precio).filter(
        Cotizacion.precio_stale.is_(False), Cotizacion.precio > 0, Cotizacion.fecha >= desde, Cotizacion.fecha <= hasta
    )
    flujos = db.query(FlujoFondo.instrumento_ticker, FlujoFondo.fecha, FlujoFondo.importe).filter(
        FlujoFondo.fecha >= desde, FlujoFondo.fecha <= hasta
    )
    if tickers is not None:
        consulta = consulta.filter(Cotizacion.instrumento_ticker.in_(tickers))
        flujos = flujos.filter(FlujoFondo.instrumento_ticker.in_(tickers))
    precios: dict[str, list] = defaultdict(list)
    for t, f, p in consulta.order_by(Cotizacion.fecha):
        precios[t].append((f, p))
    pagos: dict[str, list] = defaultdict(list)
    for t, f, i in flujos:
        pagos[t].append((f, i))
    return precios, pagos


@router.get("/rendimiento/tipos")
def rendimiento_por_tipo(ventana: str = Query("14d"), db: Session = Depends(get_db_financiera)):
    """Median total return per asset type."""
    dias = _dias(ventana)
    guardado = _cache.obtener(ventana)
    if guardado is not None:
        return guardado

    fin = _ultima_fecha(db)
    if fin is None:
        return {"ventana": ventana, "dias": dias, "desde": None, "hasta": None, "tipos": []}
    inicio = rendimientos.inicio_de_ventana(fin, dias)
    instrumentos = {i.ticker: i for i in db.query(Instrumento).filter(Instrumento.activo.is_(True))}
    precios, pagos = _precios_y_flujos(db, list(instrumentos), inicio - timedelta(days=15), fin)

    por_grupo: dict[str, list[float]] = defaultdict(list)
    ok_por_grupo: dict[str, list[str]] = defaultdict(list)
    monedas: dict[str, Counter] = defaultdict(Counter)
    filtro: dict[str, tuple[str, str | None]] = {}
    for ticker, inst in instrumentos.items():
        r = rendimientos.calcular(precios.get(ticker, []), pagos.get(ticker, []), inicio, fin)
        grupo = inst.subtipo or inst.tipo
        por_grupo[grupo]
        monedas[grupo][inst.moneda] += 1
        filtro[grupo] = (inst.tipo, inst.subtipo)
        if r.estado == "ok":
            por_grupo[grupo].append(r.retorno)
            ok_por_grupo[grupo].append(ticker)

    from .curvas_macro import serie_mediana_del_grupo

    def serie(g: str) -> list[dict]:
        """Cumulative median series of a group."""
        tickers = ok_por_grupo.get(g, [])
        if len(tickers) < rendimientos.MINIMO_PARA_MEDIANA:
            return []
        puntos = serie_mediana_del_grupo({t: precios[t] for t in tickers if t in precios}, pagos, inicio, fin)
        return [{"fecha": p["fecha"], "mediana": p["mediana"]} for p in puntos]

    tipos = [
        {
            "grupo": g,
            "mediana": rendimientos.mediana(v),
            "n": len(v),
            "moneda": monedas[g].most_common(1)[0][0],
            "tipo": filtro[g][0],
            "subtipo": filtro[g][1],
            "serie": serie(g),
        }
        for g, v in por_grupo.items()
    ]
    tipos.sort(key=lambda t: (t["mediana"] is None, -(t["mediana"] or 0)))
    resultado = {"ventana": ventana, "dias": dias, "desde": inicio.isoformat(), "hasta": fin.isoformat(), "tipos": tipos}
    _cache.guardar(resultado, ventana)
    return resultado


@router.get("/watchlist/rendimiento")
def rendimiento_favoritos(
    ventana: str = Query("1m"),
    usuario: Usuario = Depends(require_pro),
    db: Session = Depends(get_db_financiera),
):
    """Return in pesos of the user's favorites."""
    desde_alta = ventana == "desde"
    fin = _ultima_fecha(db)
    dias = None if desde_alta else (fin.day if ventana == "mes" and fin else _dias("1m" if ventana == "mes" else ventana))
    favoritos = {f.instrumento_ticker: f.creado_en.date() for f in usuario.favoritos}
    vacio = {"ventana": ventana, "desde": None, "hasta": fin.isoformat() if fin else None, "instrumentos": [], "cartera": None, "referencias": []}
    if fin is None or not favoritos:
        return vacio

    referencias.asegurar(db)
    inicios = {t: (alta if desde_alta else rendimientos.inicio_de_ventana(fin, dias)) for t, alta in favoritos.items()}
    primero = min(inicios.values())
    nombres = {i.ticker: i for i in db.query(Instrumento).filter(Instrumento.ticker.in_(list(favoritos)))}
    precios, pagos = _precios_y_flujos(db, list(favoritos), primero - timedelta(days=15), fin)
    uva, mep, tasa = (referencias.cargar(db, n, primero) for n in ("uva", "mep", "tasa_pf"))

    filas, retornos = [], []
    ref_por_instrumento: dict[str, list[float]] = {"inflacion": [], "mep": [], "plazoFijo": []}
    for ticker, inst in nombres.items():
        inicio = inicios[ticker]
        fila = {"ticker": ticker, "nombre": inst.nombre, "moneda": inst.moneda, "agregado": favoritos[ticker].isoformat()}
        if inicio >= fin:
            filas.append({**fila, "estado": "reciente", "retorno": None, "dias": 0})
            continue
        r = rendimientos.calcular(
            precios.get(ticker, []), pagos.get(ticker, []), inicio, fin, mep=mep if inst.moneda == "USD" else None
        )
        inflacion = referencias.variacion(uva, inicio, fin)
        fila.update(estado=r.estado, retorno=r.retorno, dias=(fin - inicio).days, desde=inicio.isoformat(), vsInflacion=None)
        if r.estado == "ok":
            retornos.append(r.retorno)
            if inflacion is not None:
                fila["vsInflacion"] = r.retorno - inflacion
            for clave, valor in (
                ("inflacion", inflacion),
                ("mep", referencias.variacion(mep, inicio, fin)),
                ("plazoFijo", referencias.rendimiento_plazo_fijo(tasa, inicio, fin)),
            ):
                if valor is not None:
                    ref_por_instrumento[clave].append(valor)
        filas.append(fila)

    promedio = lambda v: sum(v) / len(v) if v else None  # noqa: E731 — el promedio simple de los instrumentos con dato
    referencias_out = [
        {"id": "inflacion", "nombre": "Inflación (UVA)", "retorno": promedio(ref_por_instrumento["inflacion"])},
        {"id": "mep", "nombre": "Dólar MEP", "retorno": promedio(ref_por_instrumento["mep"])},
        {"id": "plazoFijo", "nombre": "Plazo fijo", "retorno": promedio(ref_por_instrumento["plazoFijo"])},
    ]
    filas.sort(key=lambda f: (f.get("retorno") is None, -(f.get("retorno") or 0)))
    return {
        "ventana": ventana,
        "desde": None if desde_alta else rendimientos.inicio_de_ventana(fin, dias).isoformat(),
        "hasta": fin.isoformat(),
        "instrumentos": filas,
        "cartera": {"retorno": promedio(retornos), "n": len(retornos)},
        "referencias": referencias_out,
    }


MESES_GRAFICO = 6


@router.get("/watchlist/rendimiento-mensual")
def rendimiento_favoritos_mensual(
    usuario: Usuario = Depends(require_pro),
    db: Session = Depends(get_db_financiera),
):
    """Monthly returns of favorites in pesos."""
    fin = _ultima_fecha(db)
    tickers = [f.instrumento_ticker for f in usuario.favoritos]
    if fin is None or not tickers:
        return {"meses": []}

    tramos = []
    for k in range(MESES_GRAFICO - 1, -1, -1):
        mes, anio = fin.month - k, fin.year
        while mes < 1:
            mes, anio = mes + 12, anio - 1
        primero = date(anio, mes, 1)
        siguiente = date(anio + (mes == 12), mes % 12 + 1, 1)
        tramos.append((primero, primero - timedelta(days=1), min(siguiente - timedelta(days=1), fin)))

    referencias.asegurar(db)
    arranque = tramos[0][1]
    nombres = {i.ticker: i for i in db.query(Instrumento).filter(Instrumento.ticker.in_(tickers))}
    precios, pagos = _precios_y_flujos(db, tickers, arranque - timedelta(days=15), fin)
    uva, mep, tasa = (referencias.cargar(db, n, arranque) for n in ("uva", "mep", "tasa_pf"))

    meses = []
    for primero, inicio, final in tramos:
        retornos = []
        for ticker, inst in nombres.items():
            r = rendimientos.calcular(
                precios.get(ticker, []), pagos.get(ticker, []), inicio, final, mep=mep if inst.moneda == "USD" else None
            )
            if r.estado == "ok":
                retornos.append(r.retorno)
        meses.append(
            {
                "mes": primero.strftime("%Y-%m"),
                "hasta": final.isoformat(),
                "activos": sum(retornos) / len(retornos) if retornos else None,
                "n": len(retornos),
                "inflacion": referencias.variacion(uva, inicio, final),
                "mep": referencias.variacion(mep, inicio, final),
                "plazoFijo": referencias.rendimiento_plazo_fijo(tasa, inicio, final),
            }
        )
    return {"meses": meses}
