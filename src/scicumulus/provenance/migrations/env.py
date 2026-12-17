"""Alembic environment: migrations always run on a connection given by scicumulus.provenance."""

from alembic import context

from scicumulus.provenance.tables import CATALOG, metadata

connection = context.config.attributes["connection"]
context.configure(
    connection=connection,
    target_metadata=metadata,
    version_table_schema=CATALOG,
    render_as_batch=connection.dialect.name == "sqlite",
)
with context.begin_transaction():
    context.run_migrations()
