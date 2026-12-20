"""Versioned sources, browser consent, tickets and minimal analytics."""
from alembic import op
import sqlalchemy as sa

revision = "b713e902c011"
down_revision = "afd21b44b9ed"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('knowledge_sources',
        sa.Column('id', sa.String(), primary_key=True), sa.Column('url', sa.Text(), nullable=False, unique=True),
        sa.Column('title', sa.String(240), nullable=False), sa.Column('topic', sa.String(40), nullable=False),
        sa.Column('draft', sa.Text(), nullable=False), sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('published_revision', sa.Integer()), sa.Column('reviewed_at', sa.DateTime(timezone=True)),
        sa.Column('expires_at', sa.DateTime(timezone=True)), sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('knowledge_versions',
        sa.Column('source_id', sa.String(), sa.ForeignKey('knowledge_sources.id'), primary_key=True),
        sa.Column('revision', sa.Integer(), primary_key=True), sa.Column('content', sa.Text(), nullable=False),
        sa.Column('title', sa.String(240), nullable=False), sa.Column('topic', sa.String(40), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True)), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('browser_sessions', sa.Column('id', sa.String(64), primary_key=True),
        sa.Column('academic', sa.Boolean(), nullable=False), sa.Column('consent_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_browser_sessions_expires_at', 'browser_sessions', ['expires_at'])
    op.create_table('support_tickets', sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('session_id', sa.String(64), nullable=False), sa.Column('question', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False), sa.Column('assignee', sa.String(120), nullable=False),
        sa.Column('response', sa.Text(), nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_support_tickets_session_id', 'support_tickets', ['session_id'])
    op.create_index('ix_support_tickets_created_at', 'support_tickets', ['created_at'])
    op.create_table('interactions', sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('session_id', sa.String(64), nullable=False), sa.Column('outcome', sa.String(30), nullable=False),
        sa.Column('latency_ms', sa.Integer(), nullable=False), sa.Column('source_ids', sa.JSON(), nullable=False),
        sa.Column('feedback', sa.Boolean()), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_interactions_session_id', 'interactions', ['session_id'])
    op.create_index('ix_interactions_created_at', 'interactions', ['created_at'])
    op.create_table('audit_events', sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('actor', sa.String(20), nullable=False), sa.Column('action', sa.String(60), nullable=False),
        sa.Column('target_id', sa.String(120), nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    for name in ("audit_events", "interactions", "support_tickets", "browser_sessions", "knowledge_versions", "knowledge_sources"):
        op.drop_table(name)
