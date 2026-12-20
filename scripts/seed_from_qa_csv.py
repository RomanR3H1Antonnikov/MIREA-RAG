"""Загрузка CSV. Пример запуска через python -m scripts.seed_from_qa_csv --csv data/external/qa_delta_v7.csv."""

from __future__ import annotations

import argparse
import asyncio

from src.application.use_cases import IngestDocumentUseCase
from src.infrastructure.chunking.chunker_selector import ChunkerSelector
from src.infrastructure.embeddings.qwen_local_embedder import QwenLocalEmbedder
from src.infrastructure.ingestion.qa_csv_source import load_documents_from_qa_csv
from src.infrastructure.storage.postgres.document_repository import PostgresDocumentRepository
from src.infrastructure.storage.postgres.fulltext_repository import PostgresFullTextRepository
from src.infrastructure.storage.postgres.session import get_session
from src.infrastructure.storage.postgres.vector_repository import PostgresVectorRepository


async def seed(csv_path: str, mode: str = "merge") -> None:
    documents = load_documents_from_qa_csv(csv_path)
    print(f"Загружено документов из CSV: {len(documents)}")

    async with get_session() as session:
        document_store = PostgresDocumentRepository(session)
        fulltext_store = PostgresFullTextRepository(session)
        vector_store = PostgresVectorRepository(session)
        # Первый вызов embed() качает веса Qwen3-Embedding-0.6B с Hugging
        # Face (~600 МБ) и держит их в памяти — на первом прогоне ждать
        # дольше, чем на последующих.
        embedder = QwenLocalEmbedder()
        use_case = IngestDocumentUseCase(
            chunker=ChunkerSelector(),
            document_store=document_store,
            fulltext_store=fulltext_store,
            vector_store=vector_store,
            embedder=embedder,
        )

        total_chunks = 0
        for document in documents:
            chunks = await use_case.execute(document, mode=mode)
            total_chunks += len(chunks)

        print(f"Проиндексировано чанков: {total_chunks}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", required=True, help="Путь к CSV (question,answer,source_url,topic)")
    parser.add_argument("--mode", choices=["merge", "replace"], default="merge", help="Delta: merge; полный снимок: replace")
    args = parser.parse_args()

    asyncio.run(seed(args.csv, args.mode))
