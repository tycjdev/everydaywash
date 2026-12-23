from alembic import context
from sqlalchemy import create_engine, pool

from foldwell import models  # noqa: F401  (registers tables)
from foldwell.config import get_settings
from foldwell.db import Base

# Migrations run as the connecting (owner) user, not the app role, so they can create tables and policies.


def run() -> None:
    connectable = create_engine(get_settings().database_url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
