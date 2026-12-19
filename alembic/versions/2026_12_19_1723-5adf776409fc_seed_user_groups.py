"""seed user groups

Revision ID: 5adf776409fc
Revises: 30333f30554e
Create Date: 2026-12-19 17:23:18.801567

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5adf776409fc'
down_revision: Union[str, Sequence[str], None] = '30333f30554e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO user_groups (name) VALUES "
        "('USER'), ('MODERATOR'), ('ADMIN') ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM user_groups WHERE name IN ('USER', 'MODERATOR', 'ADMIN')")
