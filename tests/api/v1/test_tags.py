"""
Tests for tags API endpoints.

These tests cover the /api/v1/tags endpoints including:
- List and search tags
- Get tag details
- Create tag (admin only)
- Update tag (admin only)
- Delete tag (admin only)
- Get images by tag
"""

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.tags import get_tag_hierarchy
from app.config import TagType
from app.core.security import get_password_hash
from app.models.character_source_link import CharacterSourceLinks
from app.models.image import Images
from app.models.permissions import Perms, UserPerms
from app.models.tag import Tags
from app.models.tag_external_link import TagExternalLinks
from app.models.tag_link import TagLinks
from app.models.user import Users
from app.models.user_favorite import UserFavoriteLinks, UserFavoriteTags


@pytest.mark.api
class TestListTags:
    """Tests for GET /api/v1/tags endpoint."""

    async def test_list_tags(self, client: AsyncClient, db_session: AsyncSession):
        """Test listing tags."""
        # Create test tags
        for i in range(5):
            tag = Tags(
                title=f"Test Tag {i}",
                desc=f"Description for tag {i}",
                type=TagType.THEME,
            )
            db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] >= 5
        assert "tags" in data

    @pytest.mark.needs_commit  # needs_commit: search runs against committed rows
    async def test_search_tags(self, client: AsyncClient, db_session: AsyncSession):
        """Test searching tags by name."""
        # Create tags with different names
        tag1 = Tags(title="anime girl", desc="Anime female character", type=TagType.THEME)
        tag2 = Tags(title="school uniform", desc="School clothing", type=TagType.CHARACTER)
        tag3 = Tags(title="cat ears", desc="Feline ears", type=TagType.ARTIST)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for "school"
        response = await client.get("/api/v1/tags?search=school")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["tags"][0]["title"] == "school uniform"

    async def test_search_tags_with_periods(self, client: AsyncClient, db_session: AsyncSession):
        """Test searching tags containing periods like 'C.C.'.

        Postgres matches this with a case-insensitive substring match per word,
        so "C.C." matches by that literal substring. Under MariaDB fulltext,
        "C.C." became tokens "C" and "C", both below the minimum token size,
        which is why this case exists.
        """
        # Create tags with periods in the name
        tag1 = Tags(title="C.C.", desc="Code Geass character", type=TagType.CHARACTER)
        tag2 = Tags(title="C.C. Lemon", desc="Drink mascot", type=TagType.CHARACTER)
        tag3 = Tags(title="Regular Tag", desc="Normal tag", type=TagType.CHARACTER)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for "C.C." should find the matching tags, not random "C" words
        response = await client.get("/api/v1/tags?search=C.C.")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        titles = {tag["title"] for tag in data["tags"]}
        assert "C.C." in titles
        assert "C.C. Lemon" in titles
        assert "Regular Tag" not in titles

    @pytest.mark.needs_commit
    async def test_search_tags_with_hyphens(self, client: AsyncClient, db_session: AsyncSession):
        """Test searching tags containing hyphens like 'Deep-Blue Series'.

        Postgres matches this with a case-insensitive substring match per word;
        search.split() splits on whitespace only, so "deep-blue" stays one
        ILIKE '%deep-blue%' substring. Under MariaDB fulltext, "Deep-Blue"
        became tokens "Deep" and "Blue", which is why this case exists.
        """
        tag1 = Tags(title="Deep-Blue Series", desc="A series", type=TagType.THEME)
        tag2 = Tags(title="Unrelated Tag", desc="Other", type=TagType.THEME)
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        # Search for "deep-blue" should find "Deep-Blue Series"
        response = await client.get("/api/v1/tags?search=deep-blue")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] >= 1
        titles = {tag["title"] for tag in data["tags"]}
        assert "Deep-Blue Series" in titles

    async def test_filter_tags_by_type(self, client: AsyncClient, db_session: AsyncSession):
        """Test filtering tags by type."""
        # Create tags of different types
        tag1 = Tags(title="tag1", type=TagType.THEME)
        tag2 = Tags(title="tag2", type=TagType.CHARACTER)
        tag3 = Tags(title="tag3", type=TagType.THEME)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Filter by THEME type
        response = await client.get(f"/api/v1/tags?type={TagType.THEME}")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        for tag in data["tags"]:
            assert tag["type"] == TagType.THEME

    async def test_filter_tags_by_ids(self, client: AsyncClient, db_session: AsyncSession):
        """Test filtering tags by specific IDs."""
        # Create test tags
        tag1 = Tags(title="tag1", type=TagType.THEME)
        tag2 = Tags(title="tag2", type=TagType.CHARACTER)
        tag3 = Tags(title="tag3", type=TagType.ARTIST)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()
        await db_session.refresh(tag1)
        await db_session.refresh(tag2)
        await db_session.refresh(tag3)

        # Filter by specific IDs
        response = await client.get(f"/api/v1/tags?ids={tag1.tag_id},{tag3.tag_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        returned_ids = {tag["tag_id"] for tag in data["tags"]}
        assert returned_ids == {tag1.tag_id, tag3.tag_id}
        # No invalid IDs
        assert data.get("invalid_ids") is None

    async def test_filter_tags_with_invalid_ids(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering tags with mix of valid and invalid IDs."""
        # Create test tags
        tag1 = Tags(title="tag1", type=TagType.THEME)
        tag2 = Tags(title="tag2", type=TagType.CHARACTER)
        db_session.add_all([tag1, tag2])
        await db_session.commit()
        await db_session.refresh(tag1)
        await db_session.refresh(tag2)

        # Mix valid IDs with invalid ones (non-numeric)
        response = await client.get(f"/api/v1/tags?ids={tag1.tag_id},abc,{tag2.tag_id},xyz")
        assert response.status_code == 200
        data = response.json()

        # Should return valid tags
        assert data["total"] == 2
        returned_ids = {tag["tag_id"] for tag in data["tags"]}
        assert returned_ids == {tag1.tag_id, tag2.tag_id}

        # Should report invalid IDs
        assert data["invalid_ids"] is not None
        assert set(data["invalid_ids"]) == {"abc", "xyz"}

    async def test_filter_tags_with_only_invalid_ids(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering tags with only invalid IDs."""
        # Create some tags
        tag = Tags(title="tag1", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()

        # Only invalid IDs
        response = await client.get("/api/v1/tags?ids=abc,xyz,foo")
        assert response.status_code == 200
        data = response.json()

        # Should return no tags
        assert data["total"] == 0
        assert len(data["tags"]) == 0

        # Should report all invalid IDs
        assert data["invalid_ids"] is not None
        assert set(data["invalid_ids"]) == {"abc", "xyz", "foo"}

    async def test_filter_tags_with_empty_id_strings(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering tags handles empty strings in ID list gracefully."""
        # Create test tags
        tag1 = Tags(title="tag1", type=TagType.THEME)
        db_session.add(tag1)
        await db_session.commit()
        await db_session.refresh(tag1)

        # IDs with empty strings (trailing commas, double commas)
        response = await client.get(f"/api/v1/tags?ids={tag1.tag_id},,")
        assert response.status_code == 200
        data = response.json()

        # Should return valid tag
        assert data["total"] == 1
        assert data["tags"][0]["tag_id"] == tag1.tag_id

        # Empty strings should not be reported as invalid
        assert data.get("invalid_ids") is None

    async def test_filter_tags_with_duplicate_ids(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering tags deduplicates duplicate IDs."""
        # Create test tags
        tag1 = Tags(title="tag1", type=TagType.THEME)
        tag2 = Tags(title="tag2", type=TagType.CHARACTER)
        tag3 = Tags(title="tag3", type=TagType.ARTIST)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()
        await db_session.refresh(tag1)
        await db_session.refresh(tag2)
        await db_session.refresh(tag3)

        # Request with duplicate IDs (e.g., ids=1,1,1,2,2,3)
        response = await client.get(
            f"/api/v1/tags?ids={tag1.tag_id},{tag1.tag_id},{tag1.tag_id},"
            f"{tag2.tag_id},{tag2.tag_id},{tag3.tag_id}"
        )
        assert response.status_code == 200
        data = response.json()

        # Should return only unique tags (total = 3, not 6)
        assert data["total"] == 3
        returned_ids = {tag["tag_id"] for tag in data["tags"]}
        assert returned_ids == {tag1.tag_id, tag2.tag_id, tag3.tag_id}

        # No invalid IDs
        assert data.get("invalid_ids") is None

    async def test_filter_tags_by_parent_tag_id(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering tags by parent tag ID (get child tags)."""
        # Create parent tag
        parent_tag = Tags(
            title="swimsuit", desc="Parent tag for swimsuit types", type=TagType.THEME
        )
        db_session.add(parent_tag)
        await db_session.commit()
        await db_session.refresh(parent_tag)

        # Create child tags that inherit from parent
        child1 = Tags(
            title="bikini",
            desc="Two-piece swimsuit",
            type=TagType.THEME,
            inheritedfrom_id=parent_tag.tag_id,
        )
        child2 = Tags(
            title="school swimsuit",
            desc="School-style swimsuit",
            type=TagType.THEME,
            inheritedfrom_id=parent_tag.tag_id,
        )
        # Create a tag that is NOT a child
        other_tag = Tags(title="evening dress", desc="Not related to swimsuit", type=TagType.THEME)
        db_session.add_all([child1, child2, other_tag])
        await db_session.commit()
        await db_session.refresh(child1)
        await db_session.refresh(child2)

        # Filter by parent tag ID
        response = await client.get(f"/api/v1/tags?parent_tag_id={parent_tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        # Should return only the child tags
        assert data["total"] == 2
        returned_ids = {tag["tag_id"] for tag in data["tags"]}
        assert returned_ids == {child1.tag_id, child2.tag_id}
        # Verify parent is not included
        assert parent_tag.tag_id not in returned_ids
        # Verify other unrelated tag is not included
        assert other_tag.tag_id not in returned_ids

    async def test_filter_tags_by_parent_with_no_children(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering by parent tag ID when parent has no children."""
        # Create parent tag with no children
        parent_tag = Tags(title="lonely parent", desc="Has no children", type=TagType.THEME)
        db_session.add(parent_tag)
        await db_session.commit()
        await db_session.refresh(parent_tag)

        # Filter by this parent tag ID
        response = await client.get(f"/api/v1/tags?parent_tag_id={parent_tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        # Should return empty result
        assert data["total"] == 0
        assert len(data["tags"]) == 0

    async def test_filter_tags_by_parent_with_nested_hierarchy(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering by parent tag ID only returns direct children, not grandchildren."""
        # Create parent tag
        parent_tag = Tags(title="clothing", desc="Top level category", type=TagType.THEME)
        db_session.add(parent_tag)
        await db_session.commit()
        await db_session.refresh(parent_tag)

        # Create child tag
        child_tag = Tags(
            title="dress",
            desc="Child of clothing",
            type=TagType.THEME,
            inheritedfrom_id=parent_tag.tag_id,
        )
        db_session.add(child_tag)
        await db_session.commit()
        await db_session.refresh(child_tag)

        # Create grandchild tag (child of child)
        grandchild_tag = Tags(
            title="sundress",
            desc="Grandchild of clothing",
            type=TagType.THEME,
            inheritedfrom_id=child_tag.tag_id,
        )
        db_session.add(grandchild_tag)
        await db_session.commit()
        await db_session.refresh(grandchild_tag)

        # Filter by parent tag ID
        response = await client.get(f"/api/v1/tags?parent_tag_id={parent_tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        # Should return only direct children, not grandchildren
        assert data["total"] == 1
        assert data["tags"][0]["tag_id"] == child_tag.tag_id
        # Grandchild should not be included
        returned_ids = {tag["tag_id"] for tag in data["tags"]}
        assert grandchild_tag.tag_id not in returned_ids

    async def test_filter_tags_by_parent_combined_with_type(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test filtering tags by parent tag ID combined with type filter."""
        # Create parent tag
        parent_tag = Tags(title="character trait", desc="Parent tag", type=TagType.THEME)
        db_session.add(parent_tag)
        await db_session.commit()
        await db_session.refresh(parent_tag)

        # Create child tags with different types
        child1 = Tags(
            title="blue eyes",
            desc="Eye color",
            type=TagType.THEME,
            inheritedfrom_id=parent_tag.tag_id,
        )
        child2 = Tags(
            title="red hair",
            desc="Hair color",
            type=TagType.CHARACTER,
            inheritedfrom_id=parent_tag.tag_id,
        )
        db_session.add_all([child1, child2])
        await db_session.commit()
        await db_session.refresh(child1)
        await db_session.refresh(child2)

        # Filter by parent tag ID and type
        response = await client.get(
            f"/api/v1/tags?parent_tag_id={parent_tag.tag_id}&type={TagType.THEME}"
        )
        assert response.status_code == 200
        data = response.json()

        # Should return only child tags with matching type
        assert data["total"] == 1
        assert data["tags"][0]["tag_id"] == child1.tag_id
        assert data["tags"][0]["type"] == TagType.THEME


@pytest.mark.api
class TestTagListSorting:
    """Tests for sort_by/sort_order params and usage_count in tag list response."""

    async def test_tag_response_includes_usage_count(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that tag list response includes usage_count field."""
        tag = Tags(title="countable tag", type=TagType.THEME, usage_count=42)
        db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags?search=co")
        assert response.status_code == 200
        data = response.json()
        matching = [t for t in data["tags"] if t["title"] == "countable tag"]
        assert len(matching) == 1
        assert matching[0]["usage_count"] == 42

    async def test_default_sort_is_usage_count_desc(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that default sort without search is usage_count DESC."""
        tags = [
            Tags(title="low usage", type=TagType.THEME, usage_count=5),
            Tags(title="high usage", type=TagType.THEME, usage_count=100),
            Tags(title="mid usage", type=TagType.THEME, usage_count=50),
        ]
        for tag in tags:
            db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=1")
        assert response.status_code == 200
        data = response.json()

        # Filter to our test tags
        titles = [t["title"] for t in data["tags"] if "usage" in t["title"]]
        assert titles == ["high usage", "mid usage", "low usage"]

    async def test_sort_by_title_asc(self, client: AsyncClient, db_session: AsyncSession):
        """Test sorting tags alphabetically by title ascending."""
        tags = [
            Tags(title="cherry", type=TagType.SOURCE, usage_count=0),
            Tags(title="apple", type=TagType.SOURCE, usage_count=0),
            Tags(title="banana", type=TagType.SOURCE, usage_count=0),
        ]
        for tag in tags:
            db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=2&sort_by=title&sort_order=ASC")
        assert response.status_code == 200
        data = response.json()
        titles = [t["title"] for t in data["tags"]]
        assert titles == ["apple", "banana", "cherry"]

    async def test_sort_by_title_desc(self, client: AsyncClient, db_session: AsyncSession):
        """Test sorting tags alphabetically by title descending."""
        tags = [
            Tags(title="cherry", type=TagType.SOURCE, usage_count=0),
            Tags(title="apple", type=TagType.SOURCE, usage_count=0),
            Tags(title="banana", type=TagType.SOURCE, usage_count=0),
        ]
        for tag in tags:
            db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=2&sort_by=title&sort_order=DESC")
        assert response.status_code == 200
        data = response.json()
        titles = [t["title"] for t in data["tags"]]
        assert titles == ["cherry", "banana", "apple"]

    async def test_sort_by_tag_id_asc(self, client: AsyncClient, db_session: AsyncSession):
        """Test sorting tags by tag_id ascending (chronological)."""
        tag1 = Tags(title="first created", type=TagType.ARTIST, usage_count=0)
        tag2 = Tags(title="second created", type=TagType.ARTIST, usage_count=0)
        tag3 = Tags(title="third created", type=TagType.ARTIST, usage_count=0)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=3&sort_by=tag_id&sort_order=ASC")
        assert response.status_code == 200
        data = response.json()
        titles = [t["title"] for t in data["tags"]]
        assert titles == ["first created", "second created", "third created"]

    async def test_sort_by_date_added_maps_to_tag_id(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that sort_by=date_added uses tag_id (chronological, indexed)."""
        tag1 = Tags(title="first created", type=TagType.ARTIST, usage_count=0)
        tag2 = Tags(title="second created", type=TagType.ARTIST, usage_count=0)
        tag3 = Tags(title="third created", type=TagType.ARTIST, usage_count=0)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=3&sort_by=date_added&sort_order=DESC")
        assert response.status_code == 200
        data = response.json()
        titles = [t["title"] for t in data["tags"]]
        assert titles == ["third created", "second created", "first created"]

    async def test_sort_by_type(self, client: AsyncClient, db_session: AsyncSession):
        """Test sorting tags by type."""
        tags = [
            Tags(title="sort type artist", type=TagType.ARTIST, usage_count=0),
            Tags(title="sort type theme", type=TagType.THEME, usage_count=0),
            Tags(title="sort type source", type=TagType.SOURCE, usage_count=0),
        ]
        for tag in tags:
            db_session.add(tag)
        await db_session.commit()

        # Don't use search param here - search activates relevance sorting
        response = await client.get("/api/v1/tags?sort_by=type&sort_order=ASC")
        assert response.status_code == 200
        data = response.json()
        type_tags = [t for t in data["tags"] if t["title"].startswith("sort type")]
        types = [t["type"] for t in type_tags]
        # Types should be in ascending order
        assert types == sorted(types)

    async def test_sort_by_usage_count_asc(self, client: AsyncClient, db_session: AsyncSession):
        """Test sorting by usage_count ascending."""
        tags = [
            Tags(title="popular sort", type=TagType.CHARACTER, usage_count=200),
            Tags(title="unpopular sort", type=TagType.CHARACTER, usage_count=1),
            Tags(title="medium sort", type=TagType.CHARACTER, usage_count=50),
        ]
        for tag in tags:
            db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=4&sort_by=usage_count&sort_order=ASC")
        assert response.status_code == 200
        data = response.json()
        titles = [t["title"] for t in data["tags"] if "sort" in t["title"]]
        assert titles == ["unpopular sort", "medium sort", "popular sort"]

    async def test_sort_by_usage_count_uses_effective_count_for_aliases(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Aliases sort by their target's count — the value the UI displays."""
        target = Tags(title="effective target", type=TagType.CHARACTER, usage_count=100)
        zero = Tags(title="effective zero", type=TagType.CHARACTER, usage_count=0)
        mid = Tags(title="effective mid", type=TagType.CHARACTER, usage_count=50)
        for tag in (target, zero, mid):
            db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(target)

        # Own count 0, but effective count 100 via the target.
        alias = Tags(
            title="effective alias",
            type=TagType.CHARACTER,
            usage_count=0,
            alias_of=target.tag_id,
        )
        db_session.add(alias)
        await db_session.commit()

        response = await client.get("/api/v1/tags?type=4&sort_by=usage_count&sort_order=ASC")
        assert response.status_code == 200
        titles = [t["title"] for t in response.json()["tags"] if "effective" in t["title"]]
        # Alias ties with its target at 100; tag_id tie-breaker puts the
        # older target row first when ascending.
        assert titles == ["effective zero", "effective mid", "effective target", "effective alias"]

        response = await client.get("/api/v1/tags?type=4&sort_by=usage_count&sort_order=DESC")
        assert response.status_code == 200
        titles = [t["title"] for t in response.json()["tags"] if "effective" in t["title"]]
        assert titles == ["effective alias", "effective target", "effective mid", "effective zero"]

    async def test_sort_by_usage_count_ties_break_by_tag_id(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Equal counts order by tag_id so pagination is stable across pages."""
        tags = [
            Tags(title=f"tiebreak {i}", type=TagType.CHARACTER, usage_count=7) for i in range(3)
        ]
        for tag in tags:
            db_session.add(tag)
        await db_session.commit()
        for tag in tags:
            await db_session.refresh(tag)
        ids_in_creation_order = [t.tag_id for t in tags]

        response = await client.get("/api/v1/tags?type=4&sort_by=usage_count&sort_order=ASC")
        assert response.status_code == 200
        ids = [t["tag_id"] for t in response.json()["tags"] if t["title"].startswith("tiebreak")]
        assert ids == ids_in_creation_order

        response = await client.get("/api/v1/tags?type=4&sort_by=usage_count&sort_order=DESC")
        assert response.status_code == 200
        ids = [t["tag_id"] for t in response.json()["tags"] if t["title"].startswith("tiebreak")]
        assert ids == list(reversed(ids_in_creation_order))

        # exclude_aliases routes count sorts down the plain indexed branch
        # (no deferred join) — the tie-breaker must hold there independently.
        response = await client.get(
            "/api/v1/tags?type=4&sort_by=usage_count&sort_order=ASC&exclude_aliases=true"
        )
        assert response.status_code == 200
        ids = [t["tag_id"] for t in response.json()["tags"] if t["title"].startswith("tiebreak")]
        assert ids == ids_in_creation_order

        response = await client.get(
            "/api/v1/tags?type=4&sort_by=usage_count&sort_order=DESC&exclude_aliases=true"
        )
        assert response.status_code == 200
        ids = [t["tag_id"] for t in response.json()["tags"] if t["title"].startswith("tiebreak")]
        assert ids == list(reversed(ids_in_creation_order))

        # No sort_by at all hits the default-listing branch (DESC default),
        # which is only reachable with exclude_aliases.
        response = await client.get("/api/v1/tags?type=4&exclude_aliases=true")
        assert response.status_code == 200
        ids = [t["tag_id"] for t in response.json()["tags"] if t["title"].startswith("tiebreak")]
        assert ids == list(reversed(ids_in_creation_order))

    async def test_sort_order_case_insensitive(self, client: AsyncClient, db_session: AsyncSession):
        """Test that sort_order accepts lowercase values."""
        response = await client.get("/api/v1/tags?sort_by=usage_count&sort_order=desc")
        assert response.status_code == 200

        response = await client.get("/api/v1/tags?sort_by=usage_count&sort_order=asc")
        assert response.status_code == 200

    @pytest.mark.needs_commit  # needs_commit: search runs against committed rows
    async def test_explicit_sort_by_overrides_search_relevance(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that explicit sort_by overrides relevance ranking during search."""
        # Exact match gets HIGH usage_count so usage_count ASC puts it LAST,
        # while relevance would put it FIRST (exact match priority 0).
        tag1 = Tags(title="match", type=TagType.THEME, usage_count=999)
        tag2 = Tags(title="match partial", type=TagType.THEME, usage_count=1)
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        # With explicit sort_by=usage_count ASC, "match partial" (1) comes before
        # "match" (999), proving sort_by overrides relevance (which would put
        # the exact match "match" first).
        response = await client.get("/api/v1/tags?search=match&sort_by=usage_count&sort_order=ASC")
        assert response.status_code == 200
        data = response.json()
        matching = [t for t in data["tags"] if t["title"].startswith("match")]
        assert len(matching) == 2
        assert matching[0]["title"] == "match partial"
        assert matching[1]["title"] == "match"

    @pytest.mark.needs_commit  # needs_commit: search runs against committed rows
    async def test_search_without_sort_by_uses_relevance(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that search without explicit sort_by uses relevance ranking."""
        # Exact match gets LOW usage_count — relevance should still put it first
        tag1 = Tags(title="match", type=TagType.THEME, usage_count=1)
        tag2 = Tags(title="match partial", type=TagType.THEME, usage_count=999)
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        # No sort_by: relevance puts exact match first despite lower usage_count
        response = await client.get("/api/v1/tags?search=match")
        assert response.status_code == 200
        data = response.json()
        matching = [t for t in data["tags"] if t["title"].startswith("match")]
        assert len(matching) == 2
        assert matching[0]["title"] == "match"

    async def test_invalid_sort_by_rejected(self, client: AsyncClient):
        """Test that invalid sort_by values are rejected."""
        response = await client.get("/api/v1/tags?sort_by=invalid_field")
        assert response.status_code == 422


@pytest.mark.api
class TestAliasOfName:
    """Tests for alias_of_name field in tag list responses.

    This feature was added to include the title of the tag being aliased
    in the tag list response, requiring a self-join on the Tags table.
    """

    async def test_alias_of_name_when_tag_has_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that alias_of_name is populated when a tag has an alias_of value."""
        # Create the original tag
        original_tag = Tags(
            title="maid outfit",
            desc="Maid clothing",
            type=TagType.THEME,
            usage_count=42,
        )
        db_session.add(original_tag)
        await db_session.commit()
        await db_session.refresh(original_tag)

        # Create an alias tag that points to the original
        alias_tag = Tags(
            title="maid dress",
            desc="Alternative name for maid outfit",
            type=TagType.THEME,
            alias_of=original_tag.tag_id,
        )
        db_session.add(alias_tag)
        await db_session.commit()
        await db_session.refresh(alias_tag)

        # Get the tag list
        response = await client.get("/api/v1/tags")
        assert response.status_code == 200
        data = response.json()

        # Find the alias tag in the response
        alias_tag_response = None
        original_tag_response = None
        for tag in data["tags"]:
            if tag["tag_id"] == alias_tag.tag_id:
                alias_tag_response = tag
            if tag["tag_id"] == original_tag.tag_id:
                original_tag_response = tag

        # Verify alias_of_name + alias_of_usage_count are populated for the alias
        assert alias_tag_response is not None
        assert alias_tag_response["alias_of"] == original_tag.tag_id
        assert alias_tag_response["alias_of_name"] == "maid outfit"
        assert alias_tag_response["alias_of_usage_count"] == 42
        assert alias_tag_response["is_alias"] is True

        # Verify original tag has no alias fields populated
        assert original_tag_response is not None
        assert original_tag_response["alias_of"] is None
        assert original_tag_response["alias_of_name"] is None
        assert original_tag_response["alias_of_usage_count"] is None
        assert original_tag_response["is_alias"] is False

    async def test_alias_of_name_when_tag_has_no_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that alias_of_name is None when a tag doesn't have an alias_of value."""
        # Create a regular tag with no alias
        regular_tag = Tags(
            title="summer dress",
            desc="Summer clothing",
            type=TagType.THEME,
        )
        db_session.add(regular_tag)
        await db_session.commit()
        await db_session.refresh(regular_tag)

        # Get the tag list
        response = await client.get("/api/v1/tags")
        assert response.status_code == 200
        data = response.json()

        # Find the tag in the response
        tag_response = None
        for tag in data["tags"]:
            if tag["tag_id"] == regular_tag.tag_id:
                tag_response = tag
                break

        # Verify alias_of_name is None
        assert tag_response is not None
        assert tag_response["alias_of"] is None
        assert tag_response["alias_of_name"] is None
        assert tag_response["is_alias"] is False

    async def test_alias_of_name_with_filtering(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that alias_of_name works correctly with type filtering."""
        # Create original tags of different types
        character_tag = Tags(
            title="sakura kinomoto",
            desc="Character from Cardcaptor Sakura",
            type=TagType.CHARACTER,
        )
        theme_tag = Tags(
            title="school uniform",
            desc="School clothing",
            type=TagType.THEME,
        )
        db_session.add_all([character_tag, theme_tag])
        await db_session.commit()
        await db_session.refresh(character_tag)
        await db_session.refresh(theme_tag)

        # Create alias tags
        character_alias = Tags(
            title="kinomoto sakura",
            desc="Alternative name order",
            type=TagType.CHARACTER,
            alias_of=character_tag.tag_id,
        )
        theme_alias = Tags(
            title="school outfit",
            desc="Alternative name",
            type=TagType.THEME,
            alias_of=theme_tag.tag_id,
        )
        db_session.add_all([character_alias, theme_alias])
        await db_session.commit()
        await db_session.refresh(character_alias)
        await db_session.refresh(theme_alias)

        # Filter by CHARACTER type
        response = await client.get(f"/api/v1/tags?type={TagType.CHARACTER}")
        assert response.status_code == 200
        data = response.json()

        # Should only get CHARACTER tags, and only the expected ones
        character_ids = {character_tag.tag_id, character_alias.tag_id}
        assert {tag["tag_id"] for tag in data["tags"]} == character_ids
        for tag in data["tags"]:
            assert tag["type"] == TagType.CHARACTER
            # If it's an alias, verify alias_of_name is populated
            if tag["tag_id"] == character_alias.tag_id:
                assert tag["alias_of_name"] == "sakura kinomoto"
                assert tag["is_alias"] is True

    @pytest.mark.needs_commit  # needs_commit: search runs against committed rows
    async def test_alias_of_name_with_search(self, client: AsyncClient, db_session: AsyncSession):
        """Test that alias_of_name works correctly with full-text search."""
        # Create original tag
        original_tag = Tags(
            title="cat ears",
            desc="Feline ears",
            type=TagType.THEME,
        )
        db_session.add(original_tag)
        await db_session.commit()
        await db_session.refresh(original_tag)

        # Create alias tag
        alias_tag = Tags(
            title="neko ears",
            desc="Japanese for cat ears",
            type=TagType.THEME,
            alias_of=original_tag.tag_id,
        )
        db_session.add(alias_tag)
        await db_session.commit()
        await db_session.refresh(alias_tag)

        # Search for "neko" (should find the alias)
        response = await client.get("/api/v1/tags?search=neko")
        assert response.status_code == 200
        data = response.json()

        # Should find the alias tag
        assert data["total"] >= 1
        neko_tag = None
        for tag in data["tags"]:
            if tag["tag_id"] == alias_tag.tag_id:
                neko_tag = tag
                break

        # Verify alias_of_name is populated
        assert neko_tag is not None
        assert neko_tag["alias_of_name"] == "cat ears"
        assert neko_tag["is_alias"] is True

    async def test_alias_of_name_with_exclude_aliases_filter(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that alias tags are excluded when exclude_aliases=true."""
        # Create original tag
        original_tag = Tags(
            title="blue eyes",
            desc="Blue colored eyes",
            type=TagType.THEME,
        )
        db_session.add(original_tag)
        await db_session.commit()
        await db_session.refresh(original_tag)

        # Create alias tag
        alias_tag = Tags(
            title="blue colored eyes",
            desc="Alternative name",
            type=TagType.THEME,
            alias_of=original_tag.tag_id,
        )
        db_session.add(alias_tag)
        await db_session.commit()
        await db_session.refresh(alias_tag)

        # Get tags excluding aliases
        response = await client.get("/api/v1/tags?exclude_aliases=true")
        assert response.status_code == 200
        data = response.json()

        # Should not include the alias tag
        tag_ids = {tag["tag_id"] for tag in data["tags"]}
        assert alias_tag.tag_id not in tag_ids
        assert original_tag.tag_id in tag_ids


@pytest.mark.api
@pytest.mark.needs_commit  # needs_commit: search runs against committed rows
class TestFuzzyTagSearch:
    """Tests for fuzzy/full-text search on tags.

    Tests the hybrid search strategy:
    - Short queries (< 3 chars): LIKE prefix matching
    - Long queries (>= 3 chars): ILIKE per-word AND matching, word-order independent

    This solves the Japanese character name problem:
    Searching "sakura kinomoto" should find "kinomoto sakura".
    """

    async def test_short_query_prefix_match(self, client: AsyncClient, db_session: AsyncSession):
        """Test that short queries (< 3 chars) use prefix matching."""
        # Create test tags
        tag1 = Tags(title="sakura kinomoto", type=TagType.CHARACTER)
        tag2 = Tags(title="sakura card", type=TagType.CHARACTER)
        tag3 = Tags(title="cardcaptor sakura", type=TagType.CHARACTER)
        tag4 = Tags(title="kinomoto sakura", type=TagType.CHARACTER)
        db_session.add_all([tag1, tag2, tag3, tag4])
        await db_session.commit()

        # Search for "sa" (2 chars) - should match prefix only
        response = await client.get("/api/v1/tags?search=sa")
        assert response.status_code == 200
        data = response.json()
        # Should find tags starting with "sa" (sakura kinomoto, sakura card)
        # But NOT "cardcaptor sakura" (doesn't start with "sa")
        # And NOT "kinomoto sakura" (doesn't start with "sa")
        assert data["total"] == 2
        titles = {tag["title"] for tag in data["tags"]}
        assert "sakura kinomoto" in titles
        assert "sakura card" in titles
        assert "cardcaptor sakura" not in titles
        assert "kinomoto sakura" not in titles

    async def test_long_query_word_order_independent(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that long queries (>= 3 chars) use word-order independent full-text search.

        This is the key feature for Japanese character names!

        With multiple words in the search query (e.g., "sakura kinomoto"), the search
        uses AND logic - all words must be present in the tag title, but in any order.
        This solves the Japanese character naming problem where different sources
        list the name in different word orders.
        """
        # Create tags with same words but different order
        tag1 = Tags(title="kinomoto sakura", type=TagType.CHARACTER)
        tag2 = Tags(title="sakura kinomoto", type=TagType.CHARACTER)
        tag3 = Tags(
            title="sakura mitsuki", type=TagType.CHARACTER
        )  # Different person (not kinomoto)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for "sakura kinomoto" (3+ chars, multiple words)
        # Uses ILIKE '%sakura%' AND ILIKE '%kinomoto%' (both words required)
        # So it matches tags with BOTH "sakura" AND "kinomoto", regardless of order
        # But NOT "sakura mitsuki" since it lacks "kinomoto"
        response = await client.get("/api/v1/tags?search=sakura%20kinomoto")
        assert response.status_code == 200
        data = response.json()

        # Should find both orderings of "sakura kinomoto", but NOT "sakura mitsuki"
        # (sakura mitsuki doesn't have "kinomoto", so it doesn't match +sakura* +kinomoto*)
        assert data["total"] == 2
        titles = {tag["title"] for tag in data["tags"]}
        # Both orderings should be found
        assert "sakura kinomoto" in titles
        assert "kinomoto sakura" in titles
        # But NOT sakura mitsuki
        assert "sakura mitsuki" not in titles

    async def test_long_query_partial_word_match(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that full-text search requires whole words (not partial word matches).

        Postgres matches via a case-insensitive substring match per word, so
        there is no minimum word length. Under MariaDB, fulltext had a minimum
        word length (usually 3-4 chars) and only matched complete words, not
        arbitrary substrings, which is why this case exists.
        """
        # Create test tags with full words
        tag1 = Tags(title="school uniform", type=TagType.THEME)
        tag2 = Tags(title="schoolgirl", type=TagType.CHARACTER)
        tag3 = Tags(title="scholar", type=TagType.THEME)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for "school" (6 chars, full word)
        response = await client.get("/api/v1/tags?search=school")
        assert response.status_code == 200
        data = response.json()
        # ILIKE '%school%' matches "school" as a substring, so "school" should find:
        # - "school uniform" (contains the substring "school")
        # - "schoolgirl" (also contains the substring "school")
        # - "scholar" does not match (no "school" substring)
        assert data["total"] >= 1  # At least "school uniform"
        titles = {tag["title"] for tag in data["tags"]}
        assert "school uniform" in titles

    async def test_full_text_relevance_sorting(self, client: AsyncClient, db_session: AsyncSession):
        """Test that full-text search results include relevant matches."""
        # Create tags with varying relevance
        tag1 = Tags(title="cat ears", type=TagType.THEME)  # Exact word match
        tag2 = Tags(title="feline ears", type=TagType.THEME)  # Contains "ears" but not "cat"
        tag3 = Tags(
            title="category tags", type=TagType.THEME
        )  # "category" contains "cat" but is different word
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for "cat" (3 chars) - should use full-text
        response = await client.get("/api/v1/tags?search=cat")
        assert response.status_code == 200
        data = response.json()

        # ILIKE '%cat%' finds "cat ears" (contains the substring "cat")
        # It also matches "category tags" (contains the substring "cat"),
        # since ILIKE has no word-boundary concept
        assert data["total"] >= 1
        assert data["tags"][0]["title"] == "cat ears"  # Exact match should be first

    async def test_long_query_exact_match_prioritized(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that exact matches are prioritized in long query full-text search.

        This addresses the issue where searching for "maid" should return the "maid" tag
        first, even if there are other tags like "maid outfit" or "head maid" that also
        match the full-text search.
        """
        # Create tags with various "maid" matches
        maid_tag = Tags(title="maid", type=TagType.THEME)
        maid_outfit = Tags(title="maid outfit", type=TagType.THEME)
        head_maid = Tags(title="head maid", type=TagType.THEME)
        db_session.add_all([maid_tag, maid_outfit, head_maid])
        await db_session.commit()

        # Search for "maid" (4 chars) - should use full-text with exact match prioritization
        response = await client.get("/api/v1/tags?search=maid")
        assert response.status_code == 200
        data = response.json()

        assert data["total"] == 3
        # The exact match "maid" should be first
        assert data["tags"][0]["title"] == "maid"
        # Other matches should follow
        assert data["tags"][1]["title"] in ["maid outfit", "head maid"]
        assert data["tags"][2]["title"] in ["maid outfit", "head maid"]

    async def test_short_query_case_insensitive(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that short prefix queries are case-insensitive."""
        # Create test tags with mixed case
        tag1 = Tags(title="Sakura Kinomoto", type=TagType.CHARACTER)
        tag2 = Tags(title="sakura card", type=TagType.CHARACTER)
        tag3 = Tags(title="SAKURA", type=TagType.THEME)
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for lowercase "sa"
        response = await client.get("/api/v1/tags?search=sa")
        assert response.status_code == 200
        data = response.json()
        # Should find all tags starting with "sa" (case-insensitive)
        assert data["total"] == 3

    async def test_search_with_stopwords(self, client: AsyncClient, db_session: AsyncSession):
        """Test that search works correctly when query contains stopwords like 'The'.

        Postgres's case-insensitive substring match has no stopword concept, so
        "The Forgotten" matches directly on both words. Under MariaDB fulltext,
        "the" was a stopword, and combined with the `+` required operator the
        entire query would fail, which is why this case exists.
        """
        # Create tags with "The" in the title
        tag1 = Tags(title="The Forgotten Field", type=TagType.CHARACTER)
        tag2 = Tags(title="The 8th son? Are you kidding me?", type=TagType.CHARACTER)
        tag3 = Tags(title="Forgotten Dreams", type=TagType.CHARACTER)  # No "The"
        db_session.add_all([tag1, tag2, tag3])
        await db_session.commit()

        # Search for "The Forgotten" - should find "The Forgotten Field"
        response = await client.get("/api/v1/tags?search=The%20Forgotten")
        assert response.status_code == 200
        data = response.json()

        # Should find at least one result
        assert data["total"] >= 1, "Search for 'The Forgotten' should return results"
        titles = {tag["title"] for tag in data["tags"]}
        assert "The Forgotten Field" in titles, "Should find 'The Forgotten Field'"
        # Should NOT include "Forgotten Dreams": ILIKE per-word AND requires both
        # "The" and "Forgotten" as substrings, and "Forgotten Dreams" lacks "The"

    async def test_search_with_short_terms(self, client: AsyncClient, db_session: AsyncSession):
        """Test that search works when query contains very short terms (< 3 chars).

        Postgres's case-insensitive substring match has no per-word minimum
        length, so short terms like "F" still match directly. Under MariaDB
        fulltext, a minimum token size (default 3) meant short terms were
        ignored, and combined with the `+` required operator this could fail
        the whole query -- e.g. "The F" would return zero rows because "F" was
        below the minimum token size -- which is why this case exists.
        """
        # Create tags
        tag1 = Tags(title="The Forgotten Field", type=TagType.CHARACTER)
        tag2 = Tags(title="The Five Star Stories", type=TagType.CHARACTER)
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        # Search for "The F" - should still work by filtering out short terms
        response = await client.get("/api/v1/tags?search=The%20F")
        assert response.status_code == 200
        data = response.json()

        # With stopword and short term filtering, this becomes empty or just searches
        # based on valid terms. The important thing is it doesn't crash or return 0
        # when there are valid tags starting with "The F".
        # After fix: "The" is stopword, "F" is too short, so we might need fallback
        # For now, just ensure we get some results that match "The F" prefix
        assert data["total"] >= 1, "Search for 'The F' should return results"

    async def test_search_with_special_like_characters(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that LIKE special characters (% and _) are escaped in search.

        Without escaping, a search containing '%' or '_' would be interpreted
        as wildcards, potentially matching unintended results.
        """
        # Create tags with special characters in title
        tag1 = Tags(title="100% Orange Juice", type=TagType.CHARACTER)
        tag2 = Tags(title="Orange Soda", type=TagType.CHARACTER)
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        # Search for "100%" - should only find exact prefix match, not wildcard
        # The % should be escaped so it doesn't match everything
        response = await client.get("/api/v1/tags?search=100%25")  # URL encoded %
        assert response.status_code == 200
        data = response.json()

        # Should find "100% Orange Juice" but not "Orange Soda"
        assert data["total"] == 1
        assert data["tags"][0]["title"] == "100% Orange Juice"

    async def test_search_relevance_ranks_like_characters_literally(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """An underscore in the search is not a wildcard when ranking prefix matches.

        "qxz q_z" contains the search but does not start with it, so it ranks
        with the other contains-matches (alphabetically after "qaa q_z"), not
        ahead of them as a prefix match.
        """
        db_session.add_all(
            [
                Tags(title="qxz q_z", type=TagType.THEME),
                Tags(title="qaa q_z", type=TagType.THEME),
                Tags(title="q_z", type=TagType.THEME),
            ]
        )
        await db_session.commit()

        response = await client.get("/api/v1/tags", params={"search": "q_z"})

        assert response.status_code == 200
        assert [tag["title"] for tag in response.json()["tags"]] == ["q_z", "qaa q_z", "qxz q_z"]

    async def test_search_with_fulltext_special_characters(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that fulltext boolean operator characters are matched literally.

        Postgres's substring match treats all characters literally, including
        operator punctuation, so no boolean sanitization is needed. Under
        MariaDB fulltext BOOLEAN MODE, characters like +, -, *, ~, ", (), <, >,
        @ were operators, and without sanitization, searching for "C++" would create
        "+C++*" which interprets the extra + as operators.
        """
        # Create tags with special characters
        tag1 = Tags(title="C++ Programming", type=TagType.CHARACTER)
        tag2 = Tags(title="C Sharp Programming", type=TagType.CHARACTER)
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        # Search for "C++" - no stripping happens; the whole token "C++" is one
        # ILIKE '%C++%' substring match
        response = await client.get("/api/v1/tags?search=C%2B%2B")  # URL encoded C++
        assert response.status_code == 200
        data = response.json()

        # Should not crash and should return some results
        # ILIKE '%C++%' matches "C++ Programming"
        assert data["total"] >= 1

    async def test_hybrid_search_with_filters(self, client: AsyncClient, db_session: AsyncSession):
        """Test that fuzzy search works with other filters (type, exclude_aliases, etc)."""
        # Create test tags with different types
        tag1 = Tags(title="kinomoto sakura", type=TagType.CHARACTER)
        tag2 = Tags(title="sakura kinomoto", type=TagType.THEME)
        db_session.add_all([tag1, tag2])
        await db_session.commit()
        # alias_of must use tag1's real id; auto-increment doesn't reliably
        # start at 1 (e.g. under pytest-xdist test distribution)
        tag3 = Tags(title="sakura leaf", type=TagType.CHARACTER, alias_of=tag1.tag_id)
        db_session.add(tag3)
        await db_session.commit()

        # Search for "sakura" with type filter (CHARACTER only)
        response = await client.get("/api/v1/tags?search=sakura&type=4")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2  # Both CHARACTER tags
        for tag in data["tags"]:
            assert tag["type"] == TagType.CHARACTER

        # Search for "sakura" excluding aliases
        response = await client.get("/api/v1/tags?search=sakura&exclude_aliases=true")
        assert response.status_code == 200
        data = response.json()
        # Should not include alias tags
        for tag in data["tags"]:
            assert tag.get("is_alias") is False or tag.get("is_alias") is None

    async def test_search_term_with_underscores(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that searching for terms containing underscores works correctly.

        Postgres's substring match escapes underscore for LIKE (it would
        otherwise match any single character as a wildcard), so 'yano_0o0'
        matches literally. Under MariaDB InnoDB fulltext, underscore was a
        word character, not a delimiter, so 'yano_0o0' was indexed as a single
        token, which is why this case exists.
        """
        tag = Tags(title="Yano (yano_0o0)", type=TagType.CHARACTER)
        db_session.add(tag)
        await db_session.commit()

        response = await client.get("/api/v1/tags?search=yano_0o0")
        assert response.status_code == 200
        data = response.json()

        assert data["total"] >= 1, "Search for 'yano_0o0' should find 'Yano (yano_0o0)'"
        titles = {tag["title"] for tag in data["tags"]}
        assert "Yano (yano_0o0)" in titles


@pytest.mark.api
class TestGetTag:
    """Tests for GET /api/v1/tags/{tag_id} endpoint."""

    async def test_get_tag_by_id(self, client: AsyncClient, db_session: AsyncSession):
        """Test getting a tag by ID."""
        tag = Tags(title="Test Tag", desc="Test description", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["tag_id"] == tag.tag_id
        assert data["title"] == "Test Tag"
        assert data["total_image_count"] == 0  # No images yet

    async def test_get_nonexistent_tag(self, client: AsyncClient):
        """Test getting a tag that doesn't exist."""
        response = await client.get("/api/v1/tags/999999")
        assert response.status_code == 404

    async def test_get_tag_includes_creator_and_date(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that getting a tag includes the creator user and creation date."""
        # Create user who will create the tag
        user = Users(
            username="tagcreator",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="tagcreator@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)

        # Create tag with user_id
        tag = Tags(
            title="User Tag",
            desc="Tag with creator",
            type=TagType.THEME,
            user_id=user.user_id,
        )
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Get tag
        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        # Verify creator information is included
        assert "created_by" in data
        assert data["created_by"] is not None
        assert data["created_by"]["user_id"] == user.user_id
        assert data["created_by"]["username"] == "tagcreator"

        # Verify creation date is included
        assert "date_added" in data
        assert data["date_added"] is not None

    async def test_get_tag_includes_creator_avatar_url(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Ensure created_by includes avatar_url when user has an avatar"""
        from app.config import settings

        user = Users(
            username="avataruser",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="avataruser@example.com",
            active=1,
            admin=0,
            avatar="avatar.png",
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)

        tag = Tags(
            title="Avatar Tag",
            desc="Tag with avatar creator",
            type=TagType.THEME,
            user_id=user.user_id,
        )
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        assert data["created_by"]["avatar"] == "avatar.png"
        assert (
            data["created_by"]["avatar_url"]
            == f"{settings.IMAGE_BASE_URL}/images/avatars/avatar.png"
        )

    async def test_get_tag_includes_creator_groups(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that getting a tag includes the creator's groups for username coloring."""
        from app.models.permissions import Groups, UserGroups

        # Create user who will create the tag
        user = Users(
            username="groupedcreator",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="groupedcreator@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)

        # Create groups
        mod_group = Groups(title="mods", desc="Moderators")
        artist_group = Groups(title="artists", desc="Verified artists")
        db_session.add_all([mod_group, artist_group])
        await db_session.commit()
        await db_session.refresh(mod_group)
        await db_session.refresh(artist_group)

        # Add user to groups
        user_mod = UserGroups(user_id=user.user_id, group_id=mod_group.group_id)
        user_artist = UserGroups(user_id=user.user_id, group_id=artist_group.group_id)
        db_session.add_all([user_mod, user_artist])
        await db_session.commit()

        # Create tag with user_id
        tag = Tags(
            title="Grouped Creator Tag",
            desc="Tag created by user with groups",
            type=TagType.THEME,
            user_id=user.user_id,
        )
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Get tag
        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        # Verify creator includes groups
        assert "created_by" in data
        assert data["created_by"] is not None
        assert data["created_by"]["user_id"] == user.user_id
        assert data["created_by"]["username"] == "groupedcreator"
        assert "groups" in data["created_by"]
        assert set(data["created_by"]["groups"]) == {"mods", "artists"}

    async def test_get_tag_with_aliases(self, client: AsyncClient, db_session: AsyncSession):
        """Test that getting a tag includes its aliases (tags that redirect to it)."""
        # Create canonical tag
        canonical = Tags(title="Canonical Tag", desc="The main tag", type=TagType.THEME)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        # Create alias tags pointing to canonical
        alias1 = Tags(
            title="Alias One", desc="First alias", type=TagType.THEME, alias_of=canonical.tag_id
        )
        alias2 = Tags(
            title="Alias Two", desc="Second alias", type=TagType.THEME, alias_of=canonical.tag_id
        )
        db_session.add_all([alias1, alias2])
        await db_session.commit()

        # Get canonical tag - should include aliases
        response = await client.get(f"/api/v1/tags/{canonical.tag_id}")
        assert response.status_code == 200
        data = response.json()

        assert "aliases" in data
        assert len(data["aliases"]) == 2
        alias_titles = {a["title"] for a in data["aliases"]}
        assert alias_titles == {"Alias One", "Alias Two"}

    async def test_get_tag_without_aliases(self, client: AsyncClient, db_session: AsyncSession):
        """Test that a tag without aliases returns an empty aliases list."""
        tag = Tags(title="Standalone Tag", desc="No aliases", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()

        assert "aliases" in data
        assert data["aliases"] == []

    async def test_get_alias_tag_shows_sibling_aliases(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that viewing an alias tag shows all aliases of the resolved (canonical) tag."""
        # Create canonical tag
        canonical = Tags(title="Canonical", desc="Main tag", type=TagType.THEME)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        # Create multiple alias tags
        alias1 = Tags(
            title="Alias A", desc="First alias", type=TagType.THEME, alias_of=canonical.tag_id
        )
        alias2 = Tags(
            title="Alias B", desc="Second alias", type=TagType.THEME, alias_of=canonical.tag_id
        )
        db_session.add_all([alias1, alias2])
        await db_session.commit()
        await db_session.refresh(alias1)
        await db_session.refresh(alias2)

        # Get alias1 - should show both aliases (sibling aliases of the same canonical tag)
        response = await client.get(f"/api/v1/tags/{alias1.tag_id}")
        assert response.status_code == 200
        data = response.json()

        # Verify this tag is marked as an alias
        assert data["is_alias"] is True
        assert data["aliased_tag_id"] == canonical.tag_id

        # Verify aliases shows all tags pointing to the canonical tag (both alias1 and alias2)
        assert "aliases" in data
        assert len(data["aliases"]) == 2
        alias_titles = {a["title"] for a in data["aliases"]}
        assert alias_titles == {"Alias A", "Alias B"}

    async def test_total_image_count_anonymous_excludes_non_public(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """Anonymous users should only see public-status images in total_image_count."""
        from app.config import ImageStatus

        tag = Tags(title="Count Test Tag", type=TagType.THEME)
        db_session.add(tag)
        await db_session.flush()

        # Create images with various statuses
        statuses = [
            ImageStatus.ACTIVE,  # public
            ImageStatus.ACTIVE,  # public
            ImageStatus.SPOILER,  # public
            ImageStatus.REPOST,  # public
            ImageStatus.OTHER,  # non-public (status=0)
            ImageStatus.INAPPROPRIATE,  # non-public (status=-2)
        ]
        for i, status_val in enumerate(statuses):
            img_data = sample_image_data.copy()
            img_data.update(
                {
                    "filename": f"count-test-{i}",
                    "md5_hash": f"counttest{i:018d}",
                    "status": status_val,
                }
            )
            img = Images(**img_data)
            db_session.add(img)
            await db_session.flush()
            db_session.add(TagLinks(tag_id=tag.tag_id, image_id=img.image_id))

        await db_session.commit()

        # Anonymous request - should only count public statuses (ACTIVE, SPOILER, REPOST)
        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["total_image_count"] == 4  # 2 ACTIVE + 1 SPOILER + 1 REPOST

    async def test_total_image_count_show_all_images_sees_all(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """User with show_all_images=1 should see all images in total_image_count."""
        from app.config import ImageStatus
        from app.core.security import create_access_token

        user = Users(
            username="showall_user",
            email="showall@test.com",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            show_all_images=1,
            active=1,
        )
        db_session.add(user)
        await db_session.flush()

        tag = Tags(title="Show All Count Tag", type=TagType.THEME)
        db_session.add(tag)
        await db_session.flush()

        statuses = [
            ImageStatus.ACTIVE,
            ImageStatus.SPOILER,
            ImageStatus.OTHER,
            ImageStatus.INAPPROPRIATE,
        ]
        for i, status_val in enumerate(statuses):
            img_data = sample_image_data.copy()
            img_data.update(
                {
                    "filename": f"showall-test-{i}",
                    "md5_hash": f"showalltest{i:015d}",
                    "status": status_val,
                }
            )
            img = Images(**img_data)
            db_session.add(img)
            await db_session.flush()
            db_session.add(TagLinks(tag_id=tag.tag_id, image_id=img.image_id))

        await db_session.commit()

        token = create_access_token(user.user_id)
        response = await client.get(
            f"/api/v1/tags/{tag.tag_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["total_image_count"] == 4  # All statuses visible

    async def test_total_image_count_show_all_images_0_excludes_non_public(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """User with show_all_images=0 sees public images + own non-public images."""
        from app.config import ImageStatus
        from app.core.security import create_access_token

        user = Users(
            username="noshowuser",
            email="noshow@test.com",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            show_all_images=0,
            active=1,
        )
        db_session.add(user)
        await db_session.flush()

        tag = Tags(title="No Show All Count Tag", type=TagType.THEME)
        db_session.add(tag)
        await db_session.flush()

        # Other user's images (various statuses)
        statuses = [
            ImageStatus.ACTIVE,
            ImageStatus.SPOILER,
            ImageStatus.OTHER,
            ImageStatus.INAPPROPRIATE,
        ]
        for i, status_val in enumerate(statuses):
            img_data = sample_image_data.copy()
            img_data.update(
                {
                    "filename": f"noshow-test-{i}",
                    "md5_hash": f"noshowtest{i:015d}",
                    "status": status_val,
                }
            )
            img = Images(**img_data)
            db_session.add(img)
            await db_session.flush()
            db_session.add(TagLinks(tag_id=tag.tag_id, image_id=img.image_id))

        # User's own non-public image (should be counted)
        own_img_data = sample_image_data.copy()
        own_img_data.update(
            {
                "filename": "noshow-own",
                "md5_hash": "noshowown" + "0" * 16,
                "status": ImageStatus.OTHER,
                "user_id": user.user_id,
            }
        )
        own_img = Images(**own_img_data)
        db_session.add(own_img)
        await db_session.flush()
        db_session.add(TagLinks(tag_id=tag.tag_id, image_id=own_img.image_id))

        await db_session.commit()

        token = create_access_token(user.user_id)
        response = await client.get(
            f"/api/v1/tags/{tag.tag_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        data = response.json()
        # 2 public (ACTIVE + SPOILER) + 1 own non-public = 3
        assert data["total_image_count"] == 3

    async def test_total_image_count_hide_reposts_excludes_reposts(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """hide_reposts=1 (show_all=0) excludes REPOST images from total_image_count."""
        from app.config import ImageStatus
        from app.core.security import create_access_token

        user = Users(
            username="hidereposts_user",
            email="hidereposts@test.com",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            show_all_images=0,
            hide_reposts=1,
            active=1,
        )
        db_session.add(user)
        await db_session.flush()

        tag = Tags(title="Hide Reposts Count Tag", type=TagType.THEME)
        db_session.add(tag)
        await db_session.flush()

        statuses = [ImageStatus.ACTIVE, ImageStatus.ACTIVE, ImageStatus.SPOILER, ImageStatus.REPOST]
        for i, status_val in enumerate(statuses):
            img_data = sample_image_data.copy()
            img_data.update(
                {
                    "filename": f"hidereposts-{i}",
                    "md5_hash": f"hidereposts{i:015d}",
                    "status": status_val,
                }
            )
            img = Images(**img_data)
            db_session.add(img)
            await db_session.flush()
            db_session.add(TagLinks(tag_id=tag.tag_id, image_id=img.image_id))
        await db_session.commit()

        token = create_access_token(user.user_id)
        response = await client.get(
            f"/api/v1/tags/{tag.tag_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        # 2 ACTIVE + 1 SPOILER; the REPOST is excluded by hide_reposts.
        assert response.json()["total_image_count"] == 3

    async def test_total_image_count_show_all_with_hide_reposts(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """show_all_images=1 + hide_reposts=1: sees all statuses EXCEPT repost. Exercises the
        join-added-by-hide_reposts path (show_all skips its own join)."""
        from app.config import ImageStatus
        from app.core.security import create_access_token

        user = Users(
            username="showall_hide_user",
            email="showall_hide@test.com",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            show_all_images=1,
            hide_reposts=1,
            active=1,
        )
        db_session.add(user)
        await db_session.flush()

        tag = Tags(title="Show All Hide Reposts Tag", type=TagType.THEME)
        db_session.add(tag)
        await db_session.flush()

        statuses = [ImageStatus.ACTIVE, ImageStatus.OTHER, ImageStatus.REPOST]
        for i, status_val in enumerate(statuses):
            img_data = sample_image_data.copy()
            img_data.update(
                {
                    "filename": f"showallhide-{i}",
                    "md5_hash": f"showallhide{i:015d}",
                    "status": status_val,
                }
            )
            img = Images(**img_data)
            db_session.add(img)
            await db_session.flush()
            db_session.add(TagLinks(tag_id=tag.tag_id, image_id=img.image_id))
        await db_session.commit()

        token = create_access_token(user.user_id)
        response = await client.get(
            f"/api/v1/tags/{tag.tag_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        # ACTIVE + OTHER visible (show_all), REPOST excluded by hide_reposts = 2
        assert response.json()["total_image_count"] == 2


@pytest.mark.api
class TestGetImagesByTag:
    """Tests for GET /api/v1/tags/{tag_id}/images endpoint."""

    async def test_get_images_by_tag(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """Test getting images with a specific tag."""
        # Create tag
        tag = Tags(title="sunset", desc="Sunset scenes", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Create images
        images = []
        for i in range(3):
            image_data = sample_image_data.copy()
            image_data["filename"] = f"sunset-{i}"
            image_data["md5_hash"] = f"sunset{i:021d}"
            image = Images(**image_data)
            db_session.add(image)
            images.append(image)
        await db_session.commit()

        # Link images to tag
        for image in images:
            await db_session.refresh(image)
            tag_link = TagLinks(tag_id=tag.tag_id, image_id=image.image_id)
            db_session.add(tag_link)
        await db_session.commit()

        response = await client.get(f"/api/v1/tags/{tag.tag_id}/images")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 3

    async def test_get_images_by_nonexistent_tag(self, client: AsyncClient):
        """Test getting images for non-existent tag."""
        response = await client.get("/api/v1/tags/999999/images")
        assert response.status_code == 404

    async def test_get_images_by_tag_with_depth_0(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """tag_depth=0 should only return images tagged with the exact tag, not children."""
        # Create parent tag
        parent = Tags(title="clothing", desc="Parent", type=TagType.THEME)
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        # Create child tag
        child = Tags(
            title="dress",
            desc="Child of clothing",
            type=TagType.THEME,
            inheritedfrom_id=parent.tag_id,
        )
        db_session.add(child)
        await db_session.commit()
        await db_session.refresh(child)

        # Image tagged with parent directly
        image1_data = sample_image_data.copy()
        image1_data["filename"] = "parent-img"
        image1_data["md5_hash"] = "a" * 32
        image1 = Images(**image1_data)
        db_session.add(image1)
        await db_session.flush()

        # Image tagged with child only
        image2_data = sample_image_data.copy()
        image2_data["filename"] = "child-img"
        image2_data["md5_hash"] = "b" * 32
        image2 = Images(**image2_data)
        db_session.add(image2)
        await db_session.flush()

        tag_link1 = TagLinks(tag_id=parent.tag_id, image_id=image1.image_id)
        tag_link2 = TagLinks(tag_id=child.tag_id, image_id=image2.image_id)
        db_session.add_all([tag_link1, tag_link2])
        await db_session.commit()

        # tag_depth=0: only exact tag, no children
        response = await client.get(f"/api/v1/tags/{parent.tag_id}/images?tag_depth=0")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["images"][0]["image_id"] == image1.image_id

    async def test_get_images_by_tag_default_depth(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """No tag_depth should return full hierarchy (default behavior)."""
        # Create parent → child hierarchy
        parent = Tags(title="clothing", desc="Parent", type=TagType.THEME)
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        child = Tags(
            title="dress",
            type=TagType.THEME,
            inheritedfrom_id=parent.tag_id,
        )
        db_session.add(child)
        await db_session.commit()
        await db_session.refresh(child)

        # Image tagged with child only
        image = Images(**sample_image_data)
        db_session.add(image)
        await db_session.flush()

        tag_link = TagLinks(tag_id=child.tag_id, image_id=image.image_id)
        db_session.add(tag_link)
        await db_session.commit()

        # No tag_depth: full hierarchy, should find child-tagged image
        response = await client.get(f"/api/v1/tags/{parent.tag_id}/images")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["images"][0]["image_id"] == image.image_id


@pytest.mark.api
class TestCreateTag:
    """Tests for POST /api/v1/tags endpoint (admin only)."""

    async def test_create_tag_as_admin(self, client: AsyncClient, db_session: AsyncSession):
        """Test creating a tag as admin."""
        # Create TAG_CREATE permission
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminuser",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_CREATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminuser", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Create tag
        tag_data = {
            "title": "new tag",
            "desc": "A new test tag",
            "type": TagType.THEME,
        }
        response = await client.post(
            "/api/v1/tags",
            json=tag_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["title"] == "new tag"
        assert data["type"] == TagType.THEME

        # Verify user_id is stored in database
        tag_result = await db_session.execute(select(Tags).where(Tags.tag_id == data["tag_id"]))
        created_tag = tag_result.scalar_one()
        assert created_tag.user_id == admin.user_id

    async def test_create_tag_with_overlong_description_returns_422(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A create with a description past the 200-char limit returns 422, not 500."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincreatelong",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincreatelong@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincreatelong", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.post(
            "/api/v1/tags",
            json={"title": "long desc create", "desc": "x" * 201, "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_create_tag_description_trimmed_before_length_check(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A description that fits the limit after trimming is accepted, not rejected
        for its trailing whitespace (the limit applies to the stored value)."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincreatetrim",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincreatetrim@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincreatetrim", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # 200 real chars + trailing whitespace: 202 raw, 200 after strip.
        response = await client.post(
            "/api/v1/tags",
            json={"title": "trim desc create", "desc": ("x" * 200) + "  ", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        assert response.json()["desc"] == "x" * 200

    async def test_create_tag_as_non_admin(self, client: AsyncClient, db_session: AsyncSession):
        """Test non-admin user cannot create tags."""
        # Create regular user
        user = Users(
            username="regularuser",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="regular@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "regularuser", "password": "Password123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to create tag
        tag_data = {
            "title": "forbidden tag",
            "desc": "Should not be created",
            "type": TagType.THEME,
        }
        response = await client.post(
            "/api/v1/tags",
            json=tag_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 403

    async def test_create_tag_unauthenticated(self, client: AsyncClient):
        """Test creating tag without authentication."""
        tag_data = {
            "title": "unauthenticated tag",
            "desc": "Should not be created",
            "type": TagType.THEME,
        }
        response = await client.post("/api/v1/tags", json=tag_data)
        assert response.status_code == 401

    async def test_create_duplicate_tag(self, client: AsyncClient, db_session: AsyncSession):
        """Test creating a duplicate tag."""
        # Create TAG_CREATE permission
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminuser2",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin2@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_CREATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create existing tag
        existing_tag = Tags(title="existing", desc="Already exists", type=TagType.THEME)
        db_session.add(existing_tag)
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminuser2", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to create duplicate tag
        tag_data = {
            "title": "existing",
            "desc": "Duplicate",
            "type": TagType.THEME,
        }
        response = await client.post(
            "/api/v1/tags",
            json=tag_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 409

    async def test_create_duplicate_tag_with_preexisting_case_variants(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test creating a duplicate tag when case variants already exist returns 409, not 500."""
        # Create TAG_CREATE permission
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindupe3",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindupe3@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_CREATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create two case-variant tags (simulating legacy data)
        db_session.add(Tags(title="Duplicate", desc="", type=TagType.THEME))
        db_session.add(Tags(title="duplicate", desc="", type=TagType.THEME))
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindupe3", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to create another case variant - should get 409, not 500
        response = await client.post(
            "/api/v1/tags",
            json={"title": "DUPLICATE", "desc": "", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 409

    async def test_create_tag_rejects_alias_as_parent(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that creating a tag with an alias tag as parent is rejected."""
        # Create TAG_CREATE permission
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admin_alias_parent",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin_alias_parent@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_CREATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag and alias tag
        canonical = Tags(title="swimsuit", desc="", type=TagType.THEME)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        alias = Tags(title="bathing suit", desc="", type=TagType.THEME, alias_of=canonical.tag_id)
        db_session.add(alias)
        await db_session.commit()
        await db_session.refresh(alias)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_alias_parent", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to create a tag with the alias as parent
        response = await client.post(
            "/api/v1/tags",
            json={
                "title": "bikini",
                "type": TagType.THEME,
                "inheritedfrom_id": alias.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "alias" in detail.lower()
        assert str(canonical.tag_id) in detail
        assert "swimsuit" in detail

    async def test_create_tag_with_canonical_parent_succeeds(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that creating a tag with a canonical (non-alias) parent succeeds."""
        # Create TAG_CREATE permission
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admin_canon_parent",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin_canon_parent@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create canonical parent tag (not an alias)
        parent = Tags(title="swimsuit canon", desc="", type=TagType.THEME)
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_canon_parent", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Create child tag with canonical parent — should succeed
        response = await client.post(
            "/api/v1/tags",
            json={
                "title": "bikini canon",
                "type": TagType.THEME,
                "inheritedfrom_id": parent.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

    async def test_create_tag_rejects_cross_type_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test creating a tag with alias_of pointing to a different type is rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admin_cross_create",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincrosscreate@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        # Create a source tag to be the alias target
        source = Tags(title="Target Source", desc="source", type=TagType.SOURCE)
        db_session.add(source)
        await db_session.commit()
        await db_session.refresh(source)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_cross_create", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to create a CHARACTER tag aliased to a SOURCE tag
        response = await client.post(
            "/api/v1/tags",
            json={
                "title": "Cross Type Alias",
                "type": TagType.CHARACTER,
                "alias_of": source.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "different type" in response.json()["detail"]

    async def test_create_tag_rejects_alias_to_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test creating a tag aliased to another alias is rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admin_chain_create",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminchaincreate@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        canonical = Tags(title="Canonical Tag", desc="canonical", type=TagType.CHARACTER)
        alias = Tags(title="Alias Tag", desc="alias", type=TagType.CHARACTER, alias_of=None)
        db_session.add_all([canonical, alias])
        await db_session.commit()
        await db_session.refresh(canonical)
        await db_session.refresh(alias)

        # Make alias point to canonical
        alias.alias_of = canonical.tag_id
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_chain_create", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to create a new tag aliased to the alias (chain)
        response = await client.post(
            "/api/v1/tags",
            json={
                "title": "Chain Alias",
                "type": TagType.CHARACTER,
                "alias_of": alias.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "itself an alias" in response.json()["detail"]


@pytest.mark.api
class TestUpdateTag:
    """Tests for PUT /api/v1/tags/{tag_id} endpoint (admin only)."""

    async def test_update_tag_as_admin(self, client: AsyncClient, db_session: AsyncSession):
        """Test admin updating a tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminupdate",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminupdate@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create tag to update
        tag = Tags(title="old title", desc="old description", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminupdate", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Update tag
        update_data = {
            "title": "new title",
            "desc": "new description",
            "type": TagType.CHARACTER,
        }
        response = await client.put(
            f"/api/v1/tags/{tag.tag_id}",
            json=update_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["title"] == "new title"
        assert data["type"] == TagType.CHARACTER

    async def test_update_tag_with_overlong_description_returns_422(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A description past the 200-char column limit is rejected with 422, not 500."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminlongdesc",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminlongdesc@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        tag = Tags(title="tag with desc", desc="short", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminlongdesc", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        update_data = {
            "title": "tag with desc",
            "desc": "x" * 201,  # one over the VARCHAR(200) limit
            "type": TagType.THEME,
        }
        response = await client.put(
            f"/api/v1/tags/{tag.tag_id}",
            json=update_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_update_tag_as_non_admin(self, client: AsyncClient, db_session: AsyncSession):
        """Test non-admin cannot update tags."""
        # Create regular user
        user = Users(
            username="regularupdate",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="regularupdate@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)

        # Create tag
        tag = Tags(title="tag to update", desc="description", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "regularupdate", "password": "Password123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to update tag
        update_data = {
            "title": "hacked title",
            "desc": "hacked description",
            "type": TagType.THEME,
        }
        response = await client.put(
            f"/api/v1/tags/{tag.tag_id}",
            json=update_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 403

    async def test_update_tag_rejects_duplicate_title_and_type(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that renaming a tag to a (title, type) that already exists returns 409."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindupeupdate",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindupeupdate@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create two tags with different titles but same type
        existing_tag = Tags(title="existing tag", desc="", type=TagType.THEME)
        tag_to_rename = Tags(title="rename me", desc="", type=TagType.THEME)
        db_session.add_all([existing_tag, tag_to_rename])
        await db_session.commit()
        await db_session.refresh(tag_to_rename)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindupeupdate", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to rename tag to existing (title, type) combo
        response = await client.put(
            f"/api/v1/tags/{tag_to_rename.tag_id}",
            json={"title": "existing tag", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 409
        assert "already exists" in response.json()["detail"].lower()

    async def test_update_tag_allows_capitalization_fix(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that renaming a tag to fix capitalization is allowed."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admincapfix",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincapfix@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create tag with lowercase title
        tag = Tags(title="some tag", desc="", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincapfix", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Fix capitalization
        response = await client.put(
            f"/api/v1/tags/{tag.tag_id}",
            json={"title": "Some Tag", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        assert response.json()["title"] == "Some Tag"

    async def test_update_tag_rejects_alias_as_parent(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that setting an alias tag as parent via update is rejected."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admin_alias_parent_upd",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin_alias_parent_upd@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag, alias tag, and a child tag
        canonical = Tags(title="swimsuit upd", desc="", type=TagType.THEME)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        alias = Tags(
            title="bathing suit upd", desc="", type=TagType.THEME, alias_of=canonical.tag_id
        )
        child = Tags(title="bikini upd", desc="", type=TagType.THEME)
        db_session.add_all([alias, child])
        await db_session.commit()
        await db_session.refresh(alias)
        await db_session.refresh(child)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_alias_parent_upd", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to set the alias as parent of the child tag
        response = await client.put(
            f"/api/v1/tags/{child.tag_id}",
            json={
                "title": "bikini upd",
                "type": TagType.THEME,
                "inheritedfrom_id": alias.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "alias" in detail.lower()
        assert str(canonical.tag_id) in detail
        assert "swimsuit upd" in detail

    async def test_update_tag_rejects_aliasing_parent_with_children(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that making a tag with children into an alias is rejected."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admin_parent_alias",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin_parent_alias@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create parent tag and child tags
        parent = Tags(title="swimwear", desc="", type=TagType.THEME)
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        child1 = Tags(
            title="bikini child", desc="", type=TagType.THEME, inheritedfrom_id=parent.tag_id
        )
        child2 = Tags(
            title="one-piece", desc="", type=TagType.THEME, inheritedfrom_id=parent.tag_id
        )
        db_session.add_all([child1, child2])
        await db_session.commit()
        await db_session.refresh(child1)
        await db_session.refresh(child2)

        # Create another tag to alias to
        alias_target = Tags(title="swimsuit target", desc="", type=TagType.THEME)
        db_session.add(alias_target)
        await db_session.commit()
        await db_session.refresh(alias_target)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_parent_alias", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to make the parent tag an alias
        response = await client.put(
            f"/api/v1/tags/{parent.tag_id}",
            json={
                "title": "swimwear",
                "type": TagType.THEME,
                "alias_of": alias_target.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "children" in detail.lower()
        assert "bikini child" in detail
        assert "one-piece" in detail

    async def test_update_tag_alias_without_children_succeeds(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that a tag without children can be made into an alias."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admin_alias_ok",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin_alias_ok@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create two tags — no parent-child relationship
        canonical = Tags(title="canon no kids", desc="", type=TagType.THEME)
        childless = Tags(title="childless tag", desc="", type=TagType.THEME)
        db_session.add_all([canonical, childless])
        await db_session.commit()
        await db_session.refresh(canonical)
        await db_session.refresh(childless)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_alias_ok", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Make childless tag an alias — should succeed
        response = await client.put(
            f"/api/v1/tags/{childless.tag_id}",
            json={
                "title": "childless tag",
                "type": TagType.THEME,
                "alias_of": canonical.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

    async def test_update_tag_rejects_self_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that a tag cannot be aliased to itself."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admin_selfalias",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin_selfalias@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        tag = Tags(title="Self Ref Tag", desc="", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin_selfalias", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{tag.tag_id}",
            json={"title": "Self Ref Tag", "alias_of": tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "cannot be an alias of itself" in response.json()["detail"].lower()

    async def test_setting_alias_migrates_tag_links(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that when a tag is aliased, its existing tag_links are migrated to the canonical tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminalias",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminalias@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag and alias tag
        canonical_tag = Tags(title="Tobise Tomoe", desc="canonical", type=TagType.CHARACTER)
        alias_tag = Tags(title="Tomoe Tobise", desc="alias", type=TagType.CHARACTER)
        db_session.add_all([canonical_tag, alias_tag])
        await db_session.commit()
        await db_session.refresh(canonical_tag)
        await db_session.refresh(alias_tag)

        # Create images and link them to the alias tag
        image1 = Images(
            filename="alias-test-001",
            ext="jpg",
            original_filename="test1.jpg",
            md5_hash="a" * 32,
            filesize=1000,
            width=100,
            height=100,
            rating=0.0,
            user_id=admin.user_id,
            status=1,
        )
        image2 = Images(
            filename="alias-test-002",
            ext="jpg",
            original_filename="test2.jpg",
            md5_hash="b" * 32,
            filesize=1000,
            width=100,
            height=100,
            rating=0.0,
            user_id=admin.user_id,
            status=1,
        )
        db_session.add_all([image1, image2])
        await db_session.commit()
        await db_session.refresh(image1)
        await db_session.refresh(image2)

        # Link images to the alias tag
        link1 = TagLinks(tag_id=alias_tag.tag_id, image_id=image1.image_id, user_id=admin.user_id)
        link2 = TagLinks(tag_id=alias_tag.tag_id, image_id=image2.image_id, user_id=admin.user_id)
        db_session.add_all([link1, link2])
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminalias", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Set alias_of on the alias tag
        response = await client.put(
            f"/api/v1/tags/{alias_tag.tag_id}",
            json={"title": "Tomoe Tobise", "alias_of": canonical_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Verify tag_links were migrated to canonical tag
        result = await db_session.execute(
            select(TagLinks).where(TagLinks.tag_id == canonical_tag.tag_id)
        )
        canonical_links = result.all()
        assert len(canonical_links) == 2

        # Verify no links remain on the alias tag
        result = await db_session.execute(
            select(TagLinks).where(TagLinks.tag_id == alias_tag.tag_id)
        )
        alias_links = result.all()
        assert len(alias_links) == 0

    async def test_setting_alias_migrates_external_links(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that when a tag is aliased, its external links are migrated to the canonical tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminextlink",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminextlink@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag and alias tag
        canonical_tag = Tags(title="Sakura Miko", desc="canonical", type=TagType.CHARACTER)
        alias_tag = Tags(title="Miko Sakura", desc="alias", type=TagType.CHARACTER)
        db_session.add_all([canonical_tag, alias_tag])
        await db_session.commit()
        await db_session.refresh(canonical_tag)
        await db_session.refresh(alias_tag)

        # Add external links to the alias tag
        ext_link1 = TagExternalLinks(tag_id=alias_tag.tag_id, url="https://twitter.com/sakuramiko")
        ext_link2 = TagExternalLinks(tag_id=alias_tag.tag_id, url="https://pixiv.net/users/999")
        db_session.add_all([ext_link1, ext_link2])
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminextlink", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Set alias_of on the alias tag
        response = await client.put(
            f"/api/v1/tags/{alias_tag.tag_id}",
            json={"title": "Miko Sakura", "alias_of": canonical_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Verify external links were migrated to canonical tag
        result = await db_session.execute(
            select(TagExternalLinks).where(TagExternalLinks.tag_id == canonical_tag.tag_id)
        )
        canonical_ext_links = result.all()
        assert len(canonical_ext_links) == 2

        # Verify no external links remain on the alias tag
        result = await db_session.execute(
            select(TagExternalLinks).where(TagExternalLinks.tag_id == alias_tag.tag_id)
        )
        alias_ext_links = result.all()
        assert len(alias_ext_links) == 0

    async def test_setting_alias_migrates_external_links_with_conflicts(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that duplicate external links are handled when migrating during alias."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminextconf",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminextconf@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag and alias tag
        canonical_tag = Tags(title="Usada Pekora", desc="canonical", type=TagType.CHARACTER)
        alias_tag = Tags(title="Pekora Usada", desc="alias", type=TagType.CHARACTER)
        db_session.add_all([canonical_tag, alias_tag])
        await db_session.commit()
        await db_session.refresh(canonical_tag)
        await db_session.refresh(alias_tag)

        # Same URL exists on both tags (conflict scenario)
        shared_url = "https://twitter.com/usadapekora"
        unique_url = "https://pixiv.net/users/888"
        ext_link_canonical = TagExternalLinks(tag_id=canonical_tag.tag_id, url=shared_url)
        ext_link_alias_dup = TagExternalLinks(tag_id=alias_tag.tag_id, url=shared_url)
        ext_link_alias_unique = TagExternalLinks(tag_id=alias_tag.tag_id, url=unique_url)
        db_session.add_all([ext_link_canonical, ext_link_alias_dup, ext_link_alias_unique])
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminextconf", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Set alias_of on the alias tag
        response = await client.put(
            f"/api/v1/tags/{alias_tag.tag_id}",
            json={"title": "Pekora Usada", "alias_of": canonical_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Verify canonical tag has both URLs (no duplicates)
        result = await db_session.execute(
            select(TagExternalLinks).where(TagExternalLinks.tag_id == canonical_tag.tag_id)
        )
        canonical_ext_links = result.all()
        canonical_urls = {row[0].url for row in canonical_ext_links}
        assert canonical_urls == {shared_url, unique_url}

        # Verify no external links remain on the alias tag
        result = await db_session.execute(
            select(TagExternalLinks).where(TagExternalLinks.tag_id == alias_tag.tag_id)
        )
        alias_ext_links = result.all()
        assert len(alias_ext_links) == 0

    async def test_setting_alias_updates_usage_counts(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that usage_count is recalculated after alias migration.

        When tag_links are migrated from alias to canonical via UPDATE, the
        database triggers (INSERT/DELETE) don't fire. The application must
        explicitly recalculate usage_count for both tags.
        """
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminusagecount",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminusagecount@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag and alias tag
        canonical_tag = Tags(title="Henge Usage", desc="canonical", type=TagType.CHARACTER)
        alias_tag = Tags(title="Zenra Usage", desc="alias", type=TagType.CHARACTER)
        db_session.add_all([canonical_tag, alias_tag])
        await db_session.commit()
        await db_session.refresh(canonical_tag)
        await db_session.refresh(alias_tag)

        # Create images and link them to the alias tag
        images = []
        for i in range(3):
            img = Images(
                filename=f"usage-count-test-{i:03d}",
                ext="jpg",
                original_filename=f"test{i}.jpg",
                md5_hash=f"{i:032d}",
                filesize=1000,
                width=100,
                height=100,
                rating=0.0,
                user_id=admin.user_id,
                status=1,
            )
            images.append(img)
        db_session.add_all(images)
        await db_session.commit()
        for img in images:
            await db_session.refresh(img)

        # Link all 3 images to the alias tag (triggers increment alias usage_count to 3)
        for img in images:
            db_session.add(
                TagLinks(tag_id=alias_tag.tag_id, image_id=img.image_id, user_id=admin.user_id)
            )
        await db_session.commit()

        # Verify initial usage_counts via trigger
        await db_session.refresh(alias_tag)
        await db_session.refresh(canonical_tag)
        assert alias_tag.usage_count == 3
        assert canonical_tag.usage_count == 0

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminusagecount", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Set alias_of on the alias tag — migrates tag_links to canonical
        response = await client.put(
            f"/api/v1/tags/{alias_tag.tag_id}",
            json={"title": "Zenra Usage", "alias_of": canonical_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Refresh to get updated values from DB
        await db_session.refresh(canonical_tag)
        await db_session.refresh(alias_tag)

        # Canonical tag should now have usage_count == 3 (all links migrated to it)
        assert canonical_tag.usage_count == 3, (
            f"Canonical usage_count should be 3, got {canonical_tag.usage_count}"
        )
        # Alias tag should now have usage_count == 0 (all links moved away)
        assert alias_tag.usage_count == 0, (
            f"Alias usage_count should be 0, got {alias_tag.usage_count}"
        )

    async def test_setting_alias_handles_duplicate_links(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that migrating tag_links skips images already linked to the canonical tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminaliasdup",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminaliasdup@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create canonical tag and alias tag
        canonical_tag = Tags(title="Canonical Dup", desc="canonical", type=TagType.CHARACTER)
        alias_tag = Tags(title="Alias Dup", desc="alias", type=TagType.CHARACTER)
        db_session.add_all([canonical_tag, alias_tag])
        await db_session.commit()
        await db_session.refresh(canonical_tag)
        await db_session.refresh(alias_tag)

        # Create image
        image = Images(
            filename="alias-dup-test-001",
            ext="jpg",
            original_filename="test.jpg",
            md5_hash="c" * 32,
            filesize=1000,
            width=100,
            height=100,
            rating=0.0,
            user_id=admin.user_id,
            status=1,
        )
        db_session.add(image)
        await db_session.commit()
        await db_session.refresh(image)

        # Link image to BOTH tags (simulating pre-existing canonical link)
        link_canonical = TagLinks(
            tag_id=canonical_tag.tag_id, image_id=image.image_id, user_id=admin.user_id
        )
        link_alias = TagLinks(
            tag_id=alias_tag.tag_id, image_id=image.image_id, user_id=admin.user_id
        )
        db_session.add_all([link_canonical, link_alias])
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminaliasdup", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Set alias_of on the alias tag
        response = await client.put(
            f"/api/v1/tags/{alias_tag.tag_id}",
            json={"title": "Alias Dup", "alias_of": canonical_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Verify canonical tag has exactly 1 link (no duplicate)
        result = await db_session.execute(
            select(TagLinks).where(TagLinks.tag_id == canonical_tag.tag_id)
        )
        canonical_links = result.all()
        assert len(canonical_links) == 1

        # Verify alias tag has no links
        result = await db_session.execute(
            select(TagLinks).where(TagLinks.tag_id == alias_tag.tag_id)
        )
        alias_links = result.all()
        assert len(alias_links) == 0

    async def test_setting_alias_migrates_character_source_links_for_source(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that character-source links are migrated when a source tag is aliased."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincslink",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincslink@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create source tags (canonical and alias) and a character tag
        canonical_source = Tags(title="Touhou Project", desc="canonical", type=TagType.SOURCE)
        alias_source = Tags(title="Touhou", desc="alias", type=TagType.SOURCE)
        character = Tags(title="Hakurei Reimu", desc="character", type=TagType.CHARACTER)
        db_session.add_all([canonical_source, alias_source, character])
        await db_session.commit()
        await db_session.refresh(canonical_source)
        await db_session.refresh(alias_source)
        await db_session.refresh(character)

        # Link character to the alias source
        link = CharacterSourceLinks(
            character_tag_id=character.tag_id,
            source_tag_id=alias_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        db_session.add(link)
        await db_session.commit()

        # Login and set alias
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincslink", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_source.tag_id}",
            json={"title": "Touhou", "alias_of": canonical_source.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Verify character-source link was migrated to canonical source
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.source_tag_id == canonical_source.tag_id
            )
        )
        canonical_links = result.scalars().all()
        assert len(canonical_links) == 1
        assert canonical_links[0].character_tag_id == character.tag_id

        # Verify no links remain on alias source
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.source_tag_id == alias_source.tag_id
            )
        )
        alias_links = result.scalars().all()
        assert len(alias_links) == 0

    async def test_setting_alias_migrates_character_source_links_for_character(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that character-source links are migrated when a character tag is aliased."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincschar",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincschar@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create character tags (canonical and alias) and a source tag
        canonical_char = Tags(title="Sakura Miko Canon", desc="canonical", type=TagType.CHARACTER)
        alias_char = Tags(title="Miko Sakura Alt", desc="alias", type=TagType.CHARACTER)
        source = Tags(title="Hololive", desc="source", type=TagType.SOURCE)
        db_session.add_all([canonical_char, alias_char, source])
        await db_session.commit()
        await db_session.refresh(canonical_char)
        await db_session.refresh(alias_char)
        await db_session.refresh(source)

        # Link alias character to source
        link = CharacterSourceLinks(
            character_tag_id=alias_char.tag_id,
            source_tag_id=source.tag_id,
            created_by_user_id=admin.user_id,
        )
        db_session.add(link)
        await db_session.commit()

        # Login and set alias
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincschar", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_char.tag_id}",
            json={"title": "Miko Sakura Alt", "alias_of": canonical_char.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Verify character-source link was migrated to canonical character
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.character_tag_id == canonical_char.tag_id
            )
        )
        canonical_links = result.scalars().all()
        assert len(canonical_links) == 1
        assert canonical_links[0].source_tag_id == source.tag_id

        # Verify no links remain on alias character
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.character_tag_id == alias_char.tag_id
            )
        )
        alias_links = result.scalars().all()
        assert len(alias_links) == 0

    async def test_setting_alias_migrates_character_source_links_with_conflicts(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that duplicate character-source links are handled during alias migration."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincsconf",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincsconf@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create tags
        canonical_source = Tags(title="Fate Series", desc="canonical", type=TagType.SOURCE)
        alias_source = Tags(title="Fate", desc="alias", type=TagType.SOURCE)
        char_shared = Tags(title="Saber", desc="shared char", type=TagType.CHARACTER)
        char_unique = Tags(title="Archer", desc="unique char", type=TagType.CHARACTER)
        db_session.add_all([canonical_source, alias_source, char_shared, char_unique])
        await db_session.commit()
        for tag in [canonical_source, alias_source, char_shared, char_unique]:
            await db_session.refresh(tag)

        # Same character linked to both canonical and alias source (conflict)
        link_canonical = CharacterSourceLinks(
            character_tag_id=char_shared.tag_id,
            source_tag_id=canonical_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        link_alias_dup = CharacterSourceLinks(
            character_tag_id=char_shared.tag_id,
            source_tag_id=alias_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        # Unique character only on alias
        link_alias_unique = CharacterSourceLinks(
            character_tag_id=char_unique.tag_id,
            source_tag_id=alias_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        db_session.add_all([link_canonical, link_alias_dup, link_alias_unique])
        await db_session.commit()

        # Login and set alias
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincsconf", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_source.tag_id}",
            json={"title": "Fate", "alias_of": canonical_source.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Canonical source should have both characters (Saber + Archer), no duplicates
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.source_tag_id == canonical_source.tag_id
            )
        )
        canonical_links = result.scalars().all()
        canonical_char_ids = {link.character_tag_id for link in canonical_links}
        assert canonical_char_ids == {char_shared.tag_id, char_unique.tag_id}

        # No links remain on alias source
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.source_tag_id == alias_source.tag_id
            )
        )
        alias_links = result.scalars().all()
        assert len(alias_links) == 0

    async def test_setting_alias_migrates_character_source_links_character_with_conflicts(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that duplicate character-source links are handled when a character tag is aliased."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincscharconf",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincscharconf@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create tags
        canonical_char = Tags(title="Artoria Pendragon", desc="canonical", type=TagType.CHARACTER)
        alias_char = Tags(title="Saber Artoria", desc="alias", type=TagType.CHARACTER)
        source_shared = Tags(title="Fate/Stay Night", desc="shared source", type=TagType.SOURCE)
        source_unique = Tags(title="Fate/Zero", desc="unique source", type=TagType.SOURCE)
        db_session.add_all([canonical_char, alias_char, source_shared, source_unique])
        await db_session.commit()
        for tag in [canonical_char, alias_char, source_shared, source_unique]:
            await db_session.refresh(tag)

        # Same source linked to both canonical and alias character (conflict)
        link_canonical = CharacterSourceLinks(
            character_tag_id=canonical_char.tag_id,
            source_tag_id=source_shared.tag_id,
            created_by_user_id=admin.user_id,
        )
        link_alias_dup = CharacterSourceLinks(
            character_tag_id=alias_char.tag_id,
            source_tag_id=source_shared.tag_id,
            created_by_user_id=admin.user_id,
        )
        # Unique source only on alias
        link_alias_unique = CharacterSourceLinks(
            character_tag_id=alias_char.tag_id,
            source_tag_id=source_unique.tag_id,
            created_by_user_id=admin.user_id,
        )
        db_session.add_all([link_canonical, link_alias_dup, link_alias_unique])
        await db_session.commit()

        # Login and set alias
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincscharconf", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_char.tag_id}",
            json={"title": "Saber Artoria", "alias_of": canonical_char.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Canonical character should have both sources, no duplicates
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.character_tag_id == canonical_char.tag_id
            )
        )
        canonical_links = result.scalars().all()
        canonical_source_ids = {link.source_tag_id for link in canonical_links}
        assert canonical_source_ids == {source_shared.tag_id, source_unique.tag_id}

        # No links remain on alias character
        result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.character_tag_id == alias_char.tag_id
            )
        )
        alias_links = result.scalars().all()
        assert len(alias_links) == 0

    async def test_setting_alias_migrates_favorite_tags(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Profile favorites of the alias tag move to the canonical, keeping position."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminfavtags",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminfavtags@example.com",
            active=1,
            admin=1,
        )
        fan_a = Users(
            username="favtagsfana",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="favtagsfana@example.com",
            active=1,
        )
        fan_b = Users(
            username="favtagsfanb",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="favtagsfanb@example.com",
            active=1,
        )
        db_session.add_all([admin, fan_a, fan_b])
        await db_session.commit()
        for user in [admin, fan_a, fan_b]:
            await db_session.refresh(user)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        canonical_source = Tags(title="Favtags Canonical", desc="canonical", type=TagType.SOURCE)
        alias_source = Tags(title="Favtags Alias", desc="alias", type=TagType.SOURCE)
        db_session.add_all([canonical_source, alias_source])
        await db_session.commit()
        for tag in [canonical_source, alias_source]:
            await db_session.refresh(tag)

        # A favorites only the alias; B favorites both (canonical row must win)
        db_session.add_all(
            [
                UserFavoriteTags(user_id=fan_a.user_id, tag_id=alias_source.tag_id, position=2),
                UserFavoriteTags(user_id=fan_b.user_id, tag_id=canonical_source.tag_id, position=0),
                UserFavoriteTags(user_id=fan_b.user_id, tag_id=alias_source.tag_id, position=1),
            ]
        )
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminfavtags", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_source.tag_id}",
            json={"title": "Favtags Alias", "alias_of": canonical_source.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        result = await db_session.execute(
            select(
                UserFavoriteTags.user_id, UserFavoriteTags.tag_id, UserFavoriteTags.position
            ).where(
                UserFavoriteTags.user_id.in_([fan_a.user_id, fan_b.user_id])  # type: ignore[attr-defined]
            )
        )
        rows = {(row.user_id, row.tag_id): row.position for row in result}
        assert rows == {
            (fan_a.user_id, canonical_source.tag_id): 2,
            (fan_b.user_id, canonical_source.tag_id): 0,
        }

    async def test_setting_alias_keeps_character_favorites_on_colliding_links_for_source(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Aliasing a source must not cascade-delete favorites of its colliding character links."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminfavlinksrc",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminfavlinksrc@example.com",
            active=1,
            admin=1,
        )
        fan_a = Users(
            username="favlinksrcfana",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="favlinksrcfana@example.com",
            active=1,
        )
        fan_b = Users(
            username="favlinksrcfanb",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="favlinksrcfanb@example.com",
            active=1,
        )
        db_session.add_all([admin, fan_a, fan_b])
        await db_session.commit()
        for user in [admin, fan_a, fan_b]:
            await db_session.refresh(user)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        canonical_source = Tags(title="Favlinksrc Canonical", desc="canonical", type=TagType.SOURCE)
        alias_source = Tags(title="Favlinksrc Alias", desc="alias", type=TagType.SOURCE)
        char_shared = Tags(title="Favlinksrc Shared", desc="shared char", type=TagType.CHARACTER)
        char_unique = Tags(title="Favlinksrc Unique", desc="unique char", type=TagType.CHARACTER)
        db_session.add_all([canonical_source, alias_source, char_shared, char_unique])
        await db_session.commit()
        for tag in [canonical_source, alias_source, char_shared, char_unique]:
            await db_session.refresh(tag)

        link_canonical = CharacterSourceLinks(
            character_tag_id=char_shared.tag_id,
            source_tag_id=canonical_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        link_alias_dup = CharacterSourceLinks(
            character_tag_id=char_shared.tag_id,
            source_tag_id=alias_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        link_alias_unique = CharacterSourceLinks(
            character_tag_id=char_unique.tag_id,
            source_tag_id=alias_source.tag_id,
            created_by_user_id=admin.user_id,
        )
        db_session.add_all([link_canonical, link_alias_dup, link_alias_unique])
        await db_session.commit()
        for link in [link_canonical, link_alias_dup, link_alias_unique]:
            await db_session.refresh(link)

        db_session.add_all(
            [
                UserFavoriteLinks(user_id=fan_a.user_id, link_id=link_alias_dup.id, position=3),
                UserFavoriteLinks(user_id=fan_a.user_id, link_id=link_alias_unique.id, position=4),
                UserFavoriteLinks(user_id=fan_b.user_id, link_id=link_canonical.id, position=0),
                UserFavoriteLinks(user_id=fan_b.user_id, link_id=link_alias_dup.id, position=1),
            ]
        )
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminfavlinksrc", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_source.tag_id}",
            json={"title": "Favlinksrc Alias", "alias_of": canonical_source.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        result = await db_session.execute(
            select(
                UserFavoriteLinks.user_id, UserFavoriteLinks.link_id, UserFavoriteLinks.position
            ).where(
                UserFavoriteLinks.user_id.in_([fan_a.user_id, fan_b.user_id])  # type: ignore[attr-defined]
            )
        )
        rows = {(row.user_id, row.link_id): row.position for row in result}
        assert rows == {
            (fan_a.user_id, link_canonical.id): 3,
            (fan_a.user_id, link_alias_unique.id): 4,
            (fan_b.user_id, link_canonical.id): 0,
        }

        # The unique link kept its id and now sits on the canonical source
        unique_source_id = await db_session.scalar(
            select(CharacterSourceLinks.source_tag_id).where(
                CharacterSourceLinks.id == link_alias_unique.id
            )
        )
        assert unique_source_id == canonical_source.tag_id

    async def test_setting_alias_keeps_character_favorites_on_colliding_links_for_character(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Aliasing a character must not cascade-delete favorites of its colliding links."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminfavlinkchar",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminfavlinkchar@example.com",
            active=1,
            admin=1,
        )
        fan = Users(
            username="favlinkcharfan",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="favlinkcharfan@example.com",
            active=1,
        )
        db_session.add_all([admin, fan])
        await db_session.commit()
        for user in [admin, fan]:
            await db_session.refresh(user)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        canonical_char = Tags(
            title="Favlinkchar Canonical", desc="canonical", type=TagType.CHARACTER
        )
        alias_char = Tags(title="Favlinkchar Alias", desc="alias", type=TagType.CHARACTER)
        source_shared = Tags(title="Favlinkchar Source", desc="shared source", type=TagType.SOURCE)
        db_session.add_all([canonical_char, alias_char, source_shared])
        await db_session.commit()
        for tag in [canonical_char, alias_char, source_shared]:
            await db_session.refresh(tag)

        link_canonical = CharacterSourceLinks(
            character_tag_id=canonical_char.tag_id,
            source_tag_id=source_shared.tag_id,
            created_by_user_id=admin.user_id,
        )
        link_alias_dup = CharacterSourceLinks(
            character_tag_id=alias_char.tag_id,
            source_tag_id=source_shared.tag_id,
            created_by_user_id=admin.user_id,
        )
        db_session.add_all([link_canonical, link_alias_dup])
        await db_session.commit()
        for link in [link_canonical, link_alias_dup]:
            await db_session.refresh(link)

        db_session.add(
            UserFavoriteLinks(user_id=fan.user_id, link_id=link_alias_dup.id, position=5)
        )
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminfavlinkchar", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.put(
            f"/api/v1/tags/{alias_char.tag_id}",
            json={"title": "Favlinkchar Alias", "alias_of": canonical_char.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        result = await db_session.execute(
            select(UserFavoriteLinks.link_id, UserFavoriteLinks.position).where(
                UserFavoriteLinks.user_id == fan.user_id
            )
        )
        assert {(row.link_id, row.position) for row in result} == {(link_canonical.id, 5)}

    async def test_setting_alias_rejects_alias_chain(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that aliasing to a tag that is itself an alias is rejected."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminchain",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminchain@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        canonical = Tags(title="Chain Canonical", desc="canonical", type=TagType.CHARACTER)
        middle_alias = Tags(title="Chain Middle", desc="alias", type=TagType.CHARACTER)
        new_tag = Tags(title="Chain New", desc="new", type=TagType.CHARACTER)
        db_session.add_all([canonical, middle_alias, new_tag])
        await db_session.commit()
        await db_session.refresh(canonical)
        await db_session.refresh(middle_alias)
        await db_session.refresh(new_tag)

        # Make middle_alias point to canonical
        middle_alias.alias_of = canonical.tag_id
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminchain", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to alias new_tag to middle_alias (creating a chain)
        response = await client.put(
            f"/api/v1/tags/{new_tag.tag_id}",
            json={"title": "Chain New", "alias_of": middle_alias.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "itself an alias" in response.json()["detail"]
        assert str(canonical.tag_id) in response.json()["detail"]

    async def test_setting_alias_rejects_cross_type(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that aliasing a tag to a different type is rejected."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincrosstype",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincrosstype@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        source_tag = Tags(title="Some Source", desc="source", type=TagType.SOURCE)
        char_tag = Tags(title="Some Character", desc="character", type=TagType.CHARACTER)
        db_session.add_all([source_tag, char_tag])
        await db_session.commit()
        await db_session.refresh(source_tag)
        await db_session.refresh(char_tag)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincrosstype", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to alias source to character — should fail
        response = await client.put(
            f"/api/v1/tags/{source_tag.tag_id}",
            json={"title": "Some Source", "alias_of": char_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "different type" in response.json()["detail"]

    async def test_type_change_recomputes_tag_type_flags(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """Changing a tag's type via PUT must recompute has_* flags for all linked images."""
        from app.services.tag_type_flags import refresh_image_tag_type_flags

        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user with TAG_UPDATE permission
        admin = Users(
            username="admintypeflags",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admintypeflags@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.flush()

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create an ARTIST-type tag
        artist_tag = Tags(title="artist for type-change flag test", desc="", type=TagType.ARTIST)
        db_session.add(artist_tag)
        await db_session.flush()

        # Create an image and link the artist tag to it
        img_data = sample_image_data.copy()
        img_data.update({"filename": "type-change-flag-img", "md5_hash": "typechangeflg0000000"})
        img = Images(**img_data)
        db_session.add(img)
        await db_session.flush()

        db_session.add(TagLinks(tag_id=artist_tag.tag_id, image_id=img.image_id))
        await db_session.flush()

        # Establish has_artist=True via the flag service, then commit
        await refresh_image_tag_type_flags(db_session, img.image_id)
        await db_session.commit()

        # Precondition: fresh-read confirms has_artist=True, has_source=False
        pre_result = await db_session.execute(
            select(Images)
            .where(Images.image_id == img.image_id)
            .execution_options(populate_existing=True)
        )
        pre_img = pre_result.scalar_one()
        assert pre_img.has_artist is True, (
            "Precondition failed: has_artist should be True before type change"
        )
        assert pre_img.has_source is False, (
            "Precondition failed: has_source should be False before type change"
        )

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admintypeflags", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Change the tag's type from ARTIST to SOURCE via the real endpoint
        response = await client.put(
            f"/api/v1/tags/{artist_tag.tag_id}",
            json={"title": "artist for type-change flag test", "type": TagType.SOURCE},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Fresh-read the image; has_artist must now be False, has_source must be True
        post_result = await db_session.execute(
            select(Images)
            .where(Images.image_id == img.image_id)
            .execution_options(populate_existing=True)
        )
        post_img = post_result.scalar_one()
        assert post_img.has_artist is False, (
            "has_artist should be False after tag type changed from ARTIST to SOURCE"
        )
        assert post_img.has_source is True, (
            "has_source should be True after tag type changed from ARTIST to SOURCE"
        )

    async def test_alias_reassignment_preserves_tag_type_flags(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """Setting alias_of must not corrupt tag-type flags on linked images.

        The canonical and alias share the same type (API-enforced), so moving
        tag_links from alias->canonical is a no-op for flag values.  This test
        acts as a regression guard against any drift that could zero out the flag.
        """
        from app.services.tag_type_flags import refresh_image_tag_type_flags

        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user with TAG_UPDATE permission
        admin = Users(
            username="adminaliasflags",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminaliasflags@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.flush()

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)

        # Create canonical ARTIST tag and a soon-to-be-alias ARTIST tag
        canonical_tag = Tags(title="canonical artist flag test", desc="", type=TagType.ARTIST)
        alias_tag = Tags(title="alias artist flag test", desc="", type=TagType.ARTIST)
        db_session.add_all([canonical_tag, alias_tag])
        await db_session.flush()

        # Create an image and link the soon-to-be-alias tag to it
        img_data = sample_image_data.copy()
        img_data.update({"filename": "alias-flag-test-img", "md5_hash": "aliasflagtst00000000"})
        img = Images(**img_data)
        db_session.add(img)
        await db_session.flush()

        db_session.add(TagLinks(tag_id=alias_tag.tag_id, image_id=img.image_id))
        await db_session.flush()

        # Establish has_artist=True via the flag service, then commit
        await refresh_image_tag_type_flags(db_session, img.image_id)
        await db_session.commit()

        # Precondition: fresh-read confirms has_artist=True
        pre_result = await db_session.execute(
            select(Images)
            .where(Images.image_id == img.image_id)
            .execution_options(populate_existing=True)
        )
        pre_img = pre_result.scalar_one()
        assert pre_img.has_artist is True, (
            "Precondition failed: has_artist should be True before alias reassignment"
        )

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminaliasflags", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Set alias_of on the alias tag (triggers link migration alias->canonical)
        response = await client.put(
            f"/api/v1/tags/{alias_tag.tag_id}",
            json={"title": "alias artist flag test", "alias_of": canonical_tag.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Fresh-read the image; has_artist must still be True (now via canonical tag)
        post_result = await db_session.execute(
            select(Images)
            .where(Images.image_id == img.image_id)
            .execution_options(populate_existing=True)
        )
        post_img = post_result.scalar_one()
        assert post_img.has_artist is True, (
            "has_artist should still be True after alias reassignment"
        )

    async def test_setting_alias_reparents_incoming_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Aliasing a tag that itself has an incoming alias re-points that alias
        at the new canonical tag, instead of leaving a P -> A -> B chain."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminchainreparent",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminchainreparent@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        # A (canonical artist tag, about to become an alias of B), P (existing
        # incoming alias of A, e.g. a pixiv-name alias), B (new canonical target)
        tag_a = Tags(title="Tag A", desc="", type=TagType.ARTIST)
        tag_b = Tags(title="Tag B", desc="", type=TagType.ARTIST)
        db_session.add_all([tag_a, tag_b])
        await db_session.commit()
        await db_session.refresh(tag_a)
        await db_session.refresh(tag_b)

        tag_p = Tags(title="Tag P", desc="", type=TagType.ARTIST, alias_of=tag_a.tag_id)
        db_session.add(tag_p)
        await db_session.commit()
        await db_session.refresh(tag_p)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminchainreparent", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Alias A -> B
        response = await client.put(
            f"/api/v1/tags/{tag_a.tag_id}",
            json={"title": "Tag A", "alias_of": tag_b.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # P must now point directly at B, not at A (no P -> A -> B chain)
        await db_session.refresh(tag_p)
        assert tag_p.alias_of == tag_b.tag_id

    async def test_setting_alias_reparents_all_incoming_aliases(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Generalization of the single-incoming-alias case: every alias
        pointed at A gets re-pointed at B, not just the first one found."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminchainreparentmulti",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminchainreparentmulti@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        # A (about to be aliased to B), P1 and P2 (both existing incoming
        # aliases of A), B (new canonical target)
        tag_a = Tags(title="Tag A multi", desc="", type=TagType.ARTIST)
        tag_b = Tags(title="Tag B multi", desc="", type=TagType.ARTIST)
        db_session.add_all([tag_a, tag_b])
        await db_session.commit()
        await db_session.refresh(tag_a)
        await db_session.refresh(tag_b)

        tag_p1 = Tags(title="Tag P1 multi", desc="", type=TagType.ARTIST, alias_of=tag_a.tag_id)
        tag_p2 = Tags(title="Tag P2 multi", desc="", type=TagType.ARTIST, alias_of=tag_a.tag_id)
        db_session.add_all([tag_p1, tag_p2])
        await db_session.commit()
        await db_session.refresh(tag_p1)
        await db_session.refresh(tag_p2)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminchainreparentmulti", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Alias A -> B
        response = await client.put(
            f"/api/v1/tags/{tag_a.tag_id}",
            json={"title": "Tag A multi", "alias_of": tag_b.tag_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # Both P1 and P2 must now point directly at B
        await db_session.refresh(tag_p1)
        await db_session.refresh(tag_p2)
        assert tag_p1.alias_of == tag_b.tag_id
        assert tag_p2.alias_of == tag_b.tag_id

    async def test_changing_type_cascades_to_incoming_alias(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A tag's type change cascades to its incoming aliases: aliases are
        synonyms of the canonical tag, so they're the same concept and must
        share its type."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admintypecascade",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admintypecascade@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        # A (about to change type), P (existing incoming alias of A, same type as A)
        tag_a = Tags(title="Tag A type cascade", desc="", type=TagType.THEME)
        db_session.add(tag_a)
        await db_session.commit()
        await db_session.refresh(tag_a)

        tag_p = Tags(title="Tag P type cascade", desc="", type=TagType.THEME, alias_of=tag_a.tag_id)
        db_session.add(tag_p)
        await db_session.commit()
        await db_session.refresh(tag_p)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admintypecascade", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Change A's type only (no alias_of change)
        response = await client.put(
            f"/api/v1/tags/{tag_a.tag_id}",
            json={"title": "Tag A type cascade", "type": TagType.ARTIST},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # P's type must follow A's new type
        await db_session.refresh(tag_p)
        assert tag_p.type == TagType.ARTIST

    async def test_type_cascade_blocked_while_alias_linked_as_character(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Issue #348: A's type change cascades to incoming alias P, but if P
        (not A) holds a character-source link as the character side, the
        cascade must not silently orphan it. The API refuses to create a link
        on an alias, so the row is inserted directly, mirroring the legacy
        data the issue describes."""
        access_token = await self._admin_token(client, db_session, "admincascadeguardchar")

        tag_a = Tags(title="Cascade Guard Char A", desc="", type=TagType.CHARACTER)
        source_tag = Tags(title="Cascade Guard Char Source", desc="", type=TagType.SOURCE)
        db_session.add_all([tag_a, source_tag])
        await db_session.commit()
        await db_session.refresh(tag_a)
        await db_session.refresh(source_tag)

        tag_p = Tags(
            title="Cascade Guard Char P",
            desc="",
            type=TagType.CHARACTER,
            alias_of=tag_a.tag_id,
        )
        db_session.add(tag_p)
        await db_session.commit()
        await db_session.refresh(tag_p)

        db_session.add(
            CharacterSourceLinks(character_tag_id=tag_p.tag_id, source_tag_id=source_tag.tag_id)
        )
        await db_session.commit()

        response = await client.put(
            f"/api/v1/tags/{tag_a.tag_id}",
            json={"title": "Cascade Guard Char A", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "character-source link" in detail
        assert "Cascade Guard Char P" in detail
        assert "Cascade Guard Char Source" in detail

        # Neither tag's type moved, and the link survives untouched
        await db_session.refresh(tag_a)
        await db_session.refresh(tag_p)
        assert tag_a.type == TagType.CHARACTER
        assert tag_p.type == TagType.CHARACTER
        links_result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.character_tag_id == tag_p.tag_id
            )
        )
        assert len(links_result.scalars().all()) == 1

    async def test_type_cascade_blocked_while_alias_linked_as_source(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Mirror case: alias P holds the link on the source side."""
        access_token = await self._admin_token(client, db_session, "admincascadeguardsource")

        tag_a = Tags(title="Cascade Guard Source A", desc="", type=TagType.SOURCE)
        char_tag = Tags(title="Cascade Guard Source Char", desc="", type=TagType.CHARACTER)
        db_session.add_all([tag_a, char_tag])
        await db_session.commit()
        await db_session.refresh(tag_a)
        await db_session.refresh(char_tag)

        tag_p = Tags(
            title="Cascade Guard Source P",
            desc="",
            type=TagType.SOURCE,
            alias_of=tag_a.tag_id,
        )
        db_session.add(tag_p)
        await db_session.commit()
        await db_session.refresh(tag_p)

        db_session.add(
            CharacterSourceLinks(character_tag_id=char_tag.tag_id, source_tag_id=tag_p.tag_id)
        )
        await db_session.commit()

        response = await client.put(
            f"/api/v1/tags/{tag_a.tag_id}",
            json={"title": "Cascade Guard Source A", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "character-source link" in detail
        assert "Cascade Guard Source P" in detail
        assert "Cascade Guard Source Char" in detail

        await db_session.refresh(tag_a)
        await db_session.refresh(tag_p)
        assert tag_a.type == TagType.SOURCE
        assert tag_p.type == TagType.SOURCE
        links_result = await db_session.execute(
            select(CharacterSourceLinks).where(CharacterSourceLinks.source_tag_id == tag_p.tag_id)
        )
        assert len(links_result.scalars().all()) == 1

    async def test_changing_type_and_alias_together_cascades_both(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Regression for the combined-request edge: a single PUT that changes
        A's type AND aliases A to B (B already of the new type) must leave the
        incoming alias P with the new type AND pointed straight at B."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admincombinedcascade",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincombinedcascade@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        # A (about to change type AND become an alias of B), P (existing
        # incoming alias of A, A's old type), B (new canonical, already of
        # A's new type -- required for the combined PUT to validate)
        tag_a = Tags(title="Tag A combined cascade", desc="", type=TagType.THEME)
        tag_b = Tags(title="Tag B combined cascade", desc="", type=TagType.ARTIST)
        db_session.add_all([tag_a, tag_b])
        await db_session.commit()
        await db_session.refresh(tag_a)
        await db_session.refresh(tag_b)

        tag_p = Tags(
            title="Tag P combined cascade", desc="", type=TagType.THEME, alias_of=tag_a.tag_id
        )
        db_session.add(tag_p)
        await db_session.commit()
        await db_session.refresh(tag_p)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincombinedcascade", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Change A's type AND alias A -> B in one request
        response = await client.put(
            f"/api/v1/tags/{tag_a.tag_id}",
            json={
                "title": "Tag A combined cascade",
                "type": TagType.ARTIST,
                "alias_of": tag_b.tag_id,
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        # P must have the new type AND point straight at B (no type-mismatched
        # chain, no stale type)
        await db_session.refresh(tag_p)
        assert tag_p.type == TagType.ARTIST
        assert tag_p.alias_of == tag_b.tag_id

    async def _admin_token(
        self, client: AsyncClient, db_session: AsyncSession, username: str
    ) -> str:
        """Create an admin with TAG_UPDATE and return their access token."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username=username,
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email=f"{username}@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        db_session.add(UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1))
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": "AdminPassword123!"},
        )
        return str(login_response.json()["access_token"])

    async def test_type_change_blocked_while_linked_as_character(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A character tag that holds character-source links can't be retyped:
        the link rows would survive as orphans, invisible on the retyped tag's
        own page but still listed on the source it points at."""
        access_token = await self._admin_token(client, db_session, "adminretypechar")

        char_tag = Tags(title="Retype Char", desc="", type=TagType.CHARACTER)
        source_tag = Tags(title="Retype Char Source", desc="", type=TagType.SOURCE)
        db_session.add_all([char_tag, source_tag])
        await db_session.commit()
        await db_session.refresh(char_tag)
        await db_session.refresh(source_tag)

        db_session.add(
            CharacterSourceLinks(character_tag_id=char_tag.tag_id, source_tag_id=source_tag.tag_id)
        )
        await db_session.commit()

        response = await client.put(
            f"/api/v1/tags/{char_tag.tag_id}",
            json={"title": "Retype Char", "type": TagType.SOURCE},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "character-source link" in response.json()["detail"]

        # The tag keeps its type and the link survives untouched
        await db_session.refresh(char_tag)
        assert char_tag.type == TagType.CHARACTER
        links_result = await db_session.execute(
            select(CharacterSourceLinks).where(
                CharacterSourceLinks.character_tag_id == char_tag.tag_id
            )
        )
        assert len(links_result.scalars().all()) == 1

    async def test_type_change_blocked_while_linked_as_source(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Mirror case: a source tag with characters linked to it can't be
        retyped out of SOURCE."""
        access_token = await self._admin_token(client, db_session, "adminretypesource")

        char_tag = Tags(title="Retype Source Char", desc="", type=TagType.CHARACTER)
        source_tag = Tags(title="Retype Source", desc="", type=TagType.SOURCE)
        db_session.add_all([char_tag, source_tag])
        await db_session.commit()
        await db_session.refresh(char_tag)
        await db_session.refresh(source_tag)

        db_session.add(
            CharacterSourceLinks(character_tag_id=char_tag.tag_id, source_tag_id=source_tag.tag_id)
        )
        await db_session.commit()

        response = await client.put(
            f"/api/v1/tags/{source_tag.tag_id}",
            json={"title": "Retype Source", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        assert "character-source link" in response.json()["detail"]

        await db_session.refresh(source_tag)
        assert source_tag.type == TagType.SOURCE

    async def test_unrelated_edit_allowed_while_linked_as_character(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The link guard is scoped to type changes: a description edit on a
        linked character tag must still go through."""
        access_token = await self._admin_token(client, db_session, "admindesclinked")

        char_tag = Tags(title="Linked Char Desc", desc="old", type=TagType.CHARACTER)
        source_tag = Tags(title="Linked Char Desc Source", desc="", type=TagType.SOURCE)
        db_session.add_all([char_tag, source_tag])
        await db_session.commit()
        await db_session.refresh(char_tag)
        await db_session.refresh(source_tag)

        db_session.add(
            CharacterSourceLinks(character_tag_id=char_tag.tag_id, source_tag_id=source_tag.tag_id)
        )
        await db_session.commit()

        response = await client.put(
            f"/api/v1/tags/{char_tag.tag_id}",
            json={"title": "Linked Char Desc", "desc": "new"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        await db_session.refresh(char_tag)
        assert char_tag.desc == "new"

    async def test_retyping_alias_rejects_mismatch_with_canonical(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Issue #307: editing an alias's own type -- without touching
        alias_of -- must still be validated against its existing canonical."""
        access_token = await self._admin_token(client, db_session, "adminaliasretype")

        canonical = Tags(title="Alias Retype Canonical", desc="", type=TagType.THEME)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        alias = Tags(
            title="Alias Retype Alias", desc="", type=TagType.THEME, alias_of=canonical.tag_id
        )
        db_session.add(alias)
        await db_session.commit()
        await db_session.refresh(alias)

        response = await client.put(
            f"/api/v1/tags/{alias.tag_id}",
            json={"title": "Alias Retype Alias", "type": TagType.ARTIST},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "different type than its canonical" in detail
        assert "Alias Retype Canonical" in detail

        await db_session.refresh(alias)
        assert alias.type == TagType.THEME

    async def test_retyping_alias_to_match_canonical_repairs_row(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The type-match check still allows repairing an already-mismatched
        alias by setting it to its canonical's type."""
        access_token = await self._admin_token(client, db_session, "adminaliasrepair")

        canonical = Tags(title="Alias Repair Canonical", desc="", type=TagType.ARTIST)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        # Legacy mismatched row, written directly to bypass API validation
        alias = Tags(
            title="Alias Repair Alias", desc="", type=TagType.THEME, alias_of=canonical.tag_id
        )
        db_session.add(alias)
        await db_session.commit()
        await db_session.refresh(alias)

        response = await client.put(
            f"/api/v1/tags/{alias.tag_id}",
            json={"title": "Alias Repair Alias", "type": TagType.ARTIST},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        await db_session.refresh(alias)
        assert alias.type == TagType.ARTIST

    async def test_editing_mismatched_alias_description_still_allowed(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The #307 check is scoped to type edits: an unrelated description
        edit on an already-mismatched alias must not 400."""
        access_token = await self._admin_token(client, db_session, "adminaliasdesc")

        canonical = Tags(title="Alias Desc Canonical", desc="", type=TagType.ARTIST)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        alias = Tags(
            title="Alias Desc Alias", desc="old", type=TagType.THEME, alias_of=canonical.tag_id
        )
        db_session.add(alias)
        await db_session.commit()
        await db_session.refresh(alias)

        response = await client.put(
            f"/api/v1/tags/{alias.tag_id}",
            json={"title": "Alias Desc Alias", "desc": "new"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        await db_session.refresh(alias)
        assert alias.desc == "new"


@pytest.mark.api
class TestDeleteTag:
    """Tests for DELETE /api/v1/tags/{tag_id} endpoint (admin only)."""

    async def test_delete_tag_as_admin(self, client: AsyncClient, db_session: AsyncSession):
        """Test admin deleting a tag."""
        # Create TAG_DELETE permission
        perm = Perms(title="tag_delete", desc="Delete tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindelete",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindelete@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_DELETE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create tag to delete
        tag = Tags(title="tag to delete", desc="will be deleted", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindelete", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Delete tag
        response = await client.delete(
            f"/api/v1/tags/{tag.tag_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 204

        # Verify tag is deleted
        get_response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert get_response.status_code == 404

    async def test_delete_tag_as_non_admin(self, client: AsyncClient, db_session: AsyncSession):
        """Test non-admin cannot delete tags."""
        # Create regular user
        user = Users(
            username="regulardelete",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="regulardelete@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)

        # Create tag
        tag = Tags(title="protected tag", desc="should not be deleted", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "regulardelete", "password": "Password123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to delete tag
        response = await client.delete(
            f"/api/v1/tags/{tag.tag_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 403

    async def test_delete_tag_clears_has_artist_flag(
        self, client: AsyncClient, db_session: AsyncSession, sample_image_data: dict
    ):
        """Deleting the only artist tag linked to an image must reset has_artist to False."""
        from app.services.tag_type_flags import refresh_image_tag_type_flags

        # Fetch the pre-seeded tag_delete permission (seeded by sync_permissions at startup)
        perm_result = await db_session.execute(
            select(Perms).where(Perms.title == "tag_delete")  # type: ignore[call-overload]
        )
        perm = perm_result.scalar_one()

        # Create admin user with TAG_DELETE permission
        admin = Users(
            username="admindeleteflags",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindeleteflags@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.flush()

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)

        # Create an ARTIST-type tag
        artist_tag = Tags(title="artist for flag test", desc="", type=TagType.ARTIST)
        db_session.add(artist_tag)
        await db_session.flush()

        # Create an image and link the artist tag to it
        img_data = sample_image_data.copy()
        img_data.update({"filename": "flag-test-img", "md5_hash": "flagtest0000000000000"})
        img = Images(**img_data)
        db_session.add(img)
        await db_session.flush()

        db_session.add(TagLinks(tag_id=artist_tag.tag_id, image_id=img.image_id))
        await db_session.flush()

        # Establish has_artist=True via the flag service, then commit
        await refresh_image_tag_type_flags(db_session, img.image_id)
        await db_session.commit()

        # Precondition: confirm has_artist is True (fresh read to bypass identity map)
        fresh_result = await db_session.execute(
            select(Images)
            .where(Images.image_id == img.image_id)
            .execution_options(populate_existing=True)
        )
        pre_img = fresh_result.scalar_one()
        assert pre_img.has_artist is True, (
            "Precondition failed: has_artist should be True before delete"
        )

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindeleteflags", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # DELETE the artist tag via the real endpoint
        response = await client.delete(
            f"/api/v1/tags/{artist_tag.tag_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 204

        # Fresh-read the image; has_artist must now be False
        post_result = await db_session.execute(
            select(Images)
            .where(Images.image_id == img.image_id)
            .execution_options(populate_existing=True)
        )
        post_img = post_result.scalar_one()
        assert post_img.has_artist is False, (
            "has_artist should be False after the only artist tag is deleted"
        )


@pytest.mark.api
class TestAddTagLink:
    """Tests for POST /api/v1/tags/{tag_id}/links endpoint."""

    async def test_add_link_to_tag(self, client: AsyncClient, db_session: AsyncSession):
        """Test adding an external link to a tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminlinks",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminlinks@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag
        tag = Tags(title="artist tag", desc="Test artist", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminlinks", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Add link to tag
        link_data = {"url": "https://twitter.com/artist_name"}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 201
        data = response.json()
        assert data["url"] == "https://twitter.com/artist_name"
        assert "link_id" in data
        assert "date_added" in data

    async def test_add_link_without_protocol(self, client: AsyncClient, db_session: AsyncSession):
        """Test that URLs without http/https are rejected."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminproto",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminproto@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminproto", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to add link without protocol
        link_data = {"url": "twitter.com/artist"}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422  # Validation error

    async def test_add_empty_url(self, client: AsyncClient, db_session: AsyncSession):
        """Test that empty URLs (whitespace only) are rejected."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminempty",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminempty@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminempty", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to add empty/whitespace URL
        link_data = {"url": "   "}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422  # Validation error

    async def test_add_duplicate_link(self, client: AsyncClient, db_session: AsyncSession):
        """Test that adding duplicate URL to same tag returns 409."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindup",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindup@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag with existing link
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com")
        db_session.add(link)
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindup", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to add same URL again
        link_data = {"url": "https://example.com"}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 409

    async def test_add_link_to_nonexistent_tag(self, client: AsyncClient, db_session: AsyncSession):
        """Test adding link to non-existent tag returns 404."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admin404",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin404@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin404", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to add link to non-existent tag
        link_data = {"url": "https://example.com"}
        response = await client.post(
            "/api/v1/tags/999999/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 404

    async def test_add_link_without_permission(self, client: AsyncClient, db_session: AsyncSession):
        """Test that users without TAG_UPDATE permission cannot add links."""
        # Create regular user without permission
        user = Users(
            username="regularlinkuser",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="regularlink@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()

        # Create tag
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "regularlinkuser", "password": "Password123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to add link
        link_data = {"url": "https://example.com"}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 403

    async def test_pixiv_link_populates_identity(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Adding a pixiv profile URL parses site/external_id onto the link."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminidentity",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminidentity@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag
        tag = Tags(title="identity artist tag", desc="Test artist", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminidentity", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Add a pixiv profile link
        link_data = {"url": "https://www.pixiv.net/users/21412050"}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["site"] == "pixiv"
        assert body["external_id"] == "21412050"

    async def test_non_identity_link_leaves_identity_null(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A URL no parser recognizes stores NULL site/external_id."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminnoident",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminnoident@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag
        tag = Tags(title="non identity tag", desc="Test artist", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminnoident", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Add a non-identity link
        link_data = {"url": "https://example.com/gallery"}
        response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json=link_data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["site"] is None
        assert body["external_id"] is None

    async def test_duplicate_identity_on_other_tag_is_409(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The same pixiv ID cannot be claimed by a second artist tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindupident",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindupident@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create two tags
        tag = Tags(title="first artist tag", desc="Test artist", type=TagType.ARTIST)
        other_tag = Tags(title="second artist tag", desc="Test artist", type=TagType.ARTIST)
        db_session.add(tag)
        db_session.add(other_tag)
        await db_session.commit()
        await db_session.refresh(tag)
        await db_session.refresh(other_tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindupident", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # First tag claims the ID
        first_response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json={"url": "https://www.pixiv.net/users/21412050"},
            headers=headers,
        )
        assert first_response.status_code == 201

        # Second tag tries the same ID via a different URL form
        response = await client.post(
            f"/api/v1/tags/{other_tag.tag_id}/links",
            json={"url": "https://www.pixiv.net/member.php?id=21412050"},
            headers=headers,
        )
        assert response.status_code == 409
        assert "21412050" in response.json()["detail"]
        assert tag.title in response.json()["detail"]
        # Pinned in the site's display case -- consistent with search's
        # matched_identity labels ("Pixiv 21412267"), not the raw lowercase
        # site column.
        assert "Pixiv ID 21412050" in response.json()["detail"]

    async def test_duplicate_identity_case_variant_on_other_tag_is_409(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The duplicate-identity guard matches case-insensitively (ADR-0008:
        `site`/`external_id` are citext). Real pixiv ids are digit-only so this can't
        happen through today's parser, but a future alphanumeric site's ids
        could collide on case, and the guard is a DB comparison -- it must
        hold regardless of what the parser produces. Only `parse_identity_url`
        is stubbed (to hand back a case-variant identity for made-up URLs);
        `resolve_identity`'s real DB query is exactly what's under test."""
        from unittest.mock import patch

        from app.services.artist_identity import ArtistIdentity

        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindupcase",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindupcase@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create two tags
        tag = Tags(title="case variant artist tag", desc="Test artist", type=TagType.ARTIST)
        other_tag = Tags(title="case variant artist tag 2", desc="Test artist", type=TagType.ARTIST)
        db_session.add(tag)
        db_session.add(other_tag)
        await db_session.commit()
        await db_session.refresh(tag)
        await db_session.refresh(other_tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindupcase", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        first_url = "https://example.com/artist/AbC123"
        second_url = "https://example.com/artist/abc123"
        identities = {
            first_url: ArtistIdentity(site="pixiv", external_id="AbC123"),
            second_url: ArtistIdentity(site="pixiv", external_id="abc123"),
        }

        with patch("app.api.v1.tags.parse_identity_url", side_effect=identities.get):
            # First tag claims the identity as originally cased.
            first_response = await client.post(
                f"/api/v1/tags/{tag.tag_id}/links",
                json={"url": first_url},
                headers=headers,
            )
            assert first_response.status_code == 201

            # Second tag tries a lowercase variant of the same external_id.
            response = await client.post(
                f"/api/v1/tags/{other_tag.tag_id}/links",
                json={"url": second_url},
                headers=headers,
            )
        assert response.status_code == 409
        assert tag.title in response.json()["detail"]

    async def test_second_url_form_for_same_tag_leaves_identity_null(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A second URL form of an identity the SAME tag already owns (e.g. the
        legacy member.php form alongside the modern /users/ form) is stored as a
        plain archival link with NULL site/external_id. Mods deliberately keep
        both forms on one tag for archive reasons, and a future UNIQUE(site,
        external_id) index requires identity to live on only one link row per
        tag. The first link's identity must be untouched."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminaltform",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminaltform@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag
        tag = Tags(title="alt form artist tag", desc="Test artist", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminaltform", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # First link claims the identity
        first_response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json={"url": "https://www.pixiv.net/users/21412050"},
            headers=headers,
        )
        assert first_response.status_code == 201
        first_body = first_response.json()
        assert first_body["site"] == "pixiv"
        assert first_body["external_id"] == "21412050"

        # Second URL form of the SAME identity, on the SAME tag
        second_response = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json={"url": "https://www.pixiv.net/member.php?id=21412050"},
            headers=headers,
        )
        assert second_response.status_code == 201
        second_body = second_response.json()
        assert second_body["site"] is None
        assert second_body["external_id"] is None

        # The first link's identity is unchanged
        first_link_result = await db_session.execute(
            select(TagExternalLinks).where(
                TagExternalLinks.link_id == first_body["link_id"]  # type: ignore[arg-type]
            )
        )
        first_link = first_link_result.scalar_one()
        assert first_link.site == "pixiv"
        assert first_link.external_id == "21412050"

    async def test_add_identity_link_to_alias_tag_is_rejected(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Identity must live on the canonical tag -- an alias tag can't claim
        a pixiv ID even though it's a normal (non-canonical) artist tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminaliasident",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminaliasident@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create canonical artist tag and an alias pointing at it
        canonical = Tags(title="canonical artist", desc="Test artist", type=TagType.ARTIST)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        alias = Tags(
            title="alias artist",
            desc="Test artist alias",
            type=TagType.ARTIST,
            alias_of=canonical.tag_id,
        )
        db_session.add(alias)
        await db_session.commit()
        await db_session.refresh(alias)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminaliasident", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # Try to add a pixiv profile link to the ALIAS tag
        response = await client.post(
            f"/api/v1/tags/{alias.tag_id}/links",
            json={"url": "https://www.pixiv.net/users/21412050"},
            headers=headers,
        )
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert canonical.title in detail
        assert "canonical tag" in detail

        # No link row was created for the alias
        links_result = await db_session.execute(
            select(TagExternalLinks).where(
                TagExternalLinks.tag_id == alias.tag_id  # type: ignore[arg-type]
            )
        )
        assert links_result.scalars().all() == []

    async def test_add_non_identity_link_to_alias_tag_still_works(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A URL that doesn't parse as an identity keeps working on an alias
        tag -- the guard only blocks identity-bearing URLs."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="adminaliasnonident",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminaliasnonident@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create canonical artist tag and an alias pointing at it
        canonical = Tags(title="canonical artist two", desc="Test artist", type=TagType.ARTIST)
        db_session.add(canonical)
        await db_session.commit()
        await db_session.refresh(canonical)

        alias = Tags(
            title="alias artist two",
            desc="Test artist alias",
            type=TagType.ARTIST,
            alias_of=canonical.tag_id,
        )
        db_session.add(alias)
        await db_session.commit()
        await db_session.refresh(alias)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminaliasnonident", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # Add a non-identity link to the ALIAS tag
        response = await client.post(
            f"/api/v1/tags/{alias.tag_id}/links",
            json={"url": "https://example.com/some-page"},
            headers=headers,
        )
        assert response.status_code == 201
        body = response.json()
        assert body["url"] == "https://example.com/some-page"
        assert body["site"] is None
        assert body["external_id"] is None


@pytest.mark.api
class TestDeleteTagLink:
    """Tests for DELETE /api/v1/tags/{tag_id}/links/{link_id} endpoint."""

    async def test_delete_link_from_tag(self, client: AsyncClient, db_session: AsyncSession):
        """Test deleting an external link from a tag."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindellink",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindellink@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag with link
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindellink", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Delete link
        response = await client.delete(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 204

    async def test_delete_nonexistent_link(self, client: AsyncClient, db_session: AsyncSession):
        """Test deleting non-existent link returns 404."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindel404",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindel404@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create tag (without link)
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindel404", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to delete non-existent link
        response = await client.delete(
            f"/api/v1/tags/{tag.tag_id}/links/999999",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 404

    async def test_delete_link_from_wrong_tag(self, client: AsyncClient, db_session: AsyncSession):
        """Test deleting link using wrong tag_id returns 404."""
        # Create TAG_UPDATE permission
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        # Create admin user
        admin = Users(
            username="admindelwrong",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindelwrong@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        # Grant TAG_UPDATE permission
        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        # Create two tags
        tag1 = Tags(title="tag1", desc="Test", type=TagType.ARTIST)
        tag2 = Tags(title="tag2", desc="Test", type=TagType.ARTIST)
        db_session.add_all([tag1, tag2])
        await db_session.commit()
        await db_session.refresh(tag1)
        await db_session.refresh(tag2)

        # Add link to tag1
        link = TagExternalLinks(tag_id=tag1.tag_id, url="https://example.com")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        # Login as admin
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindelwrong", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to delete link from wrong tag
        response = await client.delete(
            f"/api/v1/tags/{tag2.tag_id}/links/{link.link_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 404

    async def test_delete_link_without_permission(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that users without TAG_UPDATE permission cannot delete links."""
        # Create regular user without permission
        user = Users(
            username="regulardellinkuser",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="regulardellink@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()

        # Create tag with link
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "regulardellinkuser", "password": "Password123!"},
        )
        access_token = login_response.json()["access_token"]

        # Try to delete link
        response = await client.delete(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 403


@pytest.mark.api
class TestGetTagWithLinks:
    """Tests for GET /api/v1/tags/{tag_id} endpoint with links."""

    async def test_get_tag_with_links(self, client: AsyncClient, db_session: AsyncSession):
        """Test that tag details include external links with full metadata."""
        # Create tag with links
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Add multiple links
        link1 = TagExternalLinks(tag_id=tag.tag_id, url="https://twitter.com/artist")
        link2 = TagExternalLinks(tag_id=tag.tag_id, url="https://pixiv.net/users/123")
        db_session.add_all([link1, link2])
        await db_session.commit()
        await db_session.refresh(link1)
        await db_session.refresh(link2)

        # Get tag details
        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()
        assert "links" in data
        assert len(data["links"]) == 2

        # Links should be objects with link_id, url, and date_added
        urls = [link["url"] for link in data["links"]]
        assert "https://twitter.com/artist" in urls
        assert "https://pixiv.net/users/123" in urls

        # Verify each link has required fields
        for link in data["links"]:
            assert "link_id" in link
            assert "url" in link
            assert "date_added" in link
            assert isinstance(link["link_id"], int)

    async def test_get_tag_without_links(self, client: AsyncClient, db_session: AsyncSession):
        """Test that tags without links have empty links array."""
        # Create tag without links
        tag = Tags(title="test tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Get tag details
        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()
        assert "links" in data
        assert data["links"] == []


@pytest.mark.api
class TestTagLinkOrdering:
    """Default ordering (shuu-wiki first) and custom drag-reordering of links."""

    async def _admin_token(self, client: AsyncClient, db_session: AsyncSession, suffix: str) -> str:
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username=f"linkorder{suffix}",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email=f"linkorder{suffix}@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        db_session.add(UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1))
        await db_session.commit()

        login = await client.post(
            "/api/v1/auth/login",
            json={"username": f"linkorder{suffix}", "password": "AdminPassword123!"},
        )
        return login.json()["access_token"]

    async def test_links_default_to_shuu_wiki_first(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """With no custom order, a shuu-wiki link sorts before an OLDER non-wiki link."""
        tag = Tags(title="ordering tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Non-wiki link is older; shuu-wiki link is newer. Default order must still
        # put the wiki link first (it overrides date_added).
        non_wiki = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://pixiv.net/users/1",
            date_added=datetime(2020, 1, 1, tzinfo=UTC),
        )
        wiki = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://e-shuushuu.net/wiki/index.php?title=Foo",
            date_added=datetime(2021, 1, 1, tzinfo=UTC),
        )
        db_session.add_all([non_wiki, wiki])
        await db_session.commit()

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        urls = [link["url"] for link in response.json()["links"]]
        assert urls == [
            "https://e-shuushuu.net/wiki/index.php?title=Foo",
            "https://pixiv.net/users/1",
        ]

    async def test_reorder_links_overrides_default(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A custom order set via the reorder endpoint overrides the default."""
        token = await self._admin_token(client, db_session, "reorder")

        tag = Tags(title="reorder tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        a = TagExternalLinks(tag_id=tag.tag_id, url="https://a.example/1")
        b = TagExternalLinks(tag_id=tag.tag_id, url="https://b.example/2")
        c = TagExternalLinks(tag_id=tag.tag_id, url="https://c.example/3")
        db_session.add_all([a, b, c])
        await db_session.commit()
        await db_session.refresh(a)
        await db_session.refresh(b)
        await db_session.refresh(c)

        resp = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/reorder",
            json={"link_ids": [c.link_id, a.link_id, b.link_id]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        urls = [link["url"] for link in response.json()["links"]]
        assert urls == ["https://c.example/3", "https://a.example/1", "https://b.example/2"]

    async def test_new_link_appends_after_custom_order(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """A link added after a custom order (no position) appends at the end."""
        token = await self._admin_token(client, db_session, "append")

        tag = Tags(title="append tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        a = TagExternalLinks(tag_id=tag.tag_id, url="https://a.example/1")
        b = TagExternalLinks(tag_id=tag.tag_id, url="https://b.example/2")
        db_session.add_all([a, b])
        await db_session.commit()
        await db_session.refresh(a)
        await db_session.refresh(b)

        # Custom order: B, A.
        await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/reorder",
            json={"link_ids": [b.link_id, a.link_id]},
            headers={"Authorization": f"Bearer {token}"},
        )
        # New link with no position must come after the custom-ordered ones.
        new = TagExternalLinks(tag_id=tag.tag_id, url="https://new.example/3")
        db_session.add(new)
        await db_session.commit()

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        urls = [link["url"] for link in response.json()["links"]]
        assert urls == [
            "https://b.example/2",
            "https://a.example/1",
            "https://new.example/3",
        ]

    async def test_reorder_rejects_link_from_another_tag(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Reorder fails if a link_id doesn't belong to the target tag."""
        token = await self._admin_token(client, db_session, "foreign")

        tag1 = Tags(title="tag one", type=TagType.ARTIST)
        tag2 = Tags(title="tag two", type=TagType.ARTIST)
        db_session.add_all([tag1, tag2])
        await db_session.commit()
        await db_session.refresh(tag1)
        await db_session.refresh(tag2)

        own = TagExternalLinks(tag_id=tag1.tag_id, url="https://own.example/1")
        foreign = TagExternalLinks(tag_id=tag2.tag_id, url="https://foreign.example/2")
        db_session.add_all([own, foreign])
        await db_session.commit()
        await db_session.refresh(own)
        await db_session.refresh(foreign)

        resp = await client.patch(
            f"/api/v1/tags/{tag1.tag_id}/links/reorder",
            json={"link_ids": [own.link_id, foreign.link_id]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400

    async def test_reorder_rejects_duplicate_link_ids(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Reorder fails on duplicate link_ids (would silently overwrite a position)."""
        token = await self._admin_token(client, db_session, "dupe")
        tag = Tags(title="dupe reorder tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)
        a = TagExternalLinks(tag_id=tag.tag_id, url="https://a.example/1")
        b = TagExternalLinks(tag_id=tag.tag_id, url="https://b.example/2")
        db_session.add_all([a, b])
        await db_session.commit()
        await db_session.refresh(a)

        resp = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/reorder",
            json={"link_ids": [a.link_id, a.link_id]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400

    async def test_reorder_rejects_incomplete_link_ids(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Reorder fails if link_ids omits one of the tag's links (no partial reorders)."""
        token = await self._admin_token(client, db_session, "incomplete")
        tag = Tags(title="incomplete reorder tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)
        a = TagExternalLinks(tag_id=tag.tag_id, url="https://a.example/1")
        b = TagExternalLinks(tag_id=tag.tag_id, url="https://b.example/2")
        db_session.add_all([a, b])
        await db_session.commit()
        await db_session.refresh(a)

        resp = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/reorder",
            json={"link_ids": [a.link_id]},  # missing b
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 400

    async def test_reorder_requires_permission(self, client: AsyncClient, db_session: AsyncSession):
        """A user without tag_update cannot reorder links."""
        user = Users(
            username="noreorderuser",
            password=get_password_hash("Password123!"),
            password_type="bcrypt",
            salt="",
            email="noreorder@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)

        tag = Tags(title="perm tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://x.example/1")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "noreorderuser", "password": "Password123!"},
        )
        token = login.json()["access_token"]

        resp = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/reorder",
            json={"link_ids": [link.link_id]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403

    async def test_new_wiki_link_floats_to_top(self, client: AsyncClient, db_session: AsyncSession):
        """A newly added shuu-wiki link goes to the very top, above an existing wiki link."""
        token = await self._admin_token(client, db_session, "wikitop")

        tag = Tags(title="wiki top tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Existing links: an OLDER shuu-wiki link and a non-wiki link.
        old_wiki = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://e-shuushuu.net/wiki/index.php?title=Old",
            date_added=datetime(2020, 1, 1, tzinfo=UTC),
        )
        other = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://pixiv.net/users/1",
            date_added=datetime(2019, 1, 1, tzinfo=UTC),
        )
        db_session.add_all([old_wiki, other])
        await db_session.commit()

        # Add a NEW shuu-wiki link via the API.
        resp = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json={"url": "https://e-shuushuu.net/wiki/index.php?title=New"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        urls = [link["url"] for link in response.json()["links"]]
        # New wiki floats to the top, above the older wiki, then the non-wiki link.
        assert urls == [
            "https://e-shuushuu.net/wiki/index.php?title=New",
            "https://e-shuushuu.net/wiki/index.php?title=Old",
            "https://pixiv.net/users/1",
        ]

    async def test_subdomain_wiki_link_floats_to_top(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """The newer wiki.e-shuushuu.net subdomain form also counts as a shuu-wiki link."""
        token = await self._admin_token(client, db_session, "subwiki")

        tag = Tags(title="subdomain wiki tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        # Existing non-wiki link (mirrors the reported tag: an x.com link first).
        existing = TagExternalLinks(tag_id=tag.tag_id, url="https://x.com/someone")
        db_session.add(existing)
        await db_session.commit()

        resp = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json={"url": "https://wiki.e-shuushuu.net/artists/iromi"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        urls = [link["url"] for link in response.json()["links"]]
        assert urls[0] == "https://wiki.e-shuushuu.net/artists/iromi"

    async def test_new_non_wiki_link_appends(self, client: AsyncClient, db_session: AsyncSession):
        """A newly added non-wiki link appends (does not jump above existing links)."""
        token = await self._admin_token(client, db_session, "nonwiki")

        tag = Tags(title="non wiki append tag", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        wiki = TagExternalLinks(
            tag_id=tag.tag_id, url="https://e-shuushuu.net/wiki/index.php?title=W"
        )
        db_session.add(wiki)
        await db_session.commit()

        resp = await client.post(
            f"/api/v1/tags/{tag.tag_id}/links",
            json={"url": "https://pixiv.net/users/2"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        urls = [link["url"] for link in response.json()["links"]]
        assert urls == [
            "https://e-shuushuu.net/wiki/index.php?title=W",
            "https://pixiv.net/users/2",
        ]


@pytest.mark.api
class TestUpdateTagExternalLink:
    """Tests for PATCH /tags/{tag_id}/links/{link_id} endpoint."""

    async def test_mark_link_as_dead(self, client: AsyncClient, db_session: AsyncSession):
        """Test marking an external link as dead sets dead_at timestamp."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admindeadlink",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindeadlink@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="dead link artist", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com/dead")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindeadlink", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={"is_dead": True},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["dead_at"] is not None
        assert data["archive_url"] is None
        assert data["url"] == "https://example.com/dead"

    async def test_mark_link_dead_with_archive_url(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test marking a link dead and providing archive URL in one request."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admindeadarchive",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admindeadarchive@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="archive link artist", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com/archived")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admindeadarchive", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={
                "is_dead": True,
                "archive_url": "https://web.archive.org/web/20090302035041/https://example.com/archived",
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["dead_at"] is not None
        assert (
            data["archive_url"]
            == "https://web.archive.org/web/20090302035041/https://example.com/archived"
        )

    async def test_unmark_link_as_dead(self, client: AsyncClient, db_session: AsyncSession):
        """Test setting is_dead=False clears dead_at."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminunmark",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminunmark@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="unmark artist", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        from datetime import UTC, datetime

        link = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://example.com/revived",
            dead_at=datetime.now(UTC),
        )
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminunmark", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={"is_dead": False},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["dead_at"] is None

    async def test_set_archive_url_only(self, client: AsyncClient, db_session: AsyncSession):
        """Test setting archive_url without changing dead status."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminarchiveonly",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminarchiveonly@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="archive only artist", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com/archive-only")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminarchiveonly", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={
                "archive_url": "https://web.archive.org/web/2024/https://example.com/archive-only"
            },
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["dead_at"] is None
        assert (
            data["archive_url"]
            == "https://web.archive.org/web/2024/https://example.com/archive-only"
        )

    async def test_update_nonexistent_link(self, client: AsyncClient, db_session: AsyncSession):
        """Test updating a nonexistent link returns 404."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admin404link",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admin404link@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="404 link tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admin404link", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/99999",
            json={"is_dead": True},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 404

    async def test_update_link_without_permission(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test updating a link without TAG_UPDATE permission returns 403."""
        user = Users(
            username="nopermupdate",
            password=get_password_hash("UserPassword123!"),
            password_type="bcrypt",
            salt="",
            email="nopermupdate@example.com",
            active=1,
            admin=0,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)

        tag = Tags(title="no perm tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com/noperm")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "nopermupdate", "password": "UserPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={"is_dead": True},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 403

    async def test_invalid_archive_url_rejected(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that archive URLs without http/https are rejected."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admininvalidarchive",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admininvalidarchive@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="invalid archive tag", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(tag_id=tag.tag_id, url="https://example.com/invalid")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admininvalidarchive", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={"archive_url": "ftp://not-http.com"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_mark_dead_is_idempotent(self, client: AsyncClient, db_session: AsyncSession):
        """Test that marking an already-dead link doesn't change dead_at timestamp."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminidempotent",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminidempotent@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="idempotent artist", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        from datetime import UTC, datetime

        original_dead_at = datetime(2025, 1, 1, tzinfo=UTC)
        link = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://example.com/idempotent",
            dead_at=original_dead_at,
        )
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminidempotent", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={"is_dead": True},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["dead_at"] == "2025-01-01T00:00:00Z"

    async def test_clear_archive_url(self, client: AsyncClient, db_session: AsyncSession):
        """Test that sending archive_url: null clears an existing archive URL."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="admincleararchive",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="admincleararchive@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag = Tags(title="clear archive artist", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        link = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://example.com/clear-archive",
            archive_url="https://web.archive.org/web/2025/https://example.com/clear-archive",
        )
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "admincleararchive", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag.tag_id}/links/{link.link_id}",
            json={"archive_url": None},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["archive_url"] is None

    async def test_update_link_on_wrong_tag(self, client: AsyncClient, db_session: AsyncSession):
        """Test that patching a link via a different tag's URL returns 404."""
        perm = Perms(title="tag_update", desc="Update tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="adminwrongtag",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="adminwrongtag@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(
            user_id=admin.user_id,
            perm_id=perm.perm_id,
            permvalue=1,
        )
        db_session.add(user_perm)
        await db_session.commit()

        tag_a = Tags(title="tag a", desc="Test", type=TagType.ARTIST)
        tag_b = Tags(title="tag b", desc="Test", type=TagType.ARTIST)
        db_session.add_all([tag_a, tag_b])
        await db_session.commit()
        await db_session.refresh(tag_a)
        await db_session.refresh(tag_b)

        link = TagExternalLinks(tag_id=tag_a.tag_id, url="https://example.com/wrong-tag")
        db_session.add(link)
        await db_session.commit()
        await db_session.refresh(link)

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "adminwrongtag", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.patch(
            f"/api/v1/tags/{tag_b.tag_id}/links/{link.link_id}",
            json={"is_dead": True},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 404

    async def test_tag_detail_includes_dead_link_fields(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that tag detail response includes dead_at and archive_url on links."""
        tag = Tags(title="detail dead link", desc="Test", type=TagType.ARTIST)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        from datetime import UTC, datetime

        link = TagExternalLinks(
            tag_id=tag.tag_id,
            url="https://example.com/detail",
            dead_at=datetime(2025, 6, 15, tzinfo=UTC),
            archive_url="https://web.archive.org/web/2025/https://example.com/detail",
        )
        db_session.add(link)
        await db_session.commit()

        response = await client.get(f"/api/v1/tags/{tag.tag_id}")
        assert response.status_code == 200
        data = response.json()
        assert len(data["links"]) == 1
        link_data = data["links"][0]
        assert link_data["dead_at"] == "2025-06-15T00:00:00Z"
        assert (
            link_data["archive_url"]
            == "https://web.archive.org/web/2025/https://example.com/detail"
        )


@pytest.mark.api
class TestGetTagHierarchy:
    """Tests for get_tag_hierarchy function.

    This function uses a recursive CTE to efficiently get all descendant tags
    in a tag's hierarchy (children, grandchildren, etc.).
    """

    async def test_single_tag_no_children(self, db_session: AsyncSession):
        """Test hierarchy for a tag with no children returns only itself."""
        tag = Tags(title="lone tag", desc="No children", type=TagType.THEME)
        db_session.add(tag)
        await db_session.commit()
        await db_session.refresh(tag)

        hierarchy = await get_tag_hierarchy(db_session, tag.tag_id)

        assert hierarchy == [tag.tag_id]

    async def test_parent_with_direct_children(self, db_session: AsyncSession):
        """Test hierarchy includes direct children."""
        # Create parent
        parent = Tags(title="parent", desc="Parent tag", type=TagType.THEME)
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        # Create children
        child1 = Tags(
            title="child1",
            desc="First child",
            type=TagType.THEME,
            inheritedfrom_id=parent.tag_id,
        )
        child2 = Tags(
            title="child2",
            desc="Second child",
            type=TagType.THEME,
            inheritedfrom_id=parent.tag_id,
        )
        db_session.add_all([child1, child2])
        await db_session.commit()
        await db_session.refresh(child1)
        await db_session.refresh(child2)

        hierarchy = await get_tag_hierarchy(db_session, parent.tag_id)

        assert set(hierarchy) == {parent.tag_id, child1.tag_id, child2.tag_id}

    async def test_multi_level_hierarchy(self, db_session: AsyncSession):
        """Test hierarchy includes grandchildren (multi-level)."""
        # Create grandparent -> parent -> child structure
        grandparent = Tags(title="food", desc="Top level", type=TagType.THEME)
        db_session.add(grandparent)
        await db_session.commit()
        await db_session.refresh(grandparent)

        parent = Tags(
            title="sweets",
            desc="Child of food",
            type=TagType.THEME,
            inheritedfrom_id=grandparent.tag_id,
        )
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        grandchild = Tags(
            title="cake",
            desc="Child of sweets",
            type=TagType.THEME,
            inheritedfrom_id=parent.tag_id,
        )
        db_session.add(grandchild)
        await db_session.commit()
        await db_session.refresh(grandchild)

        # Query from top level should include all descendants
        hierarchy = await get_tag_hierarchy(db_session, grandparent.tag_id)

        assert set(hierarchy) == {grandparent.tag_id, parent.tag_id, grandchild.tag_id}

    async def test_max_depth_limits_recursion(self, db_session: AsyncSession):
        """Test that max_depth parameter limits how deep the hierarchy goes."""
        # Create a 4-level deep hierarchy
        level1 = Tags(title="level1", desc="Level 1", type=TagType.THEME)
        db_session.add(level1)
        await db_session.commit()
        await db_session.refresh(level1)

        level2 = Tags(title="level2", type=TagType.THEME, inheritedfrom_id=level1.tag_id)
        db_session.add(level2)
        await db_session.commit()
        await db_session.refresh(level2)

        level3 = Tags(title="level3", type=TagType.THEME, inheritedfrom_id=level2.tag_id)
        db_session.add(level3)
        await db_session.commit()
        await db_session.refresh(level3)

        level4 = Tags(title="level4", type=TagType.THEME, inheritedfrom_id=level3.tag_id)
        db_session.add(level4)
        await db_session.commit()
        await db_session.refresh(level4)

        # With max_depth=2, should only get level1 and level2
        hierarchy = await get_tag_hierarchy(db_session, level1.tag_id, max_depth=2)
        assert set(hierarchy) == {level1.tag_id, level2.tag_id}

        # With max_depth=3, should get level1, level2, and level3
        hierarchy = await get_tag_hierarchy(db_session, level1.tag_id, max_depth=3)
        assert set(hierarchy) == {level1.tag_id, level2.tag_id, level3.tag_id}

        # With default max_depth (10), should get all levels
        hierarchy = await get_tag_hierarchy(db_session, level1.tag_id)
        assert set(hierarchy) == {
            level1.tag_id,
            level2.tag_id,
            level3.tag_id,
            level4.tag_id,
        }

    async def test_child_hierarchy_excludes_parent(self, db_session: AsyncSession):
        """Test querying a child tag does not include its parent."""
        parent = Tags(title="parent", desc="Parent", type=TagType.THEME)
        db_session.add(parent)
        await db_session.commit()
        await db_session.refresh(parent)

        child = Tags(
            title="child",
            desc="Child",
            type=TagType.THEME,
            inheritedfrom_id=parent.tag_id,
        )
        db_session.add(child)
        await db_session.commit()
        await db_session.refresh(child)

        # Query from child should not include parent
        hierarchy = await get_tag_hierarchy(db_session, child.tag_id)

        assert hierarchy == [child.tag_id]
        assert parent.tag_id not in hierarchy


@pytest.mark.api
class TestTagNameValidation:
    """Tests for tag name character validation.

    Tag names must only contain:
    - Latin letters (a-z, A-Z)
    - Digits (0-9)
    - CJK characters (Chinese, Japanese kanji, Korean)
    - Hiragana and Katakana
    - Basic punctuation: space, hyphen, period, apostrophe, colon,
      parentheses, exclamation, question mark, ampersand, forward slash,
      comma, underscore

    Additionally:
    - Minimum length: 2 characters
    - Maximum length: 255 characters
    - Consecutive spaces are normalized to single space
    """

    async def test_valid_latin_tag_name(self, client: AsyncClient, db_session: AsyncSession):
        """Test that basic Latin letters are allowed."""
        # Create TAG_CREATE permission and admin user
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagvalidadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagvalidadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        # Login
        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagvalidadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Create tag with valid Latin name
        response = await client.post(
            "/api/v1/tags",
            json={"title": "School Uniform", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        assert response.json()["title"] == "School Uniform"

    async def test_reject_cjk_tag_name(self, client: AsyncClient, db_session: AsyncSession):
        """Test that CJK characters (Japanese kanji, Chinese) are rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagcjkadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagcjkadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagcjkadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # CJK characters are not allowed (ASCII-only)
        response = await client.post(
            "/api/v1/tags",
            json={"title": "桜木花道", "type": TagType.CHARACTER},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_reject_hiragana_katakana_tag_name(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that Hiragana and Katakana are rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagkanaadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagkanaadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagkanaadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Hiragana not allowed (ASCII-only)
        response = await client.post(
            "/api/v1/tags",
            json={"title": "ひらがな", "type": TagType.CHARACTER},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

        # Katakana not allowed (ASCII-only)
        response = await client.post(
            "/api/v1/tags",
            json={"title": "カタカナ", "type": TagType.CHARACTER},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_reject_korean_tag_name(self, client: AsyncClient, db_session: AsyncSession):
        """Test that Korean Hangul is rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagkoreanadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagkoreanadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagkoreanadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Korean not allowed (ASCII-only)
        response = await client.post(
            "/api/v1/tags",
            json={"title": "한글태그", "type": TagType.CHARACTER},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_valid_punctuation_in_tag_name(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that allowed punctuation characters work."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagpunctadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagpunctadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagpunctadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Test various valid punctuation
        valid_names = [
            "C.C.",  # periods
            "Re:Zero",  # colon
            "Fate/Stay Night",  # forward slash
            "Sakura (Naruto)",  # parentheses
            "K-On!",  # hyphen and exclamation
            "Who's that?",  # apostrophe and question mark
            "Tom & Jerry",  # ampersand
            "test_tag",  # underscore
            "One, Two, Three",  # comma
        ]

        for _i, name in enumerate(valid_names):
            response = await client.post(
                "/api/v1/tags",
                json={"title": name, "type": TagType.THEME},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert response.status_code == 200, f"Failed for: {name}"

    async def test_invalid_decorative_symbols(self, client: AsyncClient, db_session: AsyncSession):
        """Test that decorative unicode symbols are rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="taginvalidadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="taginvalidadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "taginvalidadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Test invalid decorative symbols
        invalid_names = [
            "｡☆",  # fullwidth period and star
            "（ФωФ）",  # fullwidth parens, Cyrillic, Greek
            "ꕤ H U H U ꕤ",  # decorative Vai syllable
            "★ star ★",  # star symbols
            "♥ heart ♥",  # heart symbols
            "→ arrow",  # arrow symbol
        ]

        for name in invalid_names:
            response = await client.post(
                "/api/v1/tags",
                json={"title": name, "type": TagType.THEME},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert response.status_code == 422, f"Should reject: {name}"

    async def test_invalid_fullwidth_punctuation(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that fullwidth punctuation is rejected (use ASCII instead)."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagfwadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagfwadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagfwadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Test fullwidth punctuation (should be rejected)
        invalid_names = [
            "test（fullwidth）",  # fullwidth parentheses
            "test。period",  # fullwidth period
            "test！exclaim",  # fullwidth exclamation
        ]

        for name in invalid_names:
            response = await client.post(
                "/api/v1/tags",
                json={"title": name, "type": TagType.THEME},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert response.status_code == 422, f"Should reject fullwidth: {name}"

    async def test_invalid_cyrillic_greek(self, client: AsyncClient, db_session: AsyncSession):
        """Test that Cyrillic and Greek letters are rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagcyrilladmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagcyrilladmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagcyrilladmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Cyrillic and Greek should be rejected
        invalid_names = [
            "Привет",  # Cyrillic
            "αβγ",  # Greek
            "ωmega",  # Mixed Greek omega with Latin
        ]

        for name in invalid_names:
            response = await client.post(
                "/api/v1/tags",
                json={"title": name, "type": TagType.THEME},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert response.status_code == 422, f"Should reject: {name}"

    async def test_minimum_length_validation(self, client: AsyncClient, db_session: AsyncSession):
        """Test that tag names must be at least 2 characters."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagminadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagminadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagminadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Single character should be rejected
        response = await client.post(
            "/api/v1/tags",
            json={"title": "A", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

        # Two characters should be allowed
        response = await client.post(
            "/api/v1/tags",
            json={"title": "AB", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

    async def test_maximum_length_validation(self, client: AsyncClient, db_session: AsyncSession):
        """Test that tag names cannot exceed 255 characters."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagmaxadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagmaxadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagmaxadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # 256 characters should be rejected
        response = await client.post(
            "/api/v1/tags",
            json={"title": "A" * 256, "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

        # 255 characters should be allowed
        response = await client.post(
            "/api/v1/tags",
            json={"title": "A" * 255, "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

    async def test_consecutive_spaces_normalized(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Test that consecutive spaces are normalized to single space."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagspaceadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagspaceadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagspaceadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Multiple spaces should be normalized
        response = await client.post(
            "/api/v1/tags",
            json={"title": "School    Uniform", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200
        # The title should be normalized
        assert response.json()["title"] == "School Uniform"

    async def test_reject_leading_bang_or_dash(self, client: AsyncClient, db_session: AsyncSession):
        """Test that tags starting with ! or - are rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagleadingadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagleadingadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagleadingadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Tags starting with ! should be rejected
        response = await client.post(
            "/api/v1/tags",
            json={"title": "!foo", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

        # Tags starting with - should be rejected
        response = await client.post(
            "/api/v1/tags",
            json={"title": "-foo", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

        # ! and - are fine in non-leading positions
        response = await client.post(
            "/api/v1/tags",
            json={"title": "foo-bar", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

        response = await client.post(
            "/api/v1/tags",
            json={"title": "foo!", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 200

    async def test_reject_backtick_in_tag_name(self, client: AsyncClient, db_session: AsyncSession):
        """Test that backtick character is rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagbacktickadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagbacktickadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagbacktickadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        response = await client.post(
            "/api/v1/tags",
            json={"title": "foo`bar", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_tag_update_validation(self, client: AsyncClient, db_session: AsyncSession):
        """Test that tag update also validates the title."""
        # Create permissions
        create_perm = Perms(title="tag_create", desc="Create tags")
        update_perm = Perms(title="tag_update", desc="Update tags")
        db_session.add_all([create_perm, update_perm])
        await db_session.commit()
        await db_session.refresh(create_perm)
        await db_session.refresh(update_perm)

        admin = Users(
            username="tagupdatevalidadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagupdatevalidadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm1 = UserPerms(user_id=admin.user_id, perm_id=create_perm.perm_id, permvalue=1)
        user_perm2 = UserPerms(user_id=admin.user_id, perm_id=update_perm.perm_id, permvalue=1)
        db_session.add_all([user_perm1, user_perm2])
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagupdatevalidadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Create a valid tag first
        create_response = await client.post(
            "/api/v1/tags",
            json={"title": "Valid Tag", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert create_response.status_code == 200
        tag_id = create_response.json()["tag_id"]

        # Try to update with invalid name
        response = await client.put(
            f"/api/v1/tags/{tag_id}",
            json={"title": "★ Invalid ★", "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

    async def test_create_tag_requires_title(self, client: AsyncClient, db_session: AsyncSession):
        """Test that creating a tag without title is rejected."""
        perm = Perms(title="tag_create", desc="Create tags")
        db_session.add(perm)
        await db_session.commit()
        await db_session.refresh(perm)

        admin = Users(
            username="tagrequiredadmin",
            password=get_password_hash("AdminPassword123!"),
            password_type="bcrypt",
            salt="",
            email="tagrequiredadmin@example.com",
            active=1,
            admin=1,
        )
        db_session.add(admin)
        await db_session.commit()
        await db_session.refresh(admin)

        user_perm = UserPerms(user_id=admin.user_id, perm_id=perm.perm_id, permvalue=1)
        db_session.add(user_perm)
        await db_session.commit()

        login_response = await client.post(
            "/api/v1/auth/login",
            json={"username": "tagrequiredadmin", "password": "AdminPassword123!"},
        )
        access_token = login_response.json()["access_token"]

        # Missing title should be rejected
        response = await client.post(
            "/api/v1/tags",
            json={"type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422

        # Explicit null title should be rejected
        response = await client.post(
            "/api/v1/tags",
            json={"title": None, "type": TagType.THEME},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert response.status_code == 422
