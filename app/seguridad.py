"""Per-IP rate limiting and security headers middleware."""

import logging
import threading
import time
from collections import deque

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import config

logger = logging.getLogger("rentafy.seguridad")

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
RUTAS_DE_ACCESO = {
    ("POST", "/auth/login"),
    ("POST", "/auth/registro"),
    ("POST", "/auth/google"),
    ("POST", "/auth/verificar-email"),
    ("POST", "/auth/reenviar-codigo"),
    ("POST", "/auth/olvide-password"),
    ("POST", "/auth/restablecer-password"),
}
RUTAS_SIN_CSP = ("/docs", "/redoc", "/openapi.json")
MAX_CLAVES = 50_000

CABECERAS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
CSP_API = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"


class Limitador:
    """Sliding window request counter."""

    def __init__(self, ventana: float):
        self.ventana = ventana
        self._golpes: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._ultima_limpieza = time.monotonic()

    def permitir(self, clave: str, limite: int, ahora: float | None = None) -> tuple[bool, float]:
        """Returns (allowed, seconds to retry)."""
        ahora = time.monotonic() if ahora is None else ahora
        corte = ahora - self.ventana
        with self._lock:
            self._limpiar(ahora, corte)
            golpes = self._golpes.setdefault(clave, deque())
            while golpes and golpes[0] <= corte:
                golpes.popleft()
            if len(golpes) >= limite:
                return False, max(golpes[0] + self.ventana - ahora, 1.0)
            golpes.append(ahora)
            return True, 0.0

    def _limpiar(self, ahora: float, corte: float) -> None:
        if ahora - self._ultima_limpieza < self.ventana and len(self._golpes) < MAX_CLAVES:
            return
        self._ultima_limpieza = ahora
        for clave in [k for k, g in self._golpes.items() if not g or g[-1] <= corte]:
            del self._golpes[clave]
        if len(self._golpes) >= MAX_CLAVES:
            for clave in list(self._golpes)[: MAX_CLAVES // 10]:
                del self._golpes[clave]


def ip_cliente(request: Request) -> str | None:
    """Real client IP, or None if unknown."""
    par = request.client.host if request.client else None
    if par is None:
        return None
    if par not in LOOPBACK:
        return par
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()
    reenviado = request.headers.get("x-forwarded-for")
    if reenviado:
        return reenviado.split(",")[-1].strip()
    return None


def es_ruta_de_acceso(metodo: str, ruta: str) -> bool:
    return (metodo.upper(), ruta.rstrip("/") or "/") in RUTAS_DE_ACCESO


class SeguridadMiddleware:
    def __init__(self, app: ASGIApp, limitador: Limitador | None = None):
        self.app = app
        self.limitador = limitador or Limitador(config.RATE_LIMIT_VENTANA_SEG)
        self._avisado = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        ruta = request.url.path
        bloqueo = self._revisar(request, ruta)
        if bloqueo is not None:
            respuesta = JSONResponse(
                {"detail": "Hiciste demasiadas solicitudes en poco tiempo. Esperá un momento y volvé a intentar."},
                status_code=429,
                headers={"Retry-After": str(int(bloqueo) + 1)},
            )

            async def enviar_bloqueo(mensaje):
                if mensaje["type"] == "http.response.start":
                    mensaje["headers"] = list(mensaje.get("headers", [])) + _cabeceras(ruta)
                await send(mensaje)

            await respuesta(scope, receive, enviar_bloqueo)
            return

        async def enviar(mensaje):
            if mensaje["type"] == "http.response.start":
                mensaje["headers"] = list(mensaje.get("headers", [])) + _cabeceras(ruta)
            await send(mensaje)

        await self.app(scope, receive, enviar)

    def _revisar(self, request: Request, ruta: str) -> float | None:
        """Seconds to wait if the request must be rejected."""
        if not config.RATE_LIMIT_ENABLED or request.method == "OPTIONS" or ruta == "/":
            return None
        ip = ip_cliente(request)
        if ip is None:
            ip_es_loopback = request.client is not None and request.client.host in LOOPBACK
            if ip_es_loopback and config.RATE_LIMIT_LOOPBACK:
                ip = request.client.host  # type: ignore[union-attr]
            else:
                if not self._avisado:
                    self._avisado = True
                    logger.warning("Solicitud por loopback sin X-Real-IP ni X-Forwarded-For: no se limita. ¿nginx envía esas cabeceras?")
                return None
        if es_ruta_de_acceso(request.method, ruta):
            ok, espera = self.limitador.permitir(f"acceso:{ip}", config.RATE_LIMIT_ACCESO)
            if not ok:
                logger.warning("Límite de acceso superado por %s en %s", ip, ruta)
                return espera
        ok, espera = self.limitador.permitir(f"general:{ip}", config.RATE_LIMIT_GENERAL)
        return None if ok else espera


def _cabeceras(ruta: str) -> list[tuple[bytes, bytes]]:
    pares = dict(CABECERAS)
    if not ruta.startswith(RUTAS_SIN_CSP):
        pares["Content-Security-Policy"] = CSP_API
    return [(k.lower().encode(), v.encode()) for k, v in pares.items()]
