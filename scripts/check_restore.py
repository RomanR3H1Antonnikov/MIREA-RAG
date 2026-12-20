"""Restore drill for the disposable local integration-test container only."""
import os
from pathlib import Path
import subprocess
from uuid import uuid4


def main():
    if 'neuroguide_test' not in os.environ.get('TEST_DATABASE_URL', ''):
        raise ValueError('Configure the disposable TEST_DATABASE_URL first')
    container, user, database = 'neuroguide-integration-test', 'neuroguide_test', 'neuroguide_test'
    restored = 'neuroguide_test_restore_' + uuid4().hex[:10]
    target = Path('.test-artifacts/restore-drill.dump').resolve()
    target.parent.mkdir(exist_ok=True)
    with target.open('wb') as output:
        subprocess.run(['docker', 'exec', container, 'pg_dump', '-U', user, '-d', database, '-Fc'], stdout=output, check=True)
    subprocess.run(['docker', 'exec', container, 'createdb', '-U', user, restored], check=True)
    try:
        with target.open('rb') as backup:
            subprocess.run(['docker', 'exec', '-i', container, 'pg_restore', '-U', user, '-d', restored,
                            '--no-owner', '--exit-on-error'], stdin=backup, check=True)
        query = 'SELECT (SELECT count(*) FROM knowledge_sources), (SELECT count(*) FROM support_tickets), (SELECT version_num FROM alembic_version)'
        def snapshot(db):
            return subprocess.check_output(['docker', 'exec', container, 'psql', '-U', user, '-d', db, '-tAc', query], text=True).strip()
        original, copy = snapshot(database), snapshot(restored)
        assert original == copy, (original, copy)
        print('Restore drill passed: source/ticket counts and migration revision match:', copy)
    finally:
        subprocess.run(['docker', 'exec', container, 'dropdb', '-U', user, restored], check=True)


if __name__ == '__main__':
    main()
