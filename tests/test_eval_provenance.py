import json
from types import SimpleNamespace

from scripts.audit_sources import inventory
from src.infrastructure.eval.provenance import evaluation_metadata


def test_metadata_does_not_include_credentials_or_question_text(tmp_path):
    dataset = tmp_path / 'eval.csv'
    dataset.write_text('question,answer\nprivate question,reference\n', encoding='utf-8')
    settings = SimpleNamespace(mode='local', api_key='never-serialize-this')
    llm = SimpleNamespace(_model='test-local-model', _api_key='never-serialize-this')
    metadata = evaluation_metadata(dataset, settings, llm, SimpleNamespace(_model_name='test-embedder'))
    serialized = json.dumps(metadata)
    assert 'never-serialize-this' not in serialized
    assert 'private question' not in serialized
    assert metadata['independence_verified'] is False
    assert len(metadata['dataset_sha256']) == 64


def test_source_inventory_never_certifies_archive_as_current(tmp_path):
    raw = tmp_path / 'data/raw_html'; raw.mkdir(parents=True)
    (tmp_path / 'data/external').mkdir()
    (raw / 'manifest.json').write_text(json.dumps([{'name': 'test', 'source_url': 'https://mirea.ru/test', 'wayback_timestamp': '20250101000000'}]), encoding='utf-8')
    report = inventory(tmp_path)
    assert report['reviewed_count'] == 0
    assert report['sources'][0]['review_status'] == 'not_reviewed'
    assert report['sources'][0]['archived_at'] == ['20250101000000']
