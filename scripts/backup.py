"""Bounded local DB backup via Docker Compose. Copy backups offsite separately."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from scripts.db_access import PG_EXEC



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default='.backups')
    parser.add_argument('--keep', type=int, default=7)
    args = parser.parse_args()
    if args.keep < 1:
        raise ValueError('--keep must be positive')
    directory = Path(args.directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    target = directory / ('neuroguide-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '.dump')
    partial = target.with_suffix('.partial')
    try:
        with partial.open('xb') as output:
            partial.chmod(0o600)
            subprocess.run(['docker', 'compose', '--env-file', '.env.admin', 'exec', '-T', 'postgres', *PG_EXEC,
                'sh', '-ec', 'exec pg_dump -Fc --no-acl -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
                stdout=output, check=True)
        partial.replace(target)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    files = sorted(directory.glob('neuroguide-*.dump'), key=lambda f: f.stat().st_mtime, reverse=True)
    for path in files[args.keep:]:
        if path.resolve().parent == directory and path.is_file() and not path.is_symlink():
            path.unlink()
    print(f'Backup saved: {target.name}; retained at most {args.keep}. Offsite copy is not configured by this script.')


if __name__ == '__main__':
    main()
