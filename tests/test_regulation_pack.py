import json
from pathlib import Path
import pytest
from src.infrastructure.ingestion.regulation_pack import load_regulation_documents
from src.infrastructure.ingestion.regulation_pack import clean_page_text

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'data/verified/regulation_manifest_2026-11-30.json'


def test_running_headers_are_removed_without_deleting_normative_text():
    assert clean_page_text('РТУ МИРЭА\nПравила приёма\nстр. 7 из 168\n1.14. Предельное количество организаций — 5.') == '1.14. Предельное количество организаций — 5.'
    assert '1.14.' in clean_page_text('1.14. Предельное количество организаций — 5.\nстр. 7 из 168')


def test_public_citation_hides_ingestion_codes_but_preserves_source_text():
    from src.application.source_citations import evidence_excerpt
    assert evidence_excerpt('Документ: Приказ. Область применения: internal_code\n\nСтраница 2. Размер — 2296 рублей.') == 'Страница 2. Размер — 2296 рублей.'
    assert evidence_excerpt('Обычный текст источника.') == 'Обычный текст источника.'


def test_regulation_pack_retains_editions_and_excludes_superseded_appendices():
    docs = load_regulation_documents(MANIFEST)
    pgas = next(d for d in docs if d['id'] == 'pgas-2026')
    assert max(pgas['indexed_pages']) == 36
    assert len(docs) == 20
    assert '2026-05-19' in next(d for d in docs if d['id'] == 'admission-2026')['content']
    assert next(d for d in docs if d['id'] == 'sfr-education')['edition_date'] is None


@pytest.mark.parametrize('kind', ['hash', 'path', 'future', 'scope', 'approval', 'duplicate_page'])
def test_regulation_pack_rejects_forged_provenance(tmp_path, kind):
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    row = manifest['documents'][0]
    if kind == 'hash': row['snapshot_sha256'] = '0' * 64
    if kind == 'path': row['file'] = '../private.env'
    if kind == 'future': row['edition_date'] = '2030-01-01'
    if kind == 'scope': row['scope'] = 'automatically_applies_to_everyone'
    if kind == 'approval': row['review_status'] = 'institutionally_approved'
    if kind == 'duplicate_page': row['indexed_pages'].append(row['indexed_pages'][0])
    path = tmp_path / 'manifest.json'; path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError): load_regulation_documents(path, root=ROOT)


@pytest.mark.asyncio
@pytest.mark.parametrize('existing', [
    {'draft':'Правка сотрудника', 'revision':2, 'published_revision':1},
    {'draft':'Текст пакета', 'revision':1, 'published_revision':None}])
async def test_import_preserves_staff_drafts_and_withdrawals(existing):
    from unittest.mock import AsyncMock
    from src.infrastructure.ingestion.regulation_pack import publish_new_regulations
    repository = AsyncMock(); repository.source.return_value = existing
    counts = await publish_new_regulations(repository, [{'url':'https://example.invalid/test', 'title':'Тест', 'content':'Текст пакета'}])
    assert counts['needs_editor_review'] == 1
    repository.save_source.assert_not_awaited()
    repository.publish.assert_not_awaited()
