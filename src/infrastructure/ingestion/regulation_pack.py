"""Load frozen official document snapshots with explicit edition and applicability."""
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit


def clean_page_text(text):
    # Repeating PDF headers dominate lexical ranks in long regulations.
    # Remove only a leading running header, never a numbered rule preceding it.
    marker = re.search(r'\bстр\.\s*\d+\s*из\s*\d+', text[:1200], re.I)
    if marker and not re.search(r'(?m)^\s*\d{1,2}\.\d{1,2}\.\s', text[:marker.start()]):
        text = text[marker.end():]
    text = re.sub(r'(?<=\w)-\s*\n\s*(?=[а-яё])', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def load_regulation_documents(manifest_path, root=None):
    root = Path(root or Path(__file__).resolve().parents[3]).resolve()
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    sources, seen = [], set()
    scopes = {'university_including_branches_2026_2027', 'university_higher_education_not_college',
        'university_regulation_listed_2026', 'university_amounts_effective_2026_09_01',
        'university_main_text_appendices_excluded_due_amendment', 'university_published_edition_not_certified_latest',
        'moscow_students_spo_and_higher_education', 'amendment_notice_only_no_missing_appendices',
        'dated_2026_announcement_only_not_universal_rule', 'general_federal_guidance_not_mirea_internal_procedure',
        'dated_bank_product_announcement_not_individual_credit_offer'}
    for entry in manifest['documents']:
        url = urlsplit(entry['url'])
        official = url.hostname in {'stavropol.mirea.ru', 'sfr.gov.ru'} or (url.hostname == 't.me' and
            url.path.split('/')[1] in {'priem_mirea', 'rtumirea_official', 'sberbank'})
        if not official or url.scheme != 'https' or url.username or url.password:
            raise ValueError('Unofficial source')
        if entry['id'] in seen:
            raise ValueError('Duplicate document')
        seen.add(entry['id'])
        path = (root / entry['file']).resolve()
        if not path.is_relative_to(root / 'data/verified'):
            raise ValueError('Snapshot path escapes verified directory')
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry['snapshot_sha256']:
            raise ValueError('Snapshot hash mismatch')
        snapshot = json.loads(path.read_text(encoding='utf-8'))
        pages = {p['page']:p['text'] for p in snapshot['pages']}
        if len(pages) != len(snapshot['pages']) or not entry['indexed_pages'] or len(set(entry['indexed_pages'])) != len(entry['indexed_pages']):
            raise ValueError('Invalid page selection')
        evidence = '\n'.join(pages[p] for p in entry['scope_evidence_pages'])
        if entry['scope_evidence'] not in evidence:
            raise ValueError('Applicability evidence missing')
        if entry.get('scope') not in scopes or entry['review_status'] not in {
                'edition_and_applicability_checked_not_institutionally_approved',
                'source_text_matched_not_institutionally_approved'}:
            raise ValueError('Unverified applicability or approval claim')
        checked = date.fromisoformat(entry['checked_date'])
        if entry.get('edition_date') and date.fromisoformat(entry['edition_date']) > checked:
            raise ValueError('Future edition cannot be verified')
        if not entry.get('edition_date') and url.hostname != 'sfr.gov.ru':
            raise ValueError('Undated university document')
        parts = []
        for number in entry['indexed_pages']:
            text = pages[number]
            if number == 1 and len(pages) > 2 and not re.search(r'(?m)^\s*1\.\s', text):
                continue  # Preserve the cover as evidence, not a searchable answer fragment.
            text = clean_page_text(text)
            parts.append(f"Страница {number}. {text}")
        content = (f"Документ: {entry['title']}. Редакция: {entry.get('edition_date') or 'дата не указана'}. Сверка текста: {entry['checked_date']}. "
            f"Область применения: {entry['scope']}. Ограничения: {entry['limitations']}\n\n" + '\n\n'.join(parts))
        sources.append({**entry, 'content':content})
    return sources


async def publish_new_regulations(repository, sources, embedder=None):
    """Seed new sources, preserving editorial changes and deliberate withdrawals."""
    from src.infrastructure.ingestion.document_id import stable_document_id
    counts = {'published':0, 'unchanged':0, 'needs_editor_review':0}
    for source in sources:
        sid = stable_document_id(source['url'])
        try:
            existing = await repository.source(sid)
        except LookupError:
            existing = None
        if existing is not None:
            if existing['draft'] == source['content'] and existing['published_revision'] == existing['revision']:
                counts['unchanged'] += 1
            else:
                counts['needs_editor_review'] += 1
            continue
        saved = await repository.save_source({'url':source['url'], 'title':source['title'][:240],
            'topic':'Документы университета', 'content':source['content']}, 'source-text-review')
        await repository.publish(saved['id'], saved['revision'], 'source-text-review', embedder)
        counts['published'] += 1
    return counts
