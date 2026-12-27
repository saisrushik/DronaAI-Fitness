from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import settings
from app.core.proxy import via_proxy
from app.db.models import Base

# Alembic Config object
config = context.config

# Alembic's config is configparser-based, so URL-encoded passwords need their % escaped.
sync_url = via_proxy(settings.DATABASE_URL_SYNC, settings.OUTBOUND_PROXY)
config.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# The schemas the models live in: the default one (None) and the app's own, such as "chat".
OUR_SCHEMAS = {table.schema for table in target_metadata.tables.values()}


def _is_ours(name: str | None, type_: str, parent_names: dict) -> bool:
    """Keeps `alembic check` and autogenerate to the app's schemas. Without `include_schemas`
    they see only the default schema and report every table elsewhere as missing. With it,
    they would also see the database's other schemas (Supabase has `auth`, `storage` and
    more) and offer to drop them, so those are left out here."""
    return name in OUR_SCHEMAS if type_ == "schema" else True


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_name=_is_ours,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
