"""M5.2 / M6.1 — Durable Auth Sessions, Token Revocation, Project Sharing & Auth Audit

Revision ID: 0015_m5_2_auth_sessions_and_sharing
Revises: 0014_plugin_sandboxing
Create Date: 2026-12-08
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0015_m5_2_auth_sessions_and_sharing"
down_revision = "0014_plugin_sandboxing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if not inspector.has_table("auth_refresh_sessions"):
        op.create_table(
            "auth_refresh_sessions",
            sa.Column("jti", sa.String(64), primary_key=True),
            sa.Column("family_id", sa.String(64), nullable=False),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(50), nullable=False),
            sa.Column("expires_at", sa.Integer(), nullable=False),
            sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("replaced_by", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_auth_refresh_sessions_family_id", "auth_refresh_sessions", ["family_id"])
        op.create_index("ix_auth_refresh_sessions_user_id", "auth_refresh_sessions", ["user_id"])

    if not inspector.has_table("auth_revoked_tokens"):
        op.create_table(
            "auth_revoked_tokens",
            sa.Column("jti", sa.String(64), primary_key=True),
            sa.Column("user_id", sa.String(36), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_auth_revoked_tokens_user_id", "auth_revoked_tokens", ["user_id"])

    if not inspector.has_table("project_members"):
        op.create_table(
            "project_members",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("project_role", sa.String(32), nullable=False, server_default="editor"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
        )
        op.create_index("ix_project_members_project_id", "project_members", ["project_id"])
        op.create_index("ix_project_members_user_id", "project_members", ["user_id"])

    if not inspector.has_table("auth_audit_events"):
        op.create_table(
            "auth_audit_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("event_type", sa.String(100), nullable=False),
            sa.Column("outcome", sa.String(32), nullable=False),
            sa.Column("user_id", sa.String(36), nullable=True),
            sa.Column("email", sa.String(255), nullable=True),
            sa.Column("resource", sa.String(255), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
            sa.Column("occurred_at", sa.String(64), nullable=False),
        )
        op.create_index("ix_auth_audit_events_event_type", "auth_audit_events", ["event_type"])
        op.create_index("ix_auth_audit_events_user_id", "auth_audit_events", ["user_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("auth_audit_events", "project_members", "auth_revoked_tokens", "auth_refresh_sessions"):
        if inspector.has_table(table):
            op.drop_table(table)
