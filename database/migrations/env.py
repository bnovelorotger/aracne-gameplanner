import os
from logging.config import fileConfig

from alembic import context
from nexus_data_core.models import Base
from nexus_data_core.storage.targets import TargetError, validate_migration_connection, validate_migration_url
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Connection, make_url

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata
arguments = context.get_x_argument(as_dictionary=True)
connection = config.attributes.get("connection")
purpose = config.attributes.get("target_purpose") or arguments.get("target", "")
expected = config.attributes.get("target_path")
raw_url = arguments.get("url") or os.environ.get("NEXUS_MIGRATION_DATABASE_URL")
if connection is None and not raw_url:
    raise TargetError("Alembic requires an explicit migration URL or bound connection")
url = connection.engine.url if connection is not None else make_url(raw_url)


def run_migrations_offline() -> None:
    validate_migration_url(url, purpose, expected)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def migrate(connection: Connection) -> None:
    validate_migration_connection(connection, purpose, expected)
    if connection.dialect.name == "sqlite":
        # SQLite batch migrations rebuild referenced tables. Disable enforcement
        # outside the transaction and verify the whole graph before committing.
        original = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            connection.exec_driver_sql("BEGIN")
            run_online_migrations(connection)
            if connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
                raise RuntimeError("SQLite migration would leave foreign key violations")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.exec_driver_sql(f"PRAGMA foreign_keys={int(original)}")
            connection.commit()
        return
    run_online_migrations(connection)


def run_online_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    if connection is not None:
        migrate(connection)
        return
    if purpose not in {"development", "disposable"}:
        raise TargetError("Command-line migrations require a development or disposable target")
    validate_migration_url(url, purpose)
    connectable = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    try:
        with connectable.connect() as selected_connection:
            migrate(selected_connection)
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
