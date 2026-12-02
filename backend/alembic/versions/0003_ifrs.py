"""отчётность эмитентов по МСФО

Добавляет справочник эмитентов, загруженные отчёты и распознанные показатели.
Значения хранятся в валюте отчёта с учётом множителя scale (например, если
отчёт составлен в миллионах, value уже умножено на 1 000 000).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(24, 8)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "ifrs_issuers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(256), nullable=False, unique=True),
        sa.Column("inn", sa.String(16)),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "ifrs_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "issuer_id",
            sa.Integer(),
            sa.ForeignKey("ifrs_issuers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("period_type", sa.String(16), nullable=False, server_default="YEAR"),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date()),
        sa.Column("currency", sa.String(8), nullable=False, server_default="RUB"),
        sa.Column("scale", MONEY, nullable=False, server_default="1"),
        sa.Column("filename", sa.String(256), nullable=False),
        sa.Column("stored_name", sa.String(128)),
        sa.Column("file_format", sa.String(16), nullable=False, server_default="pdf"),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PARSED"),
        sa.Column("warnings", postgresql.JSONB()),
        sa.Column("figures_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ifrs_reports_issuer_id", "ifrs_reports", ["issuer_id"])
    op.create_index(
        "ix_ifrs_report_issuer_period",
        "ifrs_reports",
        ["issuer_id", "fiscal_year", "period_type"],
    )

    op.create_table(
        "ifrs_figures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "report_id",
            sa.Integer(),
            sa.ForeignKey("ifrs_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("metric", sa.String(48), nullable=False),
        sa.Column("section", sa.String(24), nullable=False),
        sa.Column("value", MONEY, nullable=False),
        sa.Column("raw_value", sa.String(64)),
        sa.Column("raw_label", sa.String(512)),
        sa.UniqueConstraint("report_id", "metric", name="uq_ifrs_figure_report_metric"),
    )
    op.create_index("ix_ifrs_figures_report_id", "ifrs_figures", ["report_id"])


def downgrade() -> None:
    op.drop_index("ix_ifrs_figures_report_id", table_name="ifrs_figures")
    op.drop_table("ifrs_figures")
    op.drop_index("ix_ifrs_report_issuer_period", table_name="ifrs_reports")
    op.drop_index("ix_ifrs_reports_issuer_id", table_name="ifrs_reports")
    op.drop_table("ifrs_reports")
    op.drop_table("ifrs_issuers")
