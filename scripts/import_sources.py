"""Import reviewed candidate texts into drafts, never publish automatically."""
import argparse
import asyncio
from src.infrastructure.ingestion.qa_csv_source import load_documents_from_qa_csv
from src.infrastructure.storage.postgres.product_repository import ProductRepository


async def run(path, topic):
    documents = load_documents_from_qa_csv(path)  # Validate the entire file first.
    repository = ProductRepository()
    known, offset = set(), 0
    while True:
        batch = await repository.sources(offset, 100)
        known.update(s['id'] for s in batch)
        if len(batch) < 100:
            break
        offset += 100
    created = skipped = 0
    for doc in documents:
        if doc.id in known:
            skipped += 1
            continue
        await repository.save_source({'url': doc.source_url, 'title': doc.source_url[:240],
            'topic': topic, 'content': doc.raw_text, 'expires_at': None}, 'import')
        created += 1
    print(f'Created drafts: {created}; existing sources skipped: {skipped}. Review and publish in /admin.html.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', required=True)
    parser.add_argument('--topic', required=True, choices=['Общежитие', 'Стипендии', 'Оплата', 'Документы'])
    args = parser.parse_args()
    asyncio.run(run(args.csv, args.topic))
