"""Local UI + operations preview. No model downloads or external LLM calls."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess


def prepare_config(directory):
    from scripts.db_access import check_secret
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / 'preview.json'
    config = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    names = ('database_password', 'app_password', 'admin_token', 'editor_token')
    for name in names:
        if name not in config:
            config[name] = secrets.token_urlsafe(32)
        check_secret(config[name])
    if len({config[k] for k in names}) != len(names):
        raise ValueError("Preview credentials must be distinct")
    import tempfile
    with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as handle:
        json.dump(config, handle)
    os.replace(handle.name, path)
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
    from scripts.db_access import preview_url
    env.pop('PREVIEW_DB_PASSWORD')
    env['DATABASE_URL'] = preview_url(config, 'neuroguide_preview')
    del config
    # Set environment before importing the app/settings modules.
    os.environ.update(env)
    os.chdir(root)
    import uvicorn
    print(f'Local preview: http://127.0.0.1:{args.port}/ (generation disabled)', flush=True)
    print('Staff keys are in .local/preview.json; never commit or share that file.', flush=True)
    uvicorn.run('src.presentation.web_api.app:app', host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
