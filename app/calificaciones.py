"""Credit ratings of corporate bond issuers."""

from datetime import date

from sqlalchemy.orm import Session

from .models_financiera import CalificacionCrediticia

RATING_A_NUMERO: dict[str, float] = {
    "AAA": 100.0, "AA+": 96.0, "AA": 92.0, "AA-": 88.0,
    "A+": 82.0, "A": 76.0, "A-": 70.0,
    "BBB+": 62.0, "BBB": 54.0, "BBB-": 46.0,
    "BB+": 38.0, "BB": 30.0, "BB-": 24.0,
    "B+": 18.0, "B": 13.0, "B-": 9.0,
    "CCC": 5.0, "CC": 3.0, "C": 1.0,
    "D": 0.0, "RD": 0.0,
}


def rating_a_numero(rating_letra: str) -> float:
    """Converts a rating string to a number."""
    base = rating_letra.upper().replace("(ARG)", "").replace(".AR", "").strip()
    return RATING_A_NUMERO[base]


_HOY_CURADURIA = date(2026, 9, 28)

RATING_POR_EMISOR: list[tuple[str, str, str, str]] = [
    ("YPF", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("YPF Luz", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Vista", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Vista Energy", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Pampa", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Pampa Energía", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Pluspetrol", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Tecpetrol", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Capex", "FIX SCR", "AA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("CGC", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Pan American", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Pan American Energy", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("MSU Energy", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("MSU Green", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Central Puerto", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Edenor", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("EDESA", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("EDEMSA", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Telecom", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Profertil", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Aluar", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Ledesma", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Loma Negra", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("AA2000", "FIX SCR", "AA+(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("San Miguel", "FIX SCR", "BBB-(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=585"),
    ("Arcor", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=35"),
    ("Cresud", "FIX SCR", "AA-(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=218"),
    ("IRSA", "FIX SCR", "AA+(arg)", "https://www.fixscr.com/reportes-web/view?id=52197"),
    ("Genneia", "FIX SCR", "A+(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=401"),
    ("Camuzzi Gas Pampeana", "FIX SCR", "A+(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=156"),
    ("PECOM", "FIX SCR", "AA(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=4607"),
    ("Oldelval", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/reportes-web/view?id=49122"),
    ("Scania Credit", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=4675"),
    ("Banco Macro", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=97"),
    ("Banco Comafi", "FIX SCR", "AA(arg)", "https://www.fixscr.com/finanzas-corporativas"),
    ("Banco BBVA", "FIX SCR", "AAA(arg)", "https://www.fixscr.com/emisor/view?type=emisor&id=129"),
    ("John Deere", "Moody's Local Argentina", "AA.ar", "https://moodyslocal.com.ar/sectores/entidades-financieras/companias-financieras/john-deere-credit-compania-financiera-s-a/"),
]


def importar_calificaciones(db: Session) -> dict:
    """Upserts the curated ratings into the database."""
    filas_existentes = {fila.emisor: fila for fila in db.query(CalificacionCrediticia).all()}
    guardados = 0
    for emisor, agencia, rating_letra, fuente_url in RATING_POR_EMISOR:
        fila = filas_existentes.get(emisor)
        if fila is None:
            fila = CalificacionCrediticia(emisor=emisor)
            db.add(fila)
        fila.agencia = agencia
        fila.rating_letra = rating_letra
        fila.rating_numerico = rating_a_numero(rating_letra)
        fila.fecha_actualizacion = _HOY_CURADURIA
        fila.fuente_url = fuente_url
        guardados += 1

    db.commit()
    return {"emisoresCurados": guardados, "fechaCuraduria": _HOY_CURADURIA.isoformat()}
