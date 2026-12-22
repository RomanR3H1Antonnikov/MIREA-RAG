"""Provision a dedicated application login after migrations in a dedicated database."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import asyncpg
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
# Use the container's existing secret, never a password in argv.
PG_EXEC = ['sh', '-ec', 'export PGPASSWORD="$POSTGRES_PASSWORD"; exec "$@"', 'pg-tool']


def check_secret(value):
    if len(value) < 32 or len(set(value)) < 12 or not value.isascii() or not value.isprintable():
        raise ValueError("Generate a fresh random credential with secrets.token_urlsafe(32)")


async def provision(owner, runtime):
    a, b = map(make_url, (owner, runtime))
    if (a.host, a.port, a.database) != (b.host, b.port, b.database):
        raise ValueError("Database endpoints differ")
    if b.username != 'neuroguide_app' or a.username == b.username or a.password == b.password:
        raise ValueError("Use separate owner and neuroguide_app credentials")
    for value in (a.password, b.password):
        check_secret(value or '')
    conn = await asyncpg.connect(owner.replace('postgresql+asyncpg:', 'postgresql:'))
    try:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(73512645)")
            if not await conn.fetchval("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname='neuroguide_app')"):
                await conn.execute("CREATE ROLE neuroguide_app LOGIN")
            if await conn.fetchval("""
                SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                    OR NOT rolcanlogin OR EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)
                    OR EXISTS (SELECT FROM pg_database WHERE datdba=r.oid)
                    OR EXISTS (SELECT FROM pg_class WHERE relowner=r.oid AND relnamespace='public'::regnamespace)
                FROM pg_roles r WHERE rolname='neuroguide_app'
            """):
                raise RuntimeError("Unexpected privileged application role")
            await conn.execute("SET LOCAL password_encryption='scram-sha-256'")
            await conn.execute("SELECT set_config('app.new_password',$1,true)", b.password)
            await conn.execute("""
                DO $$ BEGIN
                  EXECUTE format('ALTER ROLE neuroguide_app PASSWORD %L',current_setting('app.new_password'));
                  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC, neuroguide_app',current_database());
                  EXECUTE format('GRANT CONNECT ON DATABASE %I TO neuroguide_app',current_database());
                END $$;
                REVOKE CREATE ON SCHEMA public FROM PUBLIC, neuroguide_app;
                GRANT USAGE ON SCHEMA public TO neuroguide_app;
                REVOKE ALL ON documents, chunks, browser_sessions, support_tickets,
                    interactions, knowledge_sources, knowledge_versions, audit_events,
                    alembic_version FROM PUBLIC, neuroguide_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON documents, chunks, browser_sessions,
                    support_tickets, interactions TO neuroguide_app;
                GRANT SELECT, INSERT, UPDATE ON knowledge_sources TO neuroguide_app;
                GRANT SELECT, INSERT ON knowledge_versions, audit_events TO neuroguide_app;
            """)
    finally:
        await conn.close()


def migrate(owner, runtime):
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'],
                   cwd=ROOT, env={**os.environ, 'DATABASE_URL':owner}, check=True)
    asyncio.run(provision(owner, runtime))


def preview_url(config, db):
    base = '@127.0.0.1:55438/' + db
    owner = 'postgresql+asyncpg://neuroguide_preview:' + config['database_password'] + base
    runtime = 'postgresql+asyncpg://neuroguide_app:' + config['app_password'] + base
    migrate(owner, runtime)
    return runtime


if __name__ == '__main__':
    from dotenv import dotenv_values
    from sqlalchemy.engine import URL
    admin = dotenv_values(ROOT / '.env.admin')
    owner = URL.create('postgresql+asyncpg', username=admin.get('POSTGRES_USER','mirea_rag'),
                       password=admin['POSTGRES_PASSWORD'], host='127.0.0.1', port=5432,
                       database=admin.get('POSTGRES_DB','mirea_rag'))
    migrate(owner.render_as_string(hide_password=False), dotenv_values(ROOT / '.env')['DATABASE_URL'])
