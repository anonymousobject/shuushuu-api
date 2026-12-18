"""banner season

Revision ID: 0010_banner_season
Revises: 0009_image_sort_seek_indexes
Create Date: 2026-12-15 12:00:00.000000

banners.season marks art that belongs to a seasonal theme (the frontend's
theme id, e.g. "christmas"). NULL is an ordinary banner in the rotation; a
seasonal row is never rotated or pinned. A free string, so a new season needs
no migration. No index: the table holds tens of rows.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010_banner_season"
down_revision: str | Sequence[str] | None = "0009_image_sort_seek_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("banners", sa.Column("season", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("banners", "season")
