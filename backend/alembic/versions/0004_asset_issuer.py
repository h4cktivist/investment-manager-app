"""привязка активов к эмитентам МСФО

Добавляет в справочник инструментов ссылку на эмитента. Одна акция или
облигация относится к одному эмитенту, у эмитента может быть много бумаг.
При удалении эмитента бумаги остаются, ссылка просто очищается.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("assets", sa.Column("issuer_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_assets_issuer_id",
        "assets",
        "ifrs_issuers",
        ["issuer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_assets_issuer_id", "assets", ["issuer_id"])


def downgrade() -> None:
    op.drop_index("ix_assets_issuer_id", table_name="assets")
    op.drop_constraint("fk_assets_issuer_id", "assets", type_="foreignkey")
    op.drop_column("assets", "issuer_id")
