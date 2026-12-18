"""Integration tests for Banner service."""

import json

import pytest
import redis.asyncio as redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.misc import Banners, BannerSize


@pytest.mark.integration
class TestGetCurrentBanner:
    async def test_cache_hit_returns_cached(
        self,
        db_session: AsyncSession,
        redis_client: redis.Redis,  # type: ignore[type-arg]
    ) -> None:
        from app.services.banner import BANNER_CACHE_KEY_PREFIX, get_current_banner

        cache_key = f"{BANNER_CACHE_KEY_PREFIX}dark:small"
        await redis_client.set(
            cache_key,
            json.dumps(
                {
                    "banner_id": 1,
                    "name": "cached",
                    "author": None,
                    "size": "small",
                    "supports_dark": True,
                    "supports_light": True,
                    "full_image": "x.png",
                    "left_image": None,
                    "middle_image": None,
                    "right_image": None,
                }
            ),
        )

        result = await get_current_banner("dark", "small", db_session, redis_client)
        assert result.banner_id == 1
        assert result.name == "cached"

    async def test_cache_miss_selects_valid_banner_and_sets_cache(
        self,
        db_session: AsyncSession,
        redis_client: redis.Redis,  # type: ignore[type-arg]
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from app.services.banner import BANNER_CACHE_KEY_PREFIX, get_current_banner

        monkeypatch.setattr(settings, "BANNER_CACHE_TTL", 5)
        monkeypatch.setattr(settings, "BANNER_CACHE_TTL_JITTER", 2)

        valid = Banners(
            name="db_banner",
            size=BannerSize.small,
            supports_dark=True,
            supports_light=True,
            full_image="db.png",
            active=True,
        )
        # Invalid layout should be ignored by the service
        invalid = Banners(
            name="invalid_banner",
            size=BannerSize.small,
            supports_dark=True,
            supports_light=True,
            full_image="full.png",
            left_image="left.png",
            active=True,
        )

        db_session.add(valid)
        db_session.add(invalid)
        await db_session.commit()
        await db_session.refresh(valid)

        result = await get_current_banner("dark", "small", db_session, redis_client)
        assert result.banner_id == valid.banner_id
        assert result.name == "db_banner"

        cache_key = f"{BANNER_CACHE_KEY_PREFIX}dark:small"
        cached = await redis_client.get(cache_key)
        assert cached is not None

        ttl = await redis_client.ttl(cache_key)
        # TTL should be in [5, 7] but allow 1s slack for clock tick
        assert 4 <= ttl <= 7


def _banner(name: str, **fields: object) -> Banners:
    return Banners(
        **{
            "name": name,
            "size": BannerSize.small,
            "supports_dark": True,
            "supports_light": True,
            "full_image": f"{name}.png",
            "active": True,
            **fields,
        }
    )


@pytest.mark.integration
class TestSeasonalBannersStayOutOfRotation:
    async def test_rotation_never_returns_a_seasonal_banner(
        self,
        db_session: AsyncSession,
        redis_client: redis.Redis,  # type: ignore[type-arg]
    ) -> None:
        from app.services.banner import get_current_banner

        db_session.add_all([_banner("ordinary"), _banner("snowy", season="christmas")])
        await db_session.commit()

        for _ in range(20):
            await redis_client.flushdb()
            result = await get_current_banner("dark", "small", db_session, redis_client)
            assert result.name == "ordinary"

    async def test_only_seasonal_banners_matching_is_a_404(
        self,
        db_session: AsyncSession,
        redis_client: redis.Redis,  # type: ignore[type-arg]
    ) -> None:
        from fastapi import HTTPException

        from app.services.banner import get_current_banner

        db_session.add(_banner("snowy", season="christmas"))
        await db_session.commit()

        with pytest.raises(HTTPException) as exc_info:
            await get_current_banner("dark", "small", db_session, redis_client)
        assert exc_info.value.status_code == 404


@pytest.mark.integration
class TestListBannersSeason:
    async def test_without_season_leaves_seasonal_rows_out(self, db_session: AsyncSession) -> None:
        from app.services.banner import list_banners

        db_session.add_all(
            [
                _banner("ordinary"),
                _banner("snowy", season="christmas"),
                _banner("spooky", season="halloween"),
            ]
        )
        await db_session.commit()

        items, total = await list_banners(db_session)

        assert [i.name for i in items] == ["ordinary"]
        assert total == 1

    async def test_with_season_returns_only_that_seasons_active_rows(
        self, db_session: AsyncSession
    ) -> None:
        from app.services.banner import list_banners

        db_session.add_all(
            [
                _banner("ordinary"),
                _banner("snowy", season="christmas"),
                _banner("snowy_off", season="christmas", active=False),
                _banner("spooky", season="halloween"),
            ]
        )
        await db_session.commit()

        items, total = await list_banners(db_session, season="christmas")

        assert [i.name for i in items] == ["snowy"]
        assert items[0].season == "christmas"
        assert total == 1

    async def test_unknown_season_is_empty_not_an_error(self, db_session: AsyncSession) -> None:
        from app.services.banner import list_banners

        db_session.add_all([_banner("ordinary"), _banner("snowy", season="christmas")])
        await db_session.commit()

        items, total = await list_banners(db_session, season="easter")

        assert items == []
        assert total == 0
