from alembic import context
from mingjian.config import settings
from mingjian.db import Base, engine

config = context.config
config.set_main_option("sqlalchemy.url", settings().resolved_database_url.replace("%", "%%"))


def run_migrations():
    if context.is_offline_mode():
        context.configure(
            url=settings().resolved_database_url, target_metadata=Base.metadata, literal_binds=True
        )
        with context.begin_transaction():
            context.run_migrations()
    else:
        with engine().connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()


run_migrations()
