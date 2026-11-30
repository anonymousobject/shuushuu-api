"""Permission checks fall back to the DB when Redis is down.

The permission cache is best-effort: a Redis error on read is logged and treated
as a cache miss, a failed store is skipped, and a failed invalidation is logged
without raising (so an admin change whose DB commit succeeded still returns
success). This module overrides conftest's ``redis_client`` with a real client
pointed at a port nothing listens on, so every command raises a genuine
ConnectionError, and ``client_real_redis`` serves the app wired to that client.
"""

import logging

import pytest
import redis.asyncio as redis
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permission_cache import (
    get_cached_user_permissions,
    invalidate_group_permissions,
    invalidate_user_permissions,
)
from app.core.permissions import Permission
from app.core.security import create_access_token
from app.models.permissions import Perms, UserPerms
from app.models.user import Users
from tests.api.v1.test_admin_group_membership_cache import _group, _join
from tests.api.v1.test_feed_cache_redis_down import _logged
from tests.api.v1.test_feed_count import _img, _user


@pytest.fixture
def redis_client(unreachable_redis_client: redis.Redis) -> redis.Redis:  # type: ignore[type-arg]
    return unreachable_redis_client


def _bearer(user: Users) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.user_id)}"}


def _logged_at(caplog: pytest.LogCaptureFixture, event: str, level: int) -> bool:
    return any(event in r.message and r.levelno == level for r in caplog.records)


@pytest.mark.api
class TestPermissionCacheHelpersWithRedisDown:
    async def test_get_cached_user_permissions_loads_from_db(
        self,
        db_session: AsyncSession,
        redis_client: redis.Redis,  # type: ignore[type-arg]
        caplog: pytest.LogCaptureFixture,
    ):
        user = await _user(db_session, "pcDownRead")
        perm = Perms(title="pc_down_perm", desc="pc_down_perm")
        db_session.add(perm)
        await db_session.commit()
        db_session.add(UserPerms(user_id=user.user_id, perm_id=perm.perm_id, permvalue=1))
        await db_session.commit()

        with caplog.at_level(logging.WARNING):
            permissions = await get_cached_user_permissions(db_session, redis_client, user.user_id)

        assert "pc_down_perm" in permissions
        assert _logged(caplog, "permission_cache_redis_error")

    async def test_invalidate_user_permissions_does_not_raise(
        self,
        redis_client: redis.Redis,  # type: ignore[type-arg]
        caplog: pytest.LogCaptureFixture,
    ):
        with caplog.at_level(logging.WARNING):
            await invalidate_user_permissions(redis_client, 123)

        assert _logged_at(caplog, "permission_cache_invalidation_failed", logging.ERROR)

    async def test_invalidate_group_permissions_does_not_raise(
        self,
        db_session: AsyncSession,
        redis_client: redis.Redis,  # type: ignore[type-arg]
        caplog: pytest.LogCaptureFixture,
    ):
        member = await _user(db_session, "pcDownGroupMember")
        group = await _group(db_session, "pcDownGroup")
        await _join(db_session, member, group)

        with caplog.at_level(logging.WARNING):
            await invalidate_group_permissions(redis_client, db_session, group.group_id)

        assert _logged_at(caplog, "permission_cache_invalidation_failed", logging.ERROR)


@pytest.mark.api
class TestLoggedInRequestsWithRedisDown:
    async def test_users_me_returns_the_user(
        self,
        client_real_redis: AsyncClient,
        db_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ):
        user = await _user(db_session, "pcDownMe")

        with caplog.at_level(logging.WARNING):
            response = await client_real_redis.get("/api/v1/users/me", headers=_bearer(user))

        assert response.status_code == 200
        assert response.json()["username"] == "pcDownMe"
        assert _logged(caplog, "permission_cache_redis_error")

    async def test_image_list_served(
        self,
        client_real_redis: AsyncClient,
        db_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ):
        user = await _user(db_session, "pcDownList")
        await _img(db_session, user, "e0" + "0" * 30, 1)

        with caplog.at_level(logging.WARNING):
            response = await client_real_redis.get("/api/v1/images/", headers=_bearer(user))

        assert response.status_code == 200
        assert len(response.json()["images"]) == 1
        assert _logged(caplog, "permission_cache_redis_error")

    async def test_image_detail_served(
        self,
        client_real_redis: AsyncClient,
        db_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ):
        user = await _user(db_session, "pcDownDetail")
        image = await _img(db_session, user, "e1" + "1" * 30, 1)

        with caplog.at_level(logging.WARNING):
            response = await client_real_redis.get(
                f"/api/v1/images/{image.image_id}", headers=_bearer(user)
            )

        assert response.status_code == 200
        assert response.json()["image_id"] == image.image_id
        assert _logged(caplog, "permission_cache_redis_error")

    async def test_admin_permission_revoke_succeeds(
        self,
        client_real_redis: AsyncClient,
        db_session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ):
        admin = await _user(db_session, "pcDownAdmin")
        await _join(
            db_session,
            admin,
            await _group(db_session, "pcDownAdmins", Permission.GROUP_PERM_MANAGE.value),
        )
        subject = await _user(db_session, "pcDownSubject")
        perm = Perms(title="pc_down_revoke", desc="pc_down_revoke")
        db_session.add(perm)
        await db_session.commit()
        db_session.add(UserPerms(user_id=subject.user_id, perm_id=perm.perm_id, permvalue=1))
        await db_session.commit()

        with caplog.at_level(logging.WARNING):
            response = await client_real_redis.delete(
                f"/api/v1/admin/users/{subject.user_id}/permissions/{perm.perm_id}",
                headers=_bearer(admin),
            )

        assert response.status_code == 204
        remaining = await db_session.execute(
            select(UserPerms).where(UserPerms.user_id == subject.user_id)  # type: ignore[arg-type]
        )
        assert remaining.scalar_one_or_none() is None
        assert _logged(caplog, "permission_cache_redis_error")
        assert _logged_at(caplog, "permission_cache_invalidation_failed", logging.ERROR)
