"""Financial database models."""

from datetime import datetime, date

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import BaseFinanciera


class Instrumento(BaseFinanciera):
    __tablename__ = "instrumentos"

    ticker: Mapped[str] = mapped_column(String(20), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(200))
    tipo: Mapped[str] = mapped_column(String(20))
    subtipo: Mapped[str | None] = mapped_column(String(50), nullable=True)
    moneda: Mapped[str] = mapped_column(String(3))
    emisor: Mapped[str] = mapped_column(String(200))
    legislacion: Mapped[str | None] = mapped_column(String(30), nullable=True)
    par_legislacion: Mapped[str | None] = mapped_column(String(20), nullable=True)
    vencimiento: Mapped[date] = mapped_column(Date)
    riesgo: Mapped[str] = mapped_column(String(10))
    liquidez: Mapped[str] = mapped_column(String(10))
    resumen: Mapped[str] = mapped_column(String(500), default="")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)

    cotizaciones: Mapped[list["Cotizacion"]] = relationship(
        back_populates="instrumento", cascade="all, delete-orphan"
    )
    flujos: Mapped[list["FlujoFondo"]] = relationship(back_populates="instrumento", cascade="all, delete-orphan")
    scores: Mapped[list["Scoring"]] = relationship(back_populates="instrumento", cascade="all, delete-orphan")


class Cotizacion(BaseFinanciera):
    """Raw and computed market data per instrument and date."""

    __tablename__ = "cotizaciones"
    __table_args__ = (Index("ix_cotizaciones_ticker_fecha", "instrumento_ticker", "fecha"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrumento_ticker: Mapped[str] = mapped_column(ForeignKey("instrumentos.ticker"))
    fecha: Mapped[date] = mapped_column(Date)
    precio: Mapped[float] = mapped_column(Float)
    variacion: Mapped[float] = mapped_column(Float)
    volumen: Mapped[float] = mapped_column(Float)
    operaciones: Mapped[int] = mapped_column(Integer)
    tir: Mapped[float | None] = mapped_column(Float, nullable=True)
    tir_sufijo: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tna: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    plazo_residual: Mapped[float | None] = mapped_column(Float, nullable=True)
    paridad: Mapped[float | None] = mapped_column(Float, nullable=True)
    precio_stale: Mapped[bool] = mapped_column(Boolean, default=False)

    instrumento: Mapped["Instrumento"] = relationship(back_populates="cotizaciones")


class FlujoFondo(BaseFinanciera):
    __tablename__ = "flujos_fondos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrumento_ticker: Mapped[str] = mapped_column(ForeignKey("instrumentos.ticker"))
    fecha: Mapped[date] = mapped_column(Date)
    tipo: Mapped[str] = mapped_column(String(30))
    importe: Mapped[float] = mapped_column(Float)

    instrumento: Mapped["Instrumento"] = relationship(back_populates="flujos")


class Modelo(BaseFinanciera):
    """Version of the scoring model."""

    __tablename__ = "modelos"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    publicado_en: Mapped[date] = mapped_column(Date)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)

    scores: Mapped[list["Scoring"]] = relationship(back_populates="modelo")
    pesos: Mapped[list["PesoPerfil"]] = relationship(back_populates="modelo", cascade="all, delete-orphan")


PLACEHOLDER_MODELO_ID = "placeholder-aleatorio"


class Scoring(BaseFinanciera):
    """The four factors computed by the AI service."""

    __tablename__ = "scoring"
    __table_args__ = (Index("ix_scoring_ticker_fecha_calculo", "instrumento_ticker", "fecha_calculo"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrumento_ticker: Mapped[str] = mapped_column(ForeignKey("instrumentos.ticker"))
    modelo_id: Mapped[str] = mapped_column(ForeignKey("modelos.id"))
    fecha_calculo: Mapped[date] = mapped_column(Date)
    rendimiento: Mapped[float | None] = mapped_column(Float, nullable=True)
    riesgo: Mapped[float] = mapped_column(Float)
    liquidez: Mapped[float] = mapped_column(Float)
    estabilidad: Mapped[float | None] = mapped_column(Float, nullable=True)
    rendimiento_detalle: Mapped[str | None] = mapped_column(String(300), nullable=True)
    riesgo_detalle: Mapped[str] = mapped_column(String(300), default="")
    liquidez_detalle: Mapped[str] = mapped_column(String(300), default="")
    estabilidad_detalle: Mapped[str] = mapped_column(String(300), default="")

    instrumento: Mapped["Instrumento"] = relationship(back_populates="scores")
    modelo: Mapped["Modelo"] = relationship(back_populates="scores")


class PesoPerfil(BaseFinanciera):
    """Factor weights per investor profile."""

    __tablename__ = "pesos_perfil"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    modelo_id: Mapped[str] = mapped_column(ForeignKey("modelos.id"))
    perfil: Mapped[str] = mapped_column(String(20))
    w_rendimiento: Mapped[float] = mapped_column(Float)
    w_riesgo: Mapped[float] = mapped_column(Float)
    w_liquidez: Mapped[float] = mapped_column(Float)
    w_estabilidad: Mapped[float] = mapped_column(Float)

    modelo: Mapped["Modelo"] = relationship(back_populates="pesos")


class FuenteDatos(BaseFinanciera):
    __tablename__ = "fuentes_datos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(100))
    ultima_actualizacion: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class IndicadorMacro(BaseFinanciera):
    """Cache of single-value macro indicators."""

    __tablename__ = "indicadores_macro"

    nombre: Mapped[str] = mapped_column(String(50), primary_key=True)
    valor: Mapped[float] = mapped_column(Float)
    fecha: Mapped[date] = mapped_column(Date)


class IndicadorMercadoCache(BaseFinanciera):
    """Cache of the dashboard indicator cards."""

    __tablename__ = "indicadores_mercado_cache"

    label: Mapped[str] = mapped_column(String(50), primary_key=True)
    valor: Mapped[str] = mapped_column(String(50))
    variacion: Mapped[str] = mapped_column(String(50))
    tendencia: Mapped[str] = mapped_column(String(10))
    detalle: Mapped[str | None] = mapped_column(String(50), nullable=True)
    fecha: Mapped[date] = mapped_column(Date)


class Caucion(BaseFinanciera):
    """Daily peso repo rate by term."""

    __tablename__ = "cauciones"
    __table_args__ = (Index("ix_cauciones_fecha_plazo", "fecha", "plazo_dias", unique=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fecha: Mapped[date] = mapped_column(Date)
    plazo_dias: Mapped[int] = mapped_column(Integer)
    tna: Mapped[float] = mapped_column(Float)
    estimado: Mapped[bool] = mapped_column(Boolean, default=False)


class CalificacionCrediticia(BaseFinanciera):
    """Credit rating per issuer."""

    __tablename__ = "calificaciones_credito"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    emisor: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    agencia: Mapped[str] = mapped_column(String(40))
    rating_letra: Mapped[str] = mapped_column(String(20))
    rating_numerico: Mapped[float] = mapped_column(Float)
    fecha_actualizacion: Mapped[date] = mapped_column(Date)
    fuente_url: Mapped[str] = mapped_column(String(300), default="")


class SerieReferencia(BaseFinanciera):
    """Daily history of the benchmark series."""

    __tablename__ = "series_referencia"

    nombre: Mapped[str] = mapped_column(String(20), primary_key=True)
    fecha: Mapped[date] = mapped_column(Date, primary_key=True)
    valor: Mapped[float] = mapped_column(Float)
