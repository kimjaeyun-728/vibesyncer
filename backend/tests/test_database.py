import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.database import resolve_database_url


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+psycopg2"])
def test_postgres_driver_loads_without_connecting(scheme):
    value = f"{scheme}://user:p%40ss%2Fw@localhost:5432/music?sslmode=require"
    engine = create_engine(resolve_database_url(value))
    try:
        assert engine.dialect.driver == "psycopg2"
        assert engine.url == make_url(value).set(drivername="postgresql+psycopg2")
    finally:
        engine.dispose()


@pytest.mark.parametrize("value", ["sqlite://", "postgresql+psycopg://localhost/music"])
def test_explicit_drivers_and_other_databases_are_preserved(value):
    assert resolve_database_url(value) == make_url(value)
