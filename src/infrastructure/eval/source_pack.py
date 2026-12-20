"""Fail-closed admission of evidence excerpts for evaluation, not editorial approval."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit


def load_source_pack(path):
    rows = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(rows, list) or not rows:
        raise ValueError('Empty or invalid source pack')
    ids = set()
    for row in rows:
        if row['id'] in ids:
            raise ValueError('Duplicate source ID')
        ids.add(row['id'])
        url = urlsplit(row['url'])
        primary = url.hostname == 'sfr.gov.ru' or (
            url.hostname == 't.me' and url.path.startswith('/rtumirea_official/'))
        if url.scheme != 'https' or url.username or url.password or not primary:
            raise ValueError('Unapproved primary source URL')
        if not row.get('evidence') or hashlib.sha256(row['evidence'].encode()).hexdigest() != row['evidence_sha256']:
            raise ValueError('Evidence hash mismatch')
        if row['evidence'] not in row['text']:
            raise ValueError('Corpus differs from evidence')
        if row['scope'] == 'historical_statement_only_not_current_rule':
            if not row.get('published_at') or row['published_at'][:10] not in row['text'] or 'АРХИВНОЕ' not in row['text']:
                raise ValueError('Historical source must retain date and limitation')
        elif row['scope'] != 'general_federal_guidance_not_mirea_internal_procedure':
            raise ValueError('Unverified applicability scope')
        if row['review_status'] != 'source_text_matched_not_institutionally_approved':
            raise ValueError('Do not promote text matching to institutional approval')
    return rows
