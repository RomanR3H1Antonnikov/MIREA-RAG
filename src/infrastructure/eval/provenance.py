"""Reproducible evaluation provenance; contains no credentials or question texts."""
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess

from sqlalchemy import select
from src.infrastructure.storage.postgres.models import DocumentModel
from src.infrastructure.storage.postgres.product_models import SourceRecord


def digest(value):
    return hashlib.sha256(value).hexdigest()


async def knowledge_snapshot(sessions):
    async with sessions() as db:
        docs = (await db.scalars(select(DocumentModel).order_by(DocumentModel.id))).all()
        records = []
        for doc in docs:
            source = await db.get(SourceRecord, doc.id)
            records.append({'id': doc.id, 'url': doc.source_url, 'content_sha256': digest(doc.raw_text.encode()),
                            'published_revision': source.published_revision if source else None})
    return {'sha256': digest(json.dumps(records, ensure_ascii=False, sort_keys=True).encode()), 'documents': records}


def evaluation_metadata(csv_path, settings, llm, embedder, role='development'):
    try:
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(['git', 'status', '--porcelain', '--', 'src', 'scripts'], text=True).strip())
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = None, None
    versions = {}
    for package in ('mirea-rag', 'sqlalchemy', 'httpx', 'sentence-transformers'):
        try: versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError: pass
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'git_commit': commit,
        'working_tree_modified': dirty, 'dataset_sha256': digest(Path(csv_path).read_bytes()),
        'dataset_role': role, 'independence_verified': False,
        'mode': settings.mode, 'generation_model': getattr(llm, '_model', None),
        'judge_model': getattr(llm, '_model', None), 'embedding_model': getattr(embedder, '_model_name', None),
        'packages': versions,
        'limitations': ['LLM-judge scores are not independent human ratings.',
                        'Dataset role is declared, not proof of independence.']}
