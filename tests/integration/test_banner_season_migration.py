"""banners.season: the migration adds a nullable column and the downgrade removes it.

Runs the real Alembic chain in a scratch database (see test_schema_sync.py).
"""

import os
import subprocess

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import TEST_DATABASE_URL
from tests.integration.test_schema_sync import _fresh_database

pytestmark = [
    pytest.mark.integration,
    # Fixed-name database: keep on one xdist worker (--dist loadgroup).
    pytest.mark.xdist_group("pg_banner_season_migration"),
]

_DB = "shuushuu_banner_season_pg"
_PREVIOUS_REVISION = "0009_image_sort_seek_indexes"

_COLUMN_QUERY = (
    "SELECT data_type, character_maximum_length, is_nullable, column_default"
    " FROM information_schema.columns WHERE table_name = 'banners' AND column_name = 'season'"
)


def _alembic(url: str, *args: str) -> None:
    # Subprocess, not programmatic: the async env.py runs its own event loop.
    env = os.environ.copy()
    env["ALEMBIC_DB_URL"] = url
    result = subprocess.run(
        ["uv", "run", "alembic", *args], capture_output=True, text=True, env=env
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stderr}"


async def test_upgrade_adds_nullable_season_and_downgrade_removes_it():
    await _fresh_database(_DB)
    url = make_url(TEST_DATABASE_URL).set(database=_DB)
    url_str = url.render_as_string(hide_password=False)

    _alembic(url_str, "upgrade", _PREVIOUS_REVISION)
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            assert (await conn.execute(text(_COLUMN_QUERY))).all() == []

        _alembic(url_str, "upgrade", "head")
        async with engine.connect() as conn:
            rows = (await conn.execute(text(_COLUMN_QUERY))).all()
        assert [tuple(r) for r in rows] == [("character varying", 32, "YES", None)]

        _alembic(url_str, "downgrade", _PREVIOUS_REVISION)
        async with engine.connect() as conn:
            assert (await conn.execute(text(_COLUMN_QUERY))).all() == []
    finally:
        await engine.dispose()
