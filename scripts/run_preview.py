"""Local UI + operations preview. No model downloads or external LLM calls."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys


def prepare_config(directory):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'preview.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf-8'))
    config = {name: secrets.token_urlsafe(32) for name in ('database_password', 'admin_token', 'editor_token')}
    with path.open('x', encoding='utf-8') as handle:
        json.dump(config, handle)
    try: path.chmod(0o600)
    except OSError: pass
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--stop', action='store_true', help='Stop only the preview database; keep its volume')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Use an unprivileged port between 1024 and 65535')
    root = Path(__file__).resolve().parents[1]
    directory = root / '.local'
    config = prepare_config(directory)
    env = {**os.environ, 'PREVIEW_DB_PASSWORD': config['database_password'],
        'DATABASE_URL': 'postgresql+asyncpg://neuroguide_preview:' + config['database_password'] + '@127.0.0.1:55438/neuroguide_preview',
        'EMBEDDING_DIM': '1024', 'NEUROGUIDE_MODE': 'offline', 'NEUROGUIDE_SECURE_COOKIES': 'false',
        'NEUROGUIDE_ADMIN_TOKEN': config['admin_token'], 'NEUROGUIDE_EDITOR_TOKEN': config['editor_token']}
    compose = [
        'docker', 'compose', '--project-name', 'neuroguide-preview',
        '-f', str(root / 'deploy/compose.preview.yml'),
    ]
    action = ['stop'] if args.stop else ['up', '-d', '--wait', '--wait-timeout', '60']
    subprocess.run([*compose, *action], cwd=root, env=env, check=True)
    if args.stop:
        return
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], cwd=root, env=env, check=True)
    (directory / 'preview-access.txt').write_text(
        f'Local preview: http://127.0.0.1:{args.port}/\nStaff page: http://127.0.0.1:{args.port}/admin.html\n'
        + 'Admin key: ' + config['admin_token'] + '\nEditor key: ' + config['editor_token'] + '\n', encoding='utf-8')
    # Set environment before importing the app/settings modules.
    os.environ.update(env)
    os.chdir(root)
    import uvicorn
    print(f'Local preview: http://127.0.0.1:{args.port}/ (generation disabled)', flush=True)
    print('Staff keys are in .local/preview-access.txt; never commit or share that file.', flush=True)
    uvicorn.run('src.presentation.web_api.app:app', host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
