from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .config import get_settings


def normalize_url(url: str) -> str:
    if url.startswith('postgresql://'):
        return 'postgresql+psycopg://' + url[len('postgresql://'):]
    if url.startswith('postgres://'):
        return 'postgresql+psycopg://' + url[len('postgres://'):]
    return url


@lru_cache
def engine():
    s = get_settings()
    return create_engine(normalize_url(s.database_url), pool_pre_ping=True, pool_size=10, max_overflow=10,
                         connect_args={'connect_timeout': s.dependency_timeout_s})


@lru_cache
def session_factory():
    return sessionmaker(bind=engine(), expire_on_commit=False)


def get_db():
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()
