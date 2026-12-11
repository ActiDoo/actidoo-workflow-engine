# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import datetime
import json
import logging
import uuid
import zlib
from contextlib import contextmanager
from typing import Any, Generator
from urllib import parse

import alembic.config
from asgi_correlation_id.context import correlation_id
from sqlalchemy import TIMESTAMP, Connection, DateTime, MetaData, NullPool, TypeDecorator, Uuid, literal, text
from sqlalchemy.dialects.mysql import LONGBLOB, LONGTEXT
from sqlalchemy.engine import Engine, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, scoped_session
from sqlalchemy.orm.session import sessionmaker

from actidoo_wfe.constants import ALEMBIC_PATH

# load_all_models() is only used dynamically by CLI function, so there's no static dependency to actidoo_wfe.database_models
from actidoo_wfe.database_models import load_all_models
from actidoo_wfe.helpers.wait_for_server import wait_for_server
from actidoo_wfe.settings import Settings

log = logging.getLogger(__name__)


### Setup and Connection
def get_mysql_options(settings: Settings) -> dict:
    if settings.db_ssl_ca:
        return {
            "connect_timeout": 20,
            "ssl": {
                "ca": settings.db_ssl_ca,
            },
            "init_command": "SET SESSION time_zone='+00:00', innodb_lock_wait_timeout=3",
        }
    else:
        return {
            "connect_timeout": 20,
            "init_command": "SET SESSION time_zone='+00:00', innodb_lock_wait_timeout=3",
        }


def setup_db(settings: Settings) -> Engine:
    """Creates the database connection pool and configures the ORM Session"""

    db_uri = get_uri(settings)
    wait(settings)

    # starlette seems to have a threadpool for 50 requests concurrently. we need at least 50 connections for http requests!
    # futhermore, we have a thread executor for background tasks with max 50 threads. each uses at most 1 connection
    # there is also a scheduler worker in the background (currently only 1)
    # max connections = pool_size + max_overflow

    engine = create_engine(
        db_uri,
        pool_size=10,
        max_overflow=150,
        echo=settings.db_echo,
        pool_pre_ping=True,
        pool_recycle=60 * 5,
        pool_timeout=300,
        isolation_level="REPEATABLE READ",
        connect_args=get_mysql_options(settings),
    )

    setup_db_session(engine)

    return engine


def create_null_pool_engine(settings: Settings, isolation_level="REPEATABLE READ"):
    db_uri = get_uri(settings)

    engine = create_engine(
        db_uri,
        echo=settings.db_echo,
        poolclass=NullPool,
        isolation_level=isolation_level,
        connect_args=get_mysql_options(settings),
    )

    return engine


def get_uri(settings: Settings):
    """Composes the database connection string based on the application settings"""
    encoded_password = parse.quote_plus(settings.db_password)
    db_uri = f"{settings.db_driver}://{settings.db_user}:{encoded_password}@{settings.db_host}:{settings.db_port}/{settings.db_name}"
    if settings.db_query:
        db_uri += "?" + settings.db_query
    return db_uri


def get_dsn(settings: Settings):
    encoded_password = parse.quote_plus(settings.db_password)
    db_uri = f"dbname={settings.db_name} user={settings.db_user} password={encoded_password} host={settings.db_host} port={settings.db_port}"
    return db_uri


def wait(settings: Settings):
    """Waits synchronously for the configured database server to be available (reachable via socket)"""
    wait_for_server(settings.db_host, settings.db_port)


### Settings, Metadata, ORM Session

# Recommended naming convention used by Alembic, as various different database
# providers will autogenerate vastly different names making migrations more
# difficult. See: http://alembic.zzzcomputing.com/en/latest/naming.html
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# The SQLAlchemy metadata is a collection of Table objects and their associated schema constructs.
metadata: MetaData = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    """The declarative base for our ORM classes"""

    # All tables implicitly defined by our ORM classes should share this metadata
    metadata = metadata


def _session_local_scopefunc() -> str:
    """This function returns a string which identifies a database session scope. It uses the Correlection-ID of the Request or - if executed outside of a request - generates a random string.
    This leads to having a request-scopes database session (and thus transaction); and the possibility to use the database outside of a request, e.g. in a background task oder app initialization.
    """

    if correlation_id.get() is not None:
        ret: str = str(correlation_id.get())
    else:
        random_id = uuid.uuid4()
        correlation_id.set(str(random_id))
        ret: str = str(random_id)
    return ret


# Factory for creating database sessions
SessionMaker: sessionmaker = sessionmaker(autocommit=False, autoflush=True)

# Factory for creating a new session or returning an active session for the currently active scope. Scope is defined by _session_local_scopefunc.
SessionLocal: scoped_session = scoped_session(
    SessionMaker,
    scopefunc=_session_local_scopefunc,
)


def setup_db_session(engine) -> None:
    """The database sessions, created by SessionMaker, are configured to use the given engine"""
    SessionMaker.configure(bind=engine)


### Access the database in the application


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency for providing a database session. Usage is enclosed in a transaction!"""
    db: Session = SessionLocal()
    if db.in_transaction():
        with db.begin_nested():
            yield db
    else:
        try:
            with db.begin():
                yield db
        finally:
            try:
                SessionLocal.remove()
            except Exception:
                log.exception("Error calling SessionLocal.remove()")


get_db_contextmanager = contextmanager(get_db)
"""The database dependency can also be used as a contextmanager, e.g. in background tasks."""


@contextmanager
def committed_read(db: Session) -> Generator[Connection, None, None]:
    """A second, read-only connection that sees the latest committed state.

    The engine runs at ``REPEATABLE READ``: a session's ordinary reads keep
    returning the snapshot it started with, so code that needs to see what other
    transactions committed *since* has to look outside the session. This yields a
    connection from the same pool with its own fresh snapshot; it takes no locks,
    cannot see the caller's own uncommitted rows, and is rolled back and returned
    on exit - nothing written through it would take part in the caller's
    transaction.

    It is a nested pool checkout while the caller holds its own. Use it sparingly
    and never hold it long; a caller that would need it on every request should
    reconsider its isolation instead.
    """
    connection = db.get_bind().connect()
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


MYSQL_LOCK_WAIT_TIMEOUT = 1205
MYSQL_LOCK_NOWAIT = 3572


def is_lock_wait_timeout(error: OperationalError) -> bool:
    """``True`` for MySQL 1205: the lock wait ran out while another transaction held the row."""
    args = getattr(error.orig, "args", ())
    return bool(args) and args[0] == MYSQL_LOCK_WAIT_TIMEOUT


def is_lock_unavailable(error: OperationalError) -> bool:
    """``True`` if a lock was not to be had: another transaction holds the row, and the
    statement did not wait for it (MySQL 3572, ``NOWAIT``) or waited in vain (1205)."""
    args = getattr(error.orig, "args", ())
    return bool(args) and args[0] in (MYSQL_LOCK_NOWAIT, MYSQL_LOCK_WAIT_TIMEOUT)


@contextmanager
def session_lock_wait_timeout(db: Session, seconds: int | None):
    """Raise ``innodb_lock_wait_timeout`` for this session, then put it back.

    The engine sets the value to a deliberately short 3s as an ``init_command`` on
    every connection (``get_mysql_options`` above). That short value is a
    bulkhead for the whole-blob ``workflow_instances`` lock, which is held for a
    whole request transaction - raising it globally would turn fast failures into
    occupied workers. A range that genuinely contends can raise it for its own
    allocation only.

    Restoring is mandatory, not tidiness: ``init_command`` runs only when a
    connection is opened, so a value left behind would outlive this request on the
    pooled connection and lift the bulkhead for everything that follows.
    """
    if seconds is None:
        yield
        return
    seconds = int(seconds)
    with db.no_autoflush:
        previous = db.execute(text("SELECT @@SESSION.innodb_lock_wait_timeout")).scalar()
        db.execute(text(f"SET SESSION innodb_lock_wait_timeout = {seconds}"))
    try:
        yield
    finally:
        try:
            with db.no_autoflush:
                db.execute(text(f"SET SESSION innodb_lock_wait_timeout = {int(previous)}"))
        except Exception:  # pragma: no cover - only reachable on an already-broken session
            log.exception(
                "Could not restore innodb_lock_wait_timeout to %s; this connection keeps the raised value",
                previous,
            )


### Helpers


def exists_by_expr(db: Session, expr) -> bool:
    """Short-Hand function to find out whether a row exists in the database"""
    result: Any | None = db.query(literal(True)).filter(expr).first()
    return result is not None


ESCAPE_CHAR = "*"


def elike(column, string, prefix_wildcard=True, suffix_wildcard=True):
    return column.like(
        ("%" if prefix_wildcard else "") + escape_like(string, escape_char=ESCAPE_CHAR) + ("%" if suffix_wildcard else ""),
        escape=ESCAPE_CHAR,
    )


def eilike(column, string, prefix_wildcard=True, suffix_wildcard=True):
    return column.ilike(
        ("%" if prefix_wildcard else "") + escape_like(string, escape_char=ESCAPE_CHAR) + ("%" if suffix_wildcard else ""),
        escape=ESCAPE_CHAR,
    )


def escape_like(string, escape_char=ESCAPE_CHAR):
    return string.replace(escape_char, escape_char * 2).replace("%", escape_char + "%").replace("_", escape_char + "_")


def search_uuid_by_prefix(column, prefix):
    lower, upper = generate_uuid_bounds(uuid_prefix=prefix)
    return column.between(lower, upper)


def generate_uuid_bounds(uuid_prefix):
    lower = "00000000-0000-0000-0000-000000000000"
    upper = "ffffffff-ffff-ffff-ffff-ffffffffffff"

    for i in range(len(uuid_prefix)):
        lower = lower[:i] + uuid_prefix[i] + lower[i + 1 :]
        upper = upper[:i] + uuid_prefix[i] + upper[i + 1 :]

    try:
        return uuid.UUID(lower), uuid.UUID(upper)
    except Exception:
        return uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff"), uuid.UUID(
            "ffffffff-ffff-ffff-ffff-ffffffffffff",
        )


def _run_with_advisory_lock(engine, lock_name: str, fn):
    """Execute *fn* while holding a MySQL advisory lock (max 30s wait)."""
    with engine.connect() as conn:
        acquired = conn.execute(
            text("SELECT GET_LOCK(:name, 30)"),
            {"name": lock_name},
        ).scalar()
        if acquired != 1:
            raise RuntimeError(f"Could not acquire migration lock '{lock_name}' (result={acquired})")
        try:
            fn(engine)
        finally:
            conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": lock_name})


def _run_main_migrations(engine):
    """Run the main-project Alembic migrations."""
    with engine.connect() as conn:
        initialized = conn.execute(
            text("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'alembic_version'"),
        ).scalar()

    alembic_cfg = alembic.config.Config(attributes={"engine": engine})

    if ALEMBIC_PATH.exists():
        alembic_cfg.set_main_option("script_location", str(ALEMBIC_PATH))

        if not initialized:
            from alembic.command import stamp

            # A migration that changes a view must also become the source of this import.
            # Otherwise a fresh database gets the old view and is still stamped at head.
            from actidoo_wfe.alembic.versions.b73f4c9a602e_workflow_views import create_workflow_views

            # create_all builds tables only. Install the versioned views before stamping.
            load_all_models()
            with engine.begin() as connection:
                metadata.create_all(connection)
                create_workflow_views(connection)
            stamp(config=alembic_cfg, revision="head")
        else:
            from alembic.command import upgrade

            upgrade(config=alembic_cfg, revision="head")
    else:
        raise Exception("Alembic Path not existing")


def _extension_current_revision(alembic_cfg):
    """Return the extension's current Alembic revision, or None if not yet stamped."""
    from alembic.runtime.environment import EnvironmentContext
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_cfg)
    captured: dict = {}

    def _capture(rev, context):
        captured["revision"] = context.get_current_revision()
        return []

    with EnvironmentContext(alembic_cfg, script, fn=_capture):
        script.run_env()
    return captured.get("revision")


def _run_extension_migrations(engine, ext_alembic_module, entry_point_name: str):
    """Run migrations for one extension project, mirroring the main set's pattern.

    On a *fresh* DB (the extension's Alembic history is not yet stamped) the
    project's data-model tables are created directly from the ORM models
    (``metadata.create_all``) and the history is stamped - the create-table
    migrations are not replayed, so a fresh install always matches the current
    models. On an *existing* DB the normal ``upgrade(head)`` applies the deltas;
    new tables and schema changes are then introduced through ordinary migrations.
    """
    from pathlib import Path

    ext_alembic_path = Path(ext_alembic_module.__file__).parent
    if not ext_alembic_path.exists():
        log.warning("Extension alembic path '%s' for '%s' does not exist, skipping.", ext_alembic_path, entry_point_name)
        return

    alembic_cfg = alembic.config.Config(attributes={"engine": engine})
    alembic_cfg.set_main_option("script_location", str(ext_alembic_path))

    from alembic.command import stamp, upgrade

    # Ask Alembic - through the extension's own env/version_table — whether this
    # extension has been initialized yet. Running the env also imports the
    # project's models into the shared metadata and the data-model registry.
    try:
        already_stamped = _extension_current_revision(alembic_cfg) is not None
    except Exception as error:  # pragma: no cover - defensive
        log.warning("Could not read revision for extension '%s' (%s); running upgrade.", entry_point_name, error)
        upgrade(config=alembic_cfg, revision="head")
        return

    if not already_stamped:
        # Fresh DB: build this project's tables from its mapped models and stamp
        # the history instead of replaying the create-table migrations. The
        # mapper registry knows every model the env just imported, and which
        # package it lives in — no need to ask the wf data-model registry.
        package = ext_alembic_module.__name__.split(".")[0]
        project_tables = [
            mapper.class_.__table__
            for mapper in Base.registry.mappers
            if mapper.class_.__module__ == package or mapper.class_.__module__.startswith(package + ".")
        ]
        metadata.create_all(engine, tables=project_tables)
        stamp(config=alembic_cfg, revision="head")
        log.info(
            "Extension '%s' fresh DB: created %d table(s) from models and stamped head.",
            entry_point_name,
            len(project_tables),
        )
        return

    upgrade(config=alembic_cfg, revision="head")
    log.info("Extension migrations '%s' applied successfully.", entry_point_name)


EXTENSION_ALEMBIC_ENTRY_POINT_GROUP = "actidoo_wfe.alembic"


def run_migrations(settings: Settings):
    """Run main-project and extension-project migrations with advisory locks."""
    from importlib import metadata as importlib_metadata

    engine = create_engine(
        get_uri(settings),
        poolclass=NullPool,
        connect_args=get_mysql_options(settings),
    )

    # 1. Main-project migrations
    _run_with_advisory_lock(engine, "alembic_main", _run_main_migrations)

    # 2. Extension-project migrations (discovered via entry points)
    try:
        entries = importlib_metadata.entry_points().select(group=EXTENSION_ALEMBIC_ENTRY_POINT_GROUP)
    except Exception as error:
        log.warning("Failed to load extension alembic entry points: %s", error)
        entries = []

    for entry_point in entries:
        try:
            ext_alembic_module = entry_point.load()
            lock_name = f"alembic_ext_{entry_point.name}"
            _run_with_advisory_lock(
                engine,
                lock_name,
                lambda eng, m=ext_alembic_module, n=entry_point.name: _run_extension_migrations(eng, m, n),
            )
        except Exception as error:
            log.error("Failed to run extension migrations for '%s': %s", entry_point.name, error)
            raise

    engine.dispose()


def create_revision(settings: Settings, message: str):
    """only used by the cli app"""
    engine = create_engine(
        get_uri(settings),
        poolclass=NullPool,
        connect_args=get_mysql_options(settings),
    )

    alembic_cfg = alembic.config.Config(attributes={"engine": engine})

    if ALEMBIC_PATH.exists():
        alembic_cfg.set_main_option("script_location", str(ALEMBIC_PATH))

        load_all_models()
        from alembic.command import revision

        revision(alembic_cfg, message, True)

    engine.dispose()


def drop_all(settings: Settings):
    engine = create_engine(
        get_uri(settings),
        poolclass=NullPool,
        connect_args=get_mysql_options(settings),
    )

    with engine.connect() as conn:
        conn.execute(text("ROLLBACK"))
        conn.execute(text(f"DROP DATABASE IF EXISTS `{settings.db_name}`"))
        conn.execute(text(f"CREATE DATABASE `{settings.db_name}`"))
    engine.dispose()


class UTCDateTime(TypeDecorator):
    impl = TIMESTAMP
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is None:
            # Convert to UTC and store as timezone-unaware
            value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is not None:
            # Treat as UTC and make it timezone-aware
            value = value.replace(tzinfo=datetime.timezone.utc)
        return value


class UTCDateTimeStoredAsDatetime(UTCDateTime):
    """``UTCDateTime`` for a column that is a DATETIME in the database.

    The data-model tables of extensions hold such columns, which the engine
    writes in UTC. The type reads them as UTC and leaves the tables as they
    are, so no extension needs a migration.
    """

    impl = DateTime
    cache_ok = True


class FlexibleUuid(TypeDecorator):
    """A UUID column that also accepts plain UUID strings on input.

    Stored and compared as a real ``Uuid`` (``CHAR(32)`` on MySQL), so it lines
    up with ``WorkflowInstance.id`` without any string casting. Workflow code
    and JSON ``task_data`` routinely carry the id as a string, so binding
    coerces ``str`` to ``uuid.UUID``; result values are always ``uuid.UUID``.
    """

    impl = Uuid
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, str):
            return uuid.UUID(value)
        return value


class JSONBlob(TypeDecorator):
    impl = LONGTEXT
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            # Convert Python object to JSON string and then encode as bytes
            value = json.dumps(value)
        return value

    def process_result_value(self, value, dialect):
        if value is not None:
            # Decode bytes to JSON string and then convert to Python object
            value = json.loads(value)
        return value


class ZlibJSONBlob(TypeDecorator):
    """
    SQLAlchemy type for storing JSON as zlib-compressed binary data.
    On load it falls back to plain JSON if decompression fails.
    """

    impl = LONGBLOB
    cache_ok = True

    def __init__(self, max_decompress_size: int = 10 * 1024 * 1024, *args, **kwargs):
        """
        :param max_decompress_size: Maximum bytes allowed after decompression (default: 10 MB)
        """
        super().__init__(*args, **kwargs)
        self.max_decompress_size = max_decompress_size

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        try:
            json_str = json.dumps(value)
            return zlib.compress(json_str.encode("utf-8"))
        except Exception as e:
            raise ValueError(f"Error compressing JSON data: {e}") from e

    def process_result_value(self, value, dialect):
        if value is None:
            return None

        # 1) Fallback for uncompressed JSON str
        if isinstance(value, str):
            try:
                return json.loads(value)
            except Exception as e:
                raise ValueError(f"Error parsing plain JSON string: {e}") from e

        # 2) If Bytes, decompress
        if isinstance(value, (bytes, bytearray)):
            decompressor = zlib.decompressobj()
            try:
                data = decompressor.decompress(value, self.max_decompress_size)
                if decompressor.unconsumed_tail:
                    raise ValueError("Decompressed data exceeds allowed size limit.")
                return json.loads(data.decode("utf-8"))
            except zlib.error:
                # Fallback: Decode Bytes as UTF-8 and parse as JSON
                try:
                    text = value.decode("utf-8")
                    return json.loads(text)
                except Exception as e2:
                    raise ValueError(f"Error parsing fallback JSON from bytes: {e2}") from e2

        # 3) Unhandled type
        raise ValueError(f"Unsupported type for ZlibJSONBlob: {type(value)}")
