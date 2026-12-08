import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL_FINANCIERA = os.getenv(
    "DATABASE_URL_FINANCIERA", "postgresql+psycopg2://postgres:postgres@localhost:5432/rentafy_financiera"
)
DATABASE_URL_NO_FINANCIERA = os.getenv(
    "DATABASE_URL_NO_FINANCIERA", "postgresql+psycopg2://postgres:postgres@localhost:5432/rentafy_no_financiera"
)
JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")

ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}

VERSION_TERMINOS = os.getenv("VERSION_TERMINOS", "2026-10")
PLAN_SWITCH_HABILITADO = os.getenv("PLAN_SWITCH_HABILITADO", "true").strip().lower() not in ("0", "false", "no")

PLAN_POR_DEFECTO = "pro" if os.getenv("PLAN_POR_DEFECTO", "pro").strip().lower() == "pro" else "casual"

IA_SERVICE_URL = os.getenv("IA_SERVICE_URL", "http://localhost:8090")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
EMAIL_REMITENTE = os.getenv("EMAIL_REMITENTE", SMTP_USER)
EMAIL_REMITENTE_NOMBRE = os.getenv("EMAIL_REMITENTE_NOMBRE", "Rentafy")
APP_URL = os.getenv("APP_URL", "https://rentafy-app.com.ar").rstrip("/")

RATE_LIMIT_ENABLED = os.getenv("RATE_LIMIT_ENABLED", "1") != "0"
RATE_LIMIT_VENTANA_SEG = int(os.getenv("RATE_LIMIT_VENTANA_SEG", "60"))
RATE_LIMIT_GENERAL = int(os.getenv("RATE_LIMIT_GENERAL", "300"))
RATE_LIMIT_ACCESO = int(os.getenv("RATE_LIMIT_ACCESO", "10"))
RATE_LIMIT_LOOPBACK = os.getenv("RATE_LIMIT_LOOPBACK", "0") == "1"

SCORE_AJUSTE_HORIZONTE = os.getenv("SCORE_AJUSTE_HORIZONTE", "1").strip().lower() not in ("0", "false", "no")

MOSTRAR_SCORE_PLACEHOLDER = os.getenv("MOSTRAR_SCORE_PLACEHOLDER", "0").strip().lower() in ("1", "true", "si", "sí", "yes")
