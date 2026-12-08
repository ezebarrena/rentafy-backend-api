"""Non-financial database models."""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import BaseNoFinanciera


class Usuario(BaseNoFinanciera):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    apellido: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    sso_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    perfiles: Mapped[list["PerfilInversorHistorial"]] = relationship(
        back_populates="usuario", cascade="all, delete-orphan"
    )
    plazos: Mapped[list["PlazoInversionHistorial"]] = relationship(
        back_populates="usuario", cascade="all, delete-orphan"
    )
    favoritos: Mapped[list["Favorito"]] = relationship(back_populates="usuario", cascade="all, delete-orphan")
    plan_registro: Mapped["PlanUsuario | None"] = relationship(back_populates="usuario", uselist=False, cascade="all, delete-orphan")
    avatar_registro: Mapped["AvatarUsuario | None"] = relationship(back_populates="usuario", uselist=False, cascade="all, delete-orphan")
    consentimiento: Mapped["ConsentimientoUsuario | None"] = relationship(back_populates="usuario", uselist=False, cascade="all, delete-orphan")


class PerfilInversorHistorial(BaseNoFinanciera):
    """Investor profile history; the latest row is current."""

    __tablename__ = "perfiles_inversor"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    perfil: Mapped[str] = mapped_column(String(20))
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    usuario: Mapped["Usuario"] = relationship(back_populates="perfiles")


class PlazoInversionHistorial(BaseNoFinanciera):
    """Investment horizon history."""

    __tablename__ = "plazos_inversion"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    plazo: Mapped[str] = mapped_column(String(20))
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    usuario: Mapped["Usuario"] = relationship(back_populates="plazos")


class Favorito(BaseNoFinanciera):
    __tablename__ = "favoritos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    instrumento_ticker: Mapped[str] = mapped_column(String(20))
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    usuario: Mapped["Usuario"] = relationship(back_populates="favoritos")


class CodigoEmail(BaseNoFinanciera):
    """One-time emailed code, one row per user and purpose."""

    __tablename__ = "codigos_email"
    __table_args__ = (UniqueConstraint("usuario_id", "proposito", name="uq_codigo_usuario_proposito"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"))
    proposito: Mapped[str] = mapped_column(String(20))
    codigo_hash: Mapped[str] = mapped_column(String(64))
    expira_en: Mapped[datetime] = mapped_column(DateTime)
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    enviado_en: Mapped[datetime] = mapped_column(DateTime)


class PlanUsuario(BaseNoFinanciera):
    """User plan (casual or pro); no row means the default plan."""

    __tablename__ = "planes_usuario"

    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    plan: Mapped[str] = mapped_column(String(10), default="casual")
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    usuario: Mapped["Usuario"] = relationship(back_populates="plan_registro")


class Notificacion(BaseNoFinanciera):
    """Notification for a Pro user."""

    __tablename__ = "notificaciones"
    __table_args__ = (
        UniqueConstraint("usuario_id", "clave", name="uq_notificacion_usuario_clave"),
        Index("ix_notificaciones_usuario_leida_creada", "usuario_id", "leida_en", "creado_en"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"))
    tipo: Mapped[str] = mapped_column(String(20))
    ticker: Mapped[str] = mapped_column(String(20))
    titulo: Mapped[str] = mapped_column(String(160))
    mensaje: Mapped[str] = mapped_column(Text, default="")
    fecha_evento: Mapped[date | None] = mapped_column(Date, nullable=True)
    clave: Mapped[str] = mapped_column(String(120))
    creado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    leida_en: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AvatarUsuario(BaseNoFinanciera):
    """Display name chosen by the user."""

    __tablename__ = "avatares_usuario"

    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    avatar: Mapped[str] = mapped_column(String(10))
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    usuario: Mapped["Usuario"] = relationship(back_populates="avatar_registro")


class ConsentimientoUsuario(BaseNoFinanciera):
    """Accepted terms version and date."""

    __tablename__ = "consentimientos_usuario"

    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[str] = mapped_column(String(20))
    aceptado_en: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    usuario: Mapped["Usuario"] = relationship(back_populates="consentimiento")
