"""AI service reports for the admin panel."""

from fastapi import APIRouter, Depends

from ..deps import require_admin
from ..ia_cliente import consultar_ia

router = APIRouter(dependencies=[Depends(require_admin)])


@router.get("/auditoria/panel", tags=["auditoria"])
def panel_auditoria():
    """Internal Score audit report."""
    return consultar_ia("/auditoria/panel", timeout=60)


@router.get("/calibracion/informe", tags=["calibracion"])
def informe_calibracion():
    """Weekly weight calibration report."""
    return consultar_ia("/calibracion/informe", timeout=120)


@router.get("/evaluacion/informe", tags=["evaluacion"])
def informe_evaluacion():
    """Latest model evaluation."""
    return consultar_ia("/evaluacion/informe", timeout=60)


@router.get("/oportunidades/informe", tags=["oportunidades"])
def informe_oportunidades():
    """Opportunities model quality and predictions."""
    return consultar_ia("/oportunidad/informe", timeout=120)


@router.get("/estado-ia/jobs", tags=["estado-ia"])
def estado_jobs():
    """Last run of each AI service job."""
    return consultar_ia("/estado/jobs", timeout=15)
