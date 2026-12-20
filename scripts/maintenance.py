"""Expire browser sessions, support tickets and request analytics. Does not load ML weights."""
import asyncio
from src.infrastructure.storage.postgres.product_repository import ProductRepository
from src.presentation.web_api.settings import WebSettings


async def main():
    await ProductRepository(retention_days=WebSettings().retention_days).purge()
    print('Retention cleanup completed')


if __name__ == '__main__':
    asyncio.run(main())
