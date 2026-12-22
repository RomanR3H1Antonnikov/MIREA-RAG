"""Check effective application privileges and exercise CRUD in a rolled-back transaction."""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.infrastructure.storage.postgres.product_repository import ProductRepository
from src.infrastructure.storage.postgres.session import engine


async def verify_access():
    async with engine.connect() as conn:
        transaction = await conn.begin()
        try:
            ok = await conn.scalar(text("""
                SELECT current_user = 'neuroguide_app'
                AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
                AND NOT has_schema_privilege('public','CREATE')
                AND NOT has_database_privilege(current_database(),'CREATE,TEMP')
                AND NOT has_table_privilege('alembic_version','INSERT,UPDATE,DELETE')
                AND NOT has_table_privilege('audit_events','UPDATE,DELETE,TRUNCATE')
                AND NOT has_table_privilege('knowledge_versions','UPDATE,DELETE,TRUNCATE')
                AND NOT has_table_privilege('documents','TRUNCATE')
                FROM pg_roles WHERE rolname=current_user
            """))
            if not ok:
                raise RuntimeError("Unexpected application privileges")
            factory = async_sessionmaker(conn, expire_on_commit=False, join_transaction_mode="create_savepoint")

            @asynccontextmanager
            async def sessions():
                async with factory.begin() as session:
                    yield session

            repo = ProductRepository(sessions)
            marker = uuid4().hex
            row = await repo.save_source(dict(title="Example", topic="Check",
                url="https://example.invalid/" + marker, content="Проверка прав приложения"), "admin")
            await repo.publish(row["id"], 1, "admin", None)
            await repo.withdraw(row["id"], 1, "admin")
            await repo.new_session(marker)
            await repo.set_consent(marker, True)
            await repo.ticket(marker, "Test")
            await repo.interaction(marker, marker, "ok", 1, [])
            await repo.feedback(marker, marker, True)
        finally:
            await transaction.rollback()
    await engine.dispose()
    print("Application permissions OK. Test writes rolled back.")


if __name__ == "__main__":
    asyncio.run(verify_access())
