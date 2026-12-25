from alembic import context
from sqlalchemy import create_engine

from app.db import database_url

url = database_url().replace("postgresql://", "postgresql+psycopg://", 1)

def run_online(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif context.config.attributes.get("connection") is not None:
    run_online(context.config.attributes["connection"])
else:
    with create_engine(url).connect() as connection:
        run_online(connection)

