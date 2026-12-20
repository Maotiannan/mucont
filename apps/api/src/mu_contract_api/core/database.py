from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


class DeclaredReadMutationError(RuntimeError):
    pass


class GuardedSession(Session):
    def flush(self, objects: Any = None) -> None:
        if self.info.get("declared_read") is True and (self.new or self.dirty or self.deleted):
            raise DeclaredReadMutationError(
                "declared read transaction attempted to flush INSERT/UPDATE/DELETE"
            )
        super().flush(objects)

    def execute(self, statement: Any, *args: Any, **kwargs: Any):
        if self.info.get("declared_read") is True and any(
            bool(getattr(statement, name, False))
            for name in ("is_insert", "is_update", "is_delete")
        ):
            raise DeclaredReadMutationError(
                "declared read transaction attempted INSERT/UPDATE/DELETE"
            )
        return super().execute(statement, *args, **kwargs)


def create_session_factory(
    database_url: str,
    *,
    declared_read: bool = False,
) -> sessionmaker[Session]:
    engine = create_engine(database_url, pool_pre_ping=True)
    return sessionmaker(
        bind=engine,
        class_=GuardedSession,
        autoflush=False,
        autocommit=False,
        info={"declared_read": declared_read},
    )


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def create_status_session_factory(settings) -> sessionmaker[Session]:
    """Bounded, read-only status connections; never change the business pool.

    PostgreSQL connect and statement budgets are independent. Pool acquisition is
    bounded too; DNS/OS scheduling are not a hard end-to-end deadline guarantee.
    """
    from sqlalchemy.engine import make_url
    if make_url(settings.database_url).get_backend_name() != "postgresql":
        return create_session_factory(settings.database_url, declared_read=True)
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0,
        pool_timeout=settings.file_status_pool_timeout_seconds,
        connect_args={"connect_timeout": settings.file_status_connect_timeout_seconds,
            "options": f"-cstatement_timeout={settings.file_status_sql_timeout_ms} -cdefault_transaction_read_only=on"})
    return sessionmaker(bind=engine, class_=GuardedSession, autoflush=False, info={"declared_read": True})
