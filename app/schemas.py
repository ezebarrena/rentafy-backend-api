"""Pydantic schemas, mirroring the frontend types."""

import re
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import AfterValidator, BaseModel, EmailStr, Field
from typing_extensions import Annotated

TipoInstrumento = Literal["BONO", "LECAP", "BONCAP", "ON", "CAUCION"]
Moneda = Literal["ARS", "USD"]
NivelRiesgo = Literal["Bajo", "Medio", "Alto"]
NivelLiquidez = Literal["Alta", "Media", "Baja"]
PerfilInversor = Literal["conservador", "moderado", "agresivo"]
PlazoInversion = Literal["corto", "mediano", "largo"]


class FactoresScore(BaseModel):
    rendimiento: Optional[float]
    riesgo: float
    liquidez: float
    estabilidad: Optional[float]
    rendimientoDetalle: Optional[str] = None
    riesgoDetalle: str = ""
    liquidezDetalle: str = ""
    estabilidadDetalle: str = ""
    fechaCalculo: date
    modeloId: str


class RetornoEsperado(BaseModel):
    """Expected return from today's yield up to the horizon."""

    horizonteMeses: int
    hastaVencimiento: bool = Field(description="True si el activo vence antes que el horizonte: el retorno es hasta su vencimiento")
    tirAnual: float
    retornoPct: float
    moneda: Moneda
    caidaPorPuntoDeTasa: Optional[float] = Field(default=None, description="Caída aproximada del precio (%) si las tasas suben 1 punto; solo si el activo sigue vivo en el horizonte")
    texto: str


class LecturaPerfil(BaseModel):
    """Profile-specific reading of an instrument."""

    veredicto: Literal["recomendable", "con_reservas", "no_recomendable"]
    titulo: str
    razones: list[str]
    scoreBase: int = Field(description="Score solo con la ponderación de los cuatro factores, antes del ajuste por horizonte")
    ajuste: int = Field(description="Puntos que sumó (+) o restó (−) el ajuste por horizonte: afinidad con el perfil y calce de plazo")
    retornoEsperado: Optional[RetornoEsperado] = Field(default=None, description="Retorno aritmético a tu horizonte con la TIR de hoy; None sin TIR o si vence en días")


class FlujoFondo(BaseModel):
    fecha: date
    tipo: str
    importe: float


class VariacionPeriodo(BaseModel):
    """Price change over a window."""

    dias: int
    variacion: Optional[float] = None
    fechaReferencia: Optional[date] = None


class InstrumentoOut(BaseModel):
    nuevo: bool = False
    ticker: str
    nombre: str
    tipo: TipoInstrumento
    subtipo: Optional[str] = None
    moneda: Moneda
    emisor: str
    legislacion: Optional[str] = None
    parLegislacion: Optional[str] = None
    vencimiento: date
    precio: float
    variacion: float
    volumen: float
    operaciones: int
    tir: Optional[float]
    tirSufijo: Optional[str] = None
    tirNominalEstimada: Optional[float] = Field(
        default=None,
        description="Solo para BONCER: TIR real + inflación esperada REM (BCRA) a 12 meses, compuesta. Estimación, no un dato de mercado.",
    )
    tna: Optional[float]
    duration: Optional[float]
    plazoResidual: Optional[float] = None
    paridad: Optional[float] = None
    riesgo: NivelRiesgo
    liquidez: NivelLiquidez
    precioStale: bool = False
    fechaCotizacion: Optional[date] = Field(default=None, description="Fecha de la cotización que se está mostrando (la última cargada del instrumento).")
    factores: Optional[FactoresScore] = Field(
        default=None, description="Null cuando el instrumento todavía no tiene Scoring calculado (RNF-29)"
    )
    flujos: list[FlujoFondo]
    resumen: str = Field(default="", description="Resumen corto (oración de factores): listados, tarjetas y vista previa")
    resumenCompleto: str = Field(default="", description="Resumen corto más el contexto del instrumento (qué es, vence, TIR): solo para el Análisis Rentafy de la ficha")
    score: Optional[float] = Field(default=None, description="Score ya ponderado según el perfil solicitado")
    lecturaPerfil: Optional[LecturaPerfil] = Field(default=None, description="Texto y veredicto para el perfil y el horizonte solicitados; None sin Scoring")
    variacionesPeriodo: list[VariacionPeriodo] = Field(
        default_factory=list,
        description="Variación de precio a 7/14/30/90/180/365 días — solo en el detalle, no en los listados.",
    )


class InstrumentoOpcion(BaseModel):
    """Minimal instrument for selectors."""

    ticker: str
    nombre: str
    tipo: TipoInstrumento
    subtipo: Optional[str] = None
    moneda: Moneda
    vencimiento: date


class InstrumentoConsistente(BaseModel):
    """Instrument with a consistently high Score."""

    ticker: str
    nombre: str
    tipo: TipoInstrumento
    subtipo: Optional[str] = None
    scorePromedio: float
    desvio: float
    saltoMaximo: float
    scores: list[int]


class InstrumentoEnAlza(BaseModel):
    """Instrument with a rising Score."""

    ticker: str
    nombre: str
    tipo: TipoInstrumento
    subtipo: Optional[str] = None
    pendiente: float
    scores: list[int]


class InstrumentoListItem(BaseModel):
    """Lightweight instrument used in listings."""

    ticker: str
    nombre: str
    tipo: TipoInstrumento
    subtipo: Optional[str] = None
    moneda: Moneda
    emisor: str
    vencimiento: date
    precio: float
    variacion: float
    volumen: float = 0
    tir: Optional[float]
    tirSufijo: Optional[str] = None
    riesgo: NivelRiesgo
    liquidez: NivelLiquidez
    resumen: str = ""
    score: Optional[float] = None
    nuevo: bool = False


class PaginatedInstrumentos(BaseModel):
    items: list[InstrumentoListItem]
    total: int
    page: int
    pageSize: int


class PesosPerfil(BaseModel):
    rendimiento: float
    riesgo: float
    liquidez: float
    estabilidad: float


class ScoreRentafyPesosOut(BaseModel):
    modeloId: str
    publicadoEn: date | None
    pesos: dict[PerfilInversor, PesosPerfil]


MAX_NOMBRE = 20
MAX_AVATAR = 10
MAX_EMAIL = 100
MIN_PASSWORD = 8
MAX_PASSWORD = 72

_NOMBRE_VALIDO = re.compile(r"^[^\W\d_]+(?:[ '.\-][^\W\d_]+)*\.?$")


def _nombre_de_persona(v: str, *, obligatorio: bool) -> str:
    v = " ".join(v.split())
    if not v:
        if obligatorio:
            raise ValueError("Ingresá tu nombre")
        return v
    if not _NOMBRE_VALIDO.match(v):
        raise ValueError("Solo letras, espacios, guiones y apóstrofes (sin números ni símbolos)")
    return v


def _nombre_obligatorio(v: str) -> str:
    return _nombre_de_persona(v, obligatorio=True)


def _apellido_opcional(v: str) -> str:
    return _nombre_de_persona(v, obligatorio=False)


def _email_acotado(v: str) -> str:
    if len(v) > MAX_EMAIL:
        raise ValueError(f"El correo puede tener hasta {MAX_EMAIL} caracteres")
    return v.strip()


def validar_password_nueva(v: str) -> str:
    """Validates the rules of a new password."""
    if len(v) < MIN_PASSWORD:
        raise ValueError(f"La contraseña debe tener al menos {MIN_PASSWORD} caracteres")
    if len(v) > MAX_PASSWORD:
        raise ValueError(f"La contraseña puede tener hasta {MAX_PASSWORD} caracteres")
    if not re.search(r"[A-ZÁÉÍÓÚÑÜ]", v):
        raise ValueError("La contraseña debe tener al menos una letra mayúscula")
    if not re.search(r"[a-záéíóúñü]", v):
        raise ValueError("La contraseña debe tener al menos una letra minúscula")
    if not re.search(r"\d", v):
        raise ValueError("La contraseña debe tener al menos un número")
    return v


NombreObligatorio = Annotated[str, Field(min_length=1, max_length=MAX_NOMBRE), AfterValidator(_nombre_obligatorio)]
ApellidoOpcional = Annotated[str, Field(max_length=MAX_NOMBRE), AfterValidator(_apellido_opcional)]
EmailRegistro = Annotated[EmailStr, AfterValidator(_email_acotado)]
PasswordNueva = Annotated[str, AfterValidator(validar_password_nueva)]


class UsuarioRegistro(BaseModel):
    nombre: NombreObligatorio
    apellido: ApellidoOpcional = ""
    email: EmailRegistro
    password: PasswordNueva
    aceptaTerminos: bool = False


class UsuarioLogin(BaseModel):
    email: EmailStr
    password: str


class EmailIn(BaseModel):
    email: EmailStr


class VerificarEmailIn(BaseModel):
    email: EmailStr
    codigo: str = Field(min_length=1, max_length=20)


class RestablecerPasswordIn(BaseModel):
    email: EmailStr
    codigo: str = Field(min_length=1, max_length=20)
    password: PasswordNueva


class CambiarPasswordIn(BaseModel):
    passwordActual: str
    passwordNueva: PasswordNueva


CONFIRMACION_ELIMINAR_CUENTA = "ELIMINAR"


class EliminarCuentaIn(BaseModel):
    confirmacion: str


class MensajeOut(BaseModel):
    mensaje: str


class GoogleLogin(BaseModel):
    """Google ID token sent by the frontend."""

    idToken: str
    aceptaTerminos: bool = False


class TokenOut(BaseModel):
    accessToken: str
    tokenType: str = "bearer"


class UsuarioOut(BaseModel):
    id: int
    nombre: str
    apellido: str
    email: EmailStr
    perfilInversor: PerfilInversor
    plazoInversion: PlazoInversion
    esAdmin: bool = False
    plan: Literal["casual", "pro"] = "casual"
    avatar: Optional[str] = None
    perfilConfigurado: bool = False


class PlanUpdate(BaseModel):
    plan: Literal["casual", "pro"]


class PlanCambiadoOut(UsuarioOut):
    favoritosQuitados: int = 0


class PerfilInversorUpdate(BaseModel):
    perfil: PerfilInversor


class PlazoInversionUpdate(BaseModel):
    plazo: PlazoInversion


class UsuarioNombreUpdate(BaseModel):
    nombre: NombreObligatorio
    apellido: ApellidoOpcional = ""
    avatar: Optional[str] = Field(default=None, max_length=MAX_AVATAR + 20)


class FavoritoOut(BaseModel):
    ticker: str
    agregadoEn: datetime


class EventoCalendario(BaseModel):
    fecha: date
    ticker: str
    tipo: str
    importe: float
    emisor: str
    moneda: str


class IndicadorMercado(BaseModel):
    label: str
    valor: str
    variacion: str
    tendencia: Literal["positiva", "negativa", "neutral"]
    enVivo: bool = False
    detalle: Optional[str] = None


class PuntoHistorico(BaseModel):
    """One daily closing price."""

    fecha: date
    precio: float
    volumen: float
    operaciones: int
    tir: Optional[float] = None


class PuntoScore(BaseModel):
    """Profile-weighted Score on a date."""

    fecha: date
    score: int


class PuntoCurva(BaseModel):
    ticker: str
    nombre: str
    duration: float
    tir: float
    variacion: Optional[float] = None


class CurvaRendimiento(BaseModel):
    """Yield curve of a homogeneous group."""

    tipo: TipoInstrumento
    subtipo: Optional[str] = None
    moneda: Moneda
    label: str
    puntos: list[PuntoCurva]
    a: float
    b: float
    r2: float
    excluidos: list[PuntoCurva] = []


FamiliaCurvaUnica = Literal["fija", "cer", "tamar", "dolar_linked", "soberano", "on"]
BaseTirCurvaUnica = Literal["nominal", "real", "usd"]


class PuntoCurvaUnica(BaseModel):
    """One instrument of the single curve."""

    ticker: str
    nombre: str
    familia: FamiliaCurvaUnica
    subtipo: Optional[str] = None
    plazoDias: int
    duration: Optional[float] = None
    tir: float
    baseTir: BaseTirCurvaUnica


class ReferenciaCurvaUnica(BaseModel):
    """Non-instrument reference rate."""

    nombre: str
    plazoDias: int
    tna: float


class CurvaUnica(BaseModel):
    instrumentos: list[PuntoCurvaUnica]
    referencias: list[ReferenciaCurvaUnica] = []
    plazoMinDias: int
    plazoMaxDias: int
    inflacionEsperadaAnual: Optional[float] = None
    inflacionEsperadaFecha: Optional[date] = None
    inflacionMensualUltima: Optional[float] = None
    inflacionMensualMes: Optional[str] = None


class NotificacionOut(BaseModel):
    id: int
    tipo: Literal["vencimiento", "pago", "variacion", "tir", "rendimiento", "score", "destacado"]
    ticker: str
    titulo: str
    mensaje: str
    fechaEvento: Optional[date] = None
    creadaEn: str
    leida: bool


class NotificacionesPagina(BaseModel):
    items: list[NotificacionOut]
    total: int
    noLeidas: int


class ContadorNotificaciones(BaseModel):
    noLeidas: int


class PuntoRiesgoPais(BaseModel):
    fecha: date
    valor: float


class PuntoDolarEquilibrio(BaseModel):
    ticker: str
    nombre: str
    familia: FamiliaCurvaUnica
    plazoDias: int
    tir: float
    subaDelDolar: float


class DolarEquilibrio(BaseModel):
    instrumentos: list[PuntoDolarEquilibrio]
    dolarMep: Optional[float] = None
    dolarMepFecha: Optional[date] = None
    dolarCcl: Optional[float] = None
    dolarCclFecha: Optional[date] = None


class PuntoInflacion(BaseModel):
    fecha: date
    mensual: Optional[float] = None
    interanual: Optional[float] = None


class InflacionOut(BaseModel):
    serie: list[PuntoInflacion]
    inflacionEsperadaAnual: Optional[float] = None
    inflacionEsperadaFecha: Optional[date] = None


class PuntoInflacionEquilibrio(BaseModel):
    ticker: str
    nombre: str
    plazoDias: int
    tirReal: float
    tasaFija: float
    inflacionEquilibrioAnual: float
    inflacionEquilibrioMensual: float


class InflacionEquilibrio(BaseModel):
    bonos: list[PuntoInflacionEquilibrio]
    inflacionMensualUltima: Optional[float] = None
    inflacionMensualMes: Optional[str] = None
    inflacionEsperadaAnual: Optional[float] = None
    instrumentosTasaFija: int = 0
    r2: Optional[float] = None


class PuntoDolares(BaseModel):
    fecha: date
    mep: Optional[float] = None
    ccl: Optional[float] = None
    oficial: Optional[float] = None


class SensibilidadBono(BaseModel):
    ticker: str
    nombre: str
    duration: Optional[float] = None
    tir: Optional[float] = None
    porCada100pb: float
    r2: float
    observaciones: int


class SensibilidadRiesgoPais(BaseModel):
    bonos: list[SensibilidadBono]
    desde: date
    hasta: date
