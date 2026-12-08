"""Single client for the AI service."""

import logging

import requests
from fastapi import HTTPException

from .config import IA_SERVICE_URL

logger = logging.getLogger("rentafy.ia")

_sesion = requests.Session()


def consultar_ia(ruta: str, timeout: float):
    """GET to the AI service; raises 502 on failure."""
    try:
        respuesta = _sesion.get(f"{IA_SERVICE_URL}{ruta}", timeout=timeout)
        respuesta.raise_for_status()
        return respuesta.json()
    except requests.RequestException as exc:
        logger.warning("rentafy-servicioIA no disponible (%s%s): %s", IA_SERVICE_URL, ruta, exc)
        raise HTTPException(502, "rentafy-servicioIA no disponible") from exc
