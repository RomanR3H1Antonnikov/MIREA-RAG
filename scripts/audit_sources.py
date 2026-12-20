"""Inventory historical source provenance. Does not certify factual correctness."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit


def inventory(root):
    sources = {}
    errors = []
    for path in sorted((root / 'data/external').glob('qa_delta*.csv')):
        with path.open(encoding='utf-8-sig', newline='') as handle:
            reader = csv.DictReader(handle, strict=True)
            for row in reader:
                url = (row.get('source_url') or '').strip()
                parsed = urlsplit(url)
                if None in row or any(value is None for value in row.values()) or parsed.scheme != 'https' or not parsed.hostname:
                    errors.append({'file': str(path.relative_to(root)), 'line': reader.line_num, 'reason': 'invalid_schema_or_url'})
                    continue
                entry = sources.setdefault(url, {'url': url, 'inputs': [], 'archived_at': [], 'review_status': 'not_reviewed'})
                entry['inputs'].append({'file': str(path.relative_to(root)), 'line': reader.line_num,
                    'answer_sha256': hashlib.sha256(row['answer'].encode()).hexdigest()})
    manifest = root / 'data/raw_html/manifest.json'
    if manifest.exists():
        for item in json.loads(manifest.read_text(encoding='utf-8')):
            url = item['source_url']
            entry = sources.setdefault(url, {'url': url, 'inputs': [], 'archived_at': [], 'review_status': 'not_reviewed'})
            entry['archived_at'].append(item.get('wayback_timestamp'))
            entry['inputs'].append({'file': 'data/raw_html/' + item['name'] + '.html', 'kind': 'archived_page'})
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'source_count': len(sources),
        'reviewed_count': 0, 'errors': errors, 'sources': list(sources.values()),
        'limitations': ['HTTPS URLs and archived timestamps are provenance, not factual verification.',
            'No source is marked current/reviewed without comparison against its accessible primary text.',
            'This inventory covers delta CSVs and the HTML manifest, not the unlicensed fallback QA corpus.']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='data/source_inventory.json')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    report = inventory(root)
    target = Path(args.output); target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"Sources: {report['source_count']}; schema errors: {len(report['errors'])}; editorially reviewed: 0")
    if report['errors']:
        raise SystemExit(1)
