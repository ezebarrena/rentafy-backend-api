"""Splits the stored instrument summary."""

import re

SEPARADOR_RESUMEN = "\n\n"
_CONTEXTO_SIN_MARCA = re.compile(r"(?<=[.!?])\s+(?=Es (?:un|una) )")


def partir_resumen(texto: str | None) -> tuple[str, str]:
    """Returns (short summary, context)."""
    if not texto:
        return "", ""
    if SEPARADOR_RESUMEN in texto:
        corto, contexto = texto.split(SEPARADOR_RESUMEN, 1)
        return corto.strip(), contexto.strip()
    partes = _CONTEXTO_SIN_MARCA.split(texto, maxsplit=1)
    if len(partes) == 2:
        return partes[0].strip(), partes[1].strip()
    return texto.strip(), ""


def resumen_corto(texto: str | None) -> str:
    return partir_resumen(texto)[0]


def resumen_completo(texto: str | None) -> str:
    corto, contexto = partir_resumen(texto)
    return f"{corto} {contexto}".strip() if contexto else corto
