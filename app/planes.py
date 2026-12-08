"""Casual and Pro plans."""

from .config import PLAN_POR_DEFECTO
from .models_no_financiera import Usuario

PLAN_CASUAL = "casual"
PLAN_PRO = "pro"
PLANES = (PLAN_CASUAL, PLAN_PRO)
LIMITE_FAVORITOS = {PLAN_CASUAL: 5, PLAN_PRO: 30}
NOMBRE_PLAN = {PLAN_CASUAL: "Casual", PLAN_PRO: "Pro"}


def plan_de(usuario: Usuario) -> str:
    """Current plan of a user."""
    registro = usuario.plan_registro
    return registro.plan if registro is not None and registro.plan in PLANES else PLAN_POR_DEFECTO


def limite_favoritos(usuario: Usuario) -> int:
    return LIMITE_FAVORITOS[plan_de(usuario)]
