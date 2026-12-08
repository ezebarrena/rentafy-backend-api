"""Registration, login, personal data and investor profile endpoints."""

import secrets
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from sqlalchemy.orm import Session

from .. import codigos, email_templates, emailing
from ..config import GOOGLE_CLIENT_ID, PLAN_SWITCH_HABILITADO, VERSION_TERMINOS
from ..deps import es_admin, get_current_user, get_db_no_financiera
from ..models_no_financiera import (
    AvatarUsuario,
    CodigoEmail,
    ConsentimientoUsuario,
    Notificacion,
    PerfilInversorHistorial,
    PlanUsuario,
    PlazoInversionHistorial,
    Usuario,
)
from ..planes import LIMITE_FAVORITOS, PLAN_CASUAL, plan_de
from ..schemas import (
    CONFIRMACION_ELIMINAR_CUENTA,
    CambiarPasswordIn,
    EliminarCuentaIn,
    EmailIn,
    MensajeOut,
    RestablecerPasswordIn,
    VerificarEmailIn,
    GoogleLogin,
    PerfilInversorUpdate,
    MAX_AVATAR,
    MAX_NOMBRE,
    PlanCambiadoOut,
    PlanUpdate,
    PlazoInversionUpdate,
    TokenOut,
    UsuarioLogin,
    UsuarioNombreUpdate,
    UsuarioOut,
    UsuarioRegistro,
)
from ..security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

EMAIL_NO_VERIFICADO = "EMAIL_NO_VERIFICADO"


def _perfil_vigente(usuario: Usuario) -> str:
    if not usuario.perfiles:
        return "moderado"
    return max(usuario.perfiles, key=lambda p: p.actualizado_en).perfil


def _plazo_vigente(usuario: Usuario) -> str:
    if not usuario.plazos:
        return "mediano"
    return max(usuario.plazos, key=lambda p: p.actualizado_en).plazo


def _perfil_configurado(usuario: Usuario) -> bool:
    """Whether the user already set up their profile."""
    return len(usuario.perfiles) > 1 or len(usuario.plazos) > 1


def _mandar_codigo(tareas: BackgroundTasks, db: Session, usuario: Usuario, proposito: str) -> None:
    """Issues a code and emails it in the background."""
    codigo = codigos.emitir(db, usuario, proposito)
    if codigo is None:
        return
    armar = email_templates.mail_verificacion if proposito == codigos.VERIFICACION else email_templates.mail_reset
    asunto, html, texto = armar(usuario.nombre, codigo)
    tareas.add_task(emailing.enviar, usuario.email, asunto, html, texto)


def _avisar_cambio_de_password(tareas: BackgroundTasks, usuario: Usuario) -> None:
    asunto, html, texto = email_templates.mail_password_cambiada(usuario.nombre)
    tareas.add_task(emailing.enviar, usuario.email, asunto, html, texto)


def _to_out(usuario: Usuario) -> UsuarioOut:
    return UsuarioOut(
        id=usuario.id,
        nombre=usuario.nombre,
        apellido=usuario.apellido,
        email=usuario.email,
        perfilInversor=_perfil_vigente(usuario),
        plazoInversion=_plazo_vigente(usuario),
        esAdmin=es_admin(usuario),
        plan=plan_de(usuario),
        avatar=usuario.avatar_registro.avatar if usuario.avatar_registro is not None else None,
        perfilConfigurado=_perfil_configurado(usuario),
    )


CONSENTIMIENTO_REQUERIDO = "CONSENTIMIENTO_REQUERIDO"


def _registrar_consentimiento(db: Session, usuario: Usuario) -> None:
    """Records the accepted terms version."""
    if usuario.consentimiento is None:
        db.add(ConsentimientoUsuario(usuario_id=usuario.id, version=VERSION_TERMINOS, aceptado_en=datetime.utcnow()))
    else:
        usuario.consentimiento.version = VERSION_TERMINOS
        usuario.consentimiento.aceptado_en = datetime.utcnow()


@router.post("/registro", response_model=UsuarioOut, status_code=status.HTTP_201_CREATED)
def registrar(datos: UsuarioRegistro, tareas: BackgroundTasks, db: Session = Depends(get_db_no_financiera)):
    """Creates the account and emails a verification code."""
    if not datos.aceptaTerminos:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Para crear tu cuenta tenés que aceptar la Política de Privacidad y los Términos.")
    existente = db.query(Usuario).filter(Usuario.email == datos.email).first()
    if existente is not None:
        if not codigos.pendiente(db, existente, codigos.VERIFICACION):
            raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una cuenta con ese correo electrónico")
        existente.nombre = datos.nombre
        existente.apellido = datos.apellido
        existente.password_hash = hash_password(datos.password)
        _registrar_consentimiento(db, existente)
        db.commit()
        _mandar_codigo(tareas, db, existente, codigos.VERIFICACION)
        return _to_out(existente)

    usuario = Usuario(
        nombre=datos.nombre,
        apellido=datos.apellido,
        email=datos.email,
        password_hash=hash_password(datos.password),
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)

    db.add(PerfilInversorHistorial(usuario_id=usuario.id, perfil="moderado"))
    db.add(PlazoInversionHistorial(usuario_id=usuario.id, plazo="mediano"))
    _registrar_consentimiento(db, usuario)
    db.commit()
    db.refresh(usuario)
    _mandar_codigo(tareas, db, usuario, codigos.VERIFICACION)
    return _to_out(usuario)


@router.post("/login", response_model=TokenOut)
def login(datos: UsuarioLogin, db: Session = Depends(get_db_no_financiera)):
    usuario = db.query(Usuario).filter(Usuario.email == datos.email).first()
    if usuario is None or not verify_password(datos.password, usuario.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Correo electrónico o contraseña inválidos")
    if codigos.pendiente(db, usuario, codigos.VERIFICACION):
        raise HTTPException(status.HTTP_403_FORBIDDEN, EMAIL_NO_VERIFICADO)
    return TokenOut(accessToken=create_access_token(usuario.email))


@router.post("/google", response_model=TokenOut)
def login_google(datos: GoogleLogin, db: Session = Depends(get_db_no_financiera)):
    """Login or sign-up with a Google ID token."""
    try:
        payload = google_id_token.verify_oauth2_token(datos.idToken, google_requests.Request(), GOOGLE_CLIENT_ID)
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token de Google inválido") from exc

    usuario = db.query(Usuario).filter(Usuario.sso_id == payload["sub"]).first()
    if usuario is None:
        usuario = db.query(Usuario).filter(Usuario.email == payload["email"]).first()
        if usuario is not None:
            usuario.sso_id = payload["sub"]
        else:
            if not datos.aceptaTerminos:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, CONSENTIMIENTO_REQUERIDO)
            usuario = Usuario(
                nombre=payload.get("given_name", "")[:MAX_NOMBRE],
                apellido=payload.get("family_name", "")[:MAX_NOMBRE],
                email=payload["email"],
                password_hash=hash_password(secrets.token_urlsafe(32)),
                sso_id=payload["sub"],
            )
            db.add(usuario)
            db.commit()
            db.refresh(usuario)
            db.add(PerfilInversorHistorial(usuario_id=usuario.id, perfil="moderado"))
            db.add(PlazoInversionHistorial(usuario_id=usuario.id, plazo="mediano"))
            _registrar_consentimiento(db, usuario)
        db.commit()
        db.refresh(usuario)

    if payload.get("email_verified") and codigos.pendiente(db, usuario, codigos.VERIFICACION):
        codigos.descartar(db, usuario, codigos.VERIFICACION)

    return TokenOut(accessToken=create_access_token(usuario.email))


@router.post("/verificar-email", response_model=TokenOut)
def verificar_email(datos: VerificarEmailIn, db: Session = Depends(get_db_no_financiera)):
    """Confirms the email and starts the session."""
    usuario = db.query(Usuario).filter(Usuario.email == datos.email).first()
    if usuario is None or not codigos.verificar(db, usuario, codigos.VERIFICACION, datos.codigo):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El código es incorrecto o venció. Pedí uno nuevo.")
    return TokenOut(accessToken=create_access_token(usuario.email))


@router.post("/reenviar-codigo", response_model=MensajeOut)
def reenviar_codigo(datos: EmailIn, tareas: BackgroundTasks, db: Session = Depends(get_db_no_financiera)):
    """Resends the verification code; same response whether the account exists."""
    usuario = db.query(Usuario).filter(Usuario.email == datos.email).first()
    if usuario is not None and codigos.pendiente(db, usuario, codigos.VERIFICACION):
        _mandar_codigo(tareas, db, usuario, codigos.VERIFICACION)
    return MensajeOut(mensaje="Si hay una cuenta esperando confirmación con ese correo, te mandamos un código nuevo.")


@router.post("/olvide-password", response_model=MensajeOut)
def olvide_password(datos: EmailIn, tareas: BackgroundTasks, db: Session = Depends(get_db_no_financiera)):
    """Emails a password reset code; same response whether the account exists."""
    usuario = db.query(Usuario).filter(Usuario.email == datos.email).first()
    if usuario is not None:
        _mandar_codigo(tareas, db, usuario, codigos.RESET)
    return MensajeOut(mensaje="Si hay una cuenta con ese correo, te mandamos un código para restablecer la contraseña.")


@router.post("/restablecer-password", response_model=TokenOut)
def restablecer_password(datos: RestablecerPasswordIn, tareas: BackgroundTasks, db: Session = Depends(get_db_no_financiera)):
    """Resets the password with the code and starts the session."""
    usuario = db.query(Usuario).filter(Usuario.email == datos.email).first()
    if usuario is None or not codigos.verificar(db, usuario, codigos.RESET, datos.codigo):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El código es incorrecto o venció. Pedí uno nuevo.")
    usuario.password_hash = hash_password(datos.password)
    db.commit()
    codigos.descartar(db, usuario, codigos.VERIFICACION)
    _avisar_cambio_de_password(tareas, usuario)
    return TokenOut(accessToken=create_access_token(usuario.email))


@router.put("/me/password", response_model=MensajeOut)
def cambiar_password(
    datos: CambiarPasswordIn,
    tareas: BackgroundTasks,
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db_no_financiera),
):
    """Changes the password, requiring the current one."""
    if not verify_password(datos.passwordActual, usuario.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "La contraseña actual no es correcta.")
    usuario.password_hash = hash_password(datos.passwordNueva)
    db.commit()
    _avisar_cambio_de_password(tareas, usuario)
    return MensajeOut(mensaje="Listo, cambiamos tu contraseña.")


@router.delete("/me", response_model=MensajeOut)
def eliminar_cuenta(
    datos: EliminarCuentaIn,
    usuario: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db_no_financiera),
):
    """Deletes the account and all user data."""
    if datos.confirmacion.strip().upper() != CONFIRMACION_ELIMINAR_CUENTA:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Para eliminar tu cuenta escribí {CONFIRMACION_ELIMINAR_CUENTA}.")
    db.query(Notificacion).filter(Notificacion.usuario_id == usuario.id).delete(synchronize_session=False)
    db.query(CodigoEmail).filter(CodigoEmail.usuario_id == usuario.id).delete(synchronize_session=False)
    db.query(ConsentimientoUsuario).filter(ConsentimientoUsuario.usuario_id == usuario.id).delete(synchronize_session=False)
    db.delete(usuario)
    db.commit()
    return MensajeOut(mensaje="Eliminamos tu cuenta y todos tus datos.")


@router.get("/me", response_model=UsuarioOut)
def me(usuario: Usuario = Depends(get_current_user)):
    return _to_out(usuario)


@router.put("/me/nombre", response_model=UsuarioOut)
def actualizar_nombre(
    datos: UsuarioNombreUpdate, usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db_no_financiera)
):
    """Updates name and avatar."""
    usuario.nombre = datos.nombre
    usuario.apellido = datos.apellido
    if "avatar" in datos.model_fields_set:
        avatar = (datos.avatar or "").strip()
        if len(avatar) > MAX_AVATAR:
            raise HTTPException(422, f"El avatar puede tener hasta {MAX_AVATAR} caracteres")
        if any(c in "<>&\"" or not c.isprintable() for c in avatar):
            raise HTTPException(422, "El avatar no puede tener símbolos como < > & \" ni caracteres de control")
        registro = usuario.avatar_registro
        if not avatar:
            if registro is not None:
                db.delete(registro)
        elif registro is None:
            db.add(AvatarUsuario(usuario_id=usuario.id, avatar=avatar))
        else:
            registro.avatar = avatar
            registro.actualizado_en = datetime.utcnow()
    db.commit()
    db.refresh(usuario)
    return _to_out(usuario)


@router.put("/me/perfil-inversor", response_model=UsuarioOut)
def actualizar_perfil_inversor(
    datos: PerfilInversorUpdate, usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db_no_financiera)
):
    db.add(PerfilInversorHistorial(usuario_id=usuario.id, perfil=datos.perfil))
    db.commit()
    db.refresh(usuario)
    return _to_out(usuario)


@router.put("/me/plan", response_model=PlanCambiadoOut)
def actualizar_plan(
    datos: PlanUpdate, usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db_no_financiera)
):
    """Test switch between Casual and Pro plans."""
    if not PLAN_SWITCH_HABILITADO:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "El cambio de plan no está habilitado")
    registro = usuario.plan_registro
    if registro is None:
        db.add(PlanUsuario(usuario_id=usuario.id, plan=datos.plan))
    else:
        registro.plan = datos.plan
        registro.actualizado_en = datetime.utcnow()
    quitados = 0
    if datos.plan == PLAN_CASUAL:
        ordenados = sorted(usuario.favoritos, key=lambda f: (f.creado_en, f.id))
        for sobrante in ordenados[LIMITE_FAVORITOS[PLAN_CASUAL]:]:
            db.delete(sobrante)
            quitados += 1
    db.commit()
    db.refresh(usuario)
    return PlanCambiadoOut(**_to_out(usuario).model_dump(), favoritosQuitados=quitados)


@router.put("/me/plazo-inversion", response_model=UsuarioOut)
def actualizar_plazo_inversion(
    datos: PlazoInversionUpdate, usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db_no_financiera)
):
    db.add(PlazoInversionHistorial(usuario_id=usuario.id, plazo=datos.plazo))
    db.commit()
    db.refresh(usuario)
    return _to_out(usuario)
