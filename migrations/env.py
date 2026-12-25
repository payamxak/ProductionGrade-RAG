from alembic import context

from atlasrag.config import Settings
from atlasrag.db.models import Base
from atlasrag.db.session import make_engine


def run_migrations() -> None:
    url = context.config.attributes.get("database_url") or Settings().database_url
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
