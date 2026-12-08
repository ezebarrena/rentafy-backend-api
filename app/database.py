"""Two engines and declarative bases: financial and non-financial."""

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_URL_FINANCIERA, DATABASE_URL_NO_FINANCIERA

engine_financiera = create_engine(DATABASE_URL_FINANCIERA)
SessionFinanciera = sessionmaker(autocommit=False, autoflush=False, bind=engine_financiera)


class BaseFinanciera(DeclarativeBase):
    pass


engine_no_financiera = create_engine(DATABASE_URL_NO_FINANCIERA)
SessionNoFinanciera = sessionmaker(autocommit=False, autoflush=False, bind=engine_no_financiera)


class BaseNoFinanciera(DeclarativeBase):
    pass
