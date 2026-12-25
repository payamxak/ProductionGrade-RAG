from collections.abc import Iterator
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

SCHEMA_HEAD = "0009"


def make_engine(url: str) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={"connect_timeout": 3},
    )


def make_sessions(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def database_ready(engine: Engine) -> bool:
    try:
        with engine.connect() as connection:
            return bool(
                connection.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM alembic_version WHERE version_num=:head) "
                        "AND EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
                    ),
                    {"head": SCHEMA_HEAD},
                )
            )
    except SQLAlchemyError:
        return False


def get_db(request: Request) -> Iterator[Session]:
    factory = cast("sessionmaker[Session]", request.app.state.sessions)
    with factory() as session:
        yield session


DbSession = Annotated[Session, Depends(get_db)]
