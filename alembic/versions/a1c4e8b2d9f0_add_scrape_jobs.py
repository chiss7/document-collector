"""add_scrape_jobs

Revision ID: a1c4e8b2d9f0
Revises: f3b8a2c1d4e6
Create Date: 2026-11-28 16:40:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "a1c4e8b2d9f0"
down_revision: Union[str, Sequence[str], None] = "f3b8a2c1d4e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS scrape_jobs (
            id UUID PRIMARY KEY,
            source VARCHAR(20) NOT NULL,
            method VARCHAR(50) NOT NULL,
            status VARCHAR(20) NOT NULL,
            saved INTEGER,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_scrape_jobs_source_status
        ON scrape_jobs (source, status)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_scrape_jobs_source_status")
    op.execute("DROP TABLE IF EXISTS scrape_jobs")
