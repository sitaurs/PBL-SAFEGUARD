from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from safeguard.config import get_settings
from safeguard.db import normalize_url
from safeguard.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Same loader as API/worker/CLI: process environment first, then backend/.env (or $SG_ENV_FILE).
url = get_settings().database_url


def run_migrations_online():
    engine = create_engine(normalize_url(url))
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
