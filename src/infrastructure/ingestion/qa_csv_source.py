from __future__ import annotations

import csv
from pathlib import Path
from urllib.parse import urlsplit

from src.domain.entities import Document, DocumentType
from src.infrastructure.ingestion.document_id import stable_document_id


def load_documents_from_qa_csv(csv_path: str | Path) -> list[Document]:
    """Группирует уникальные ответы по URL для рекурсивного разбиения."""
    rows = _read_rows(csv_path)

    answers_by_source: dict[str, list[str]] = {}
    order: list[str] = []
    for row in rows:
        source_url = (row.get("source_url") or "").strip()
        answer = (row.get("answer") or "").strip()
        if not source_url or not answer:
            continue
        if source_url not in answers_by_source:
            answers_by_source[source_url] = []
            order.append(source_url)
        if answer not in answers_by_source[source_url]:
            answers_by_source[source_url].append(answer)

    return [
        Document(
            id=stable_document_id(source_url),
            source_url=source_url,
            doc_type=DocumentType.UNSTRUCTURED_PDF,
            raw_text="\n\n".join(answers_by_source[source_url]),
        )
        for source_url in order
    ]


def _read_rows(csv_path: str | Path) -> list[dict[str, str]]:
    with Path(csv_path).open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, strict=True)
        if not reader.fieldnames or not {"question", "answer", "source_url"}.issubset(reader.fieldnames):
            raise ValueError("CSV: обязательны question, answer, source_url")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("CSV: повторяющиеся заголовки")
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV строка {reader.line_num}: неверное число колонок")
            url = row["source_url"].strip()
            if url:
                parsed = urlsplit(url)
                if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError(f"CSV строка {reader.line_num}: недопустимый source_url")
            rows.append(row)
        return rows
