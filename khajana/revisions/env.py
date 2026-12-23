from alembic import context

context.configure(connection=context.config.attributes['connection'], version_table='khajana_revision')
context.run_migrations()
