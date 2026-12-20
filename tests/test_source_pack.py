import copy
import json
from pathlib import Path
import pytest
from src.infrastructure.eval.source_pack import load_source_pack

PACK = Path(__file__).resolve().parents[1] / 'data/verified/primary_excerpt_corpus_2026-11-30.json'


def test_primary_source_pack_is_dated_and_does_not_claim_institutional_approval():
    assert len(load_source_pack(PACK)) == 4


@pytest.mark.parametrize('corruption', ['text', 'date', 'scope', 'domain', 'approval'])
def test_tampered_evidence_or_falsely_current_source_is_rejected(tmp_path, corruption):
    rows = copy.deepcopy(json.loads(PACK.read_text(encoding='utf-8')))
    if corruption == 'text': rows[0]['evidence'] += ' Всё гарантировано.'
    if corruption == 'date': rows[0]['published_at'] = None
    if corruption == 'scope': rows[0]['scope'] = 'current_mirea_rule'
    if corruption == 'domain': rows[0]['url'] = 'https://t.me/other_channel/9349'
    if corruption == 'approval': rows[0]['review_status'] = 'institutionally_approved'
    path = tmp_path / 'pack.json'; path.write_text(json.dumps(rows), encoding='utf-8')
    with pytest.raises(ValueError): load_source_pack(path)
