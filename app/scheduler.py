"""Daily scheduled jobs."""

import functools
import logging
import time
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from .cauciones import importar_cauciones
from .database import SessionFinanciera, SessionNoFinanciera
from .feriados import es_dia_de_rueda
from .financial_utils import actualizar_todo as actualizar_financial_utils
from .ingest import importar
from .notificaciones import generar as generar_notificaciones
from .referencias import actualizar as actualizar_referencias
from .tir_externo import completar_tir_faltante

logger = logging.getLogger("rentafy.scheduler")

ZONA_HORARIA_MERCADO = "America/Argentina/Buenos_Aires"
HORA_ACTUALIZACION = 18
MAX_REINTENTOS = 3
ESPERA_ENTRE_REINTENTOS_SEG = 30


def _actualizar_catalogo() -> None:
    """Updates the catalog, retrying temporary failures."""
    for intento in range(1, MAX_REINTENTOS + 1):
        db = SessionFinanciera()
        try:
            resultado = importar(db)
            logger.info("Actualización diaria de compararfondos.com.ar OK: %s", resultado)
            _completar_tir_faltante()
            return
        except Exception as exc:  # noqa: BLE001 — se loguea y se reintenta, no debe tumbar el proceso
            logger.warning("Intento %s/%s de actualización diaria falló: %s", intento, MAX_REINTENTOS, exc)
            if intento < MAX_REINTENTOS:
                time.sleep(ESPERA_ENTRE_REINTENTOS_SEG)
        finally:
            db.close()
    logger.error("Actualización diaria de compararfondos.com.ar falló tras %s intentos.", MAX_REINTENTOS)


def _actualizar_financial_utils() -> None:
    """Updates auxiliary indicators."""
    db = SessionFinanciera()
    try:
        actualizar_financial_utils(db)
    finally:
        db.close()


def _completar_tir_faltante() -> None:
    """Fills missing yields after the catalog update."""
    db = SessionFinanciera()
    try:
        resultado = completar_tir_faltante(db)
        logger.info("Relleno de TIR externa OK: %s", resultado)
    except Exception as exc:  # noqa: BLE001 — se loguea, no debe tumbar el proceso ni bloquear lo que sigue
        logger.warning("Relleno de TIR externa falló: %s", exc)
    finally:
        db.close()


def _actualizar_cauciones() -> None:
    """Updates repo rates."""
    db = SessionFinanciera()
    try:
        resultado = importar_cauciones(db)
        logger.info("Actualización diaria de cauciones OK: %s", resultado)
    except Exception as exc:  # noqa: BLE001 — se loguea, no debe tumbar el proceso
        logger.warning("Actualización diaria de cauciones falló: %s", exc)
    finally:
        db.close()


def _actualizar_referencias() -> None:
    """Downloads the benchmark series."""
    db = SessionFinanciera()
    try:
        logger.info("Actualización diaria de series de referencia OK: %s", actualizar_referencias(db))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Actualización diaria de series de referencia falló: %s", exc)
    finally:
        db.close()


def _generar_notificaciones() -> None:
    """Generates favorite notifications."""
    db_fin, db_nofin = SessionFinanciera(), SessionNoFinanciera()
    try:
        logger.info("Notificaciones OK: %s", generar_notificaciones(db_fin, db_nofin))
    except Exception as exc:  # noqa: BLE001 — se loguea, no debe tumbar el proceso
        logger.warning("Generación de notificaciones falló: %s", exc)
        db_nofin.rollback()
    finally:
        db_fin.close()
        db_nofin.close()


def _solo_en_dia_de_rueda(job: Callable[[], None]) -> Callable[[], None]:
    """Runs a job only on trading days."""

    @functools.wraps(job)
    def envoltura() -> None:
        hoy = datetime.now(ZoneInfo(ZONA_HORARIA_MERCADO)).date()
        if not es_dia_de_rueda(hoy):
            logger.info("«%s» no corre: %s es feriado o fin de semana.", job.__name__, hoy)
            return
        job()

    return envoltura


def iniciar_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=ZONA_HORARIA_MERCADO)
    scheduler.add_job(
        _solo_en_dia_de_rueda(_actualizar_catalogo),
        trigger=CronTrigger(hour=HORA_ACTUALIZACION, minute=0, day_of_week="mon-fri"),
        id="actualizar_compararfondos_diario",
        name=f"Actualización diaria del catálogo (compararfondos.com.ar, {HORA_ACTUALIZACION}:00 ART)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _solo_en_dia_de_rueda(_actualizar_financial_utils),
        trigger=CronTrigger(hour=HORA_ACTUALIZACION, minute=5, day_of_week="mon-fri"),
        id="financial_utils_diario",
        name="Actualización diaria de financial_utils (REM BCRA, Riesgo País, Dólar CCL/MEP)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _solo_en_dia_de_rueda(_completar_tir_faltante),
        trigger=CronTrigger(hour=HORA_ACTUALIZACION, minute=7, day_of_week="mon-fri"),
        id="completar_tir_faltante_diario",
        name=f"Relleno diario de TIR externa ({HORA_ACTUALIZACION}:07 ART)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _solo_en_dia_de_rueda(_actualizar_cauciones),
        trigger=CronTrigger(hour=HORA_ACTUALIZACION, minute=9, day_of_week="mon-fri"),
        id="actualizar_cauciones_diario",
        name=f"Actualización diaria de cauciones ({HORA_ACTUALIZACION}:09 ART)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _solo_en_dia_de_rueda(_actualizar_referencias),
        trigger=CronTrigger(hour=HORA_ACTUALIZACION, minute=11, day_of_week="mon-fri"),
        id="actualizar_referencias_diario",
        name=f"Actualización diaria de series de referencia ({HORA_ACTUALIZACION}:11 ART)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        _solo_en_dia_de_rueda(_generar_notificaciones),
        trigger=CronTrigger(hour=HORA_ACTUALIZACION, minute=20, day_of_week="mon-fri"),
        id="generar_notificaciones_diario",
        name=f"Notificaciones de favoritos ({HORA_ACTUALIZACION}:20 ART)",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.start()
    logger.info("Scheduler iniciado: próxima corrida %s", scheduler.get_job("actualizar_compararfondos_diario").next_run_time)
    return scheduler
