import asyncio
import base64
import json
import os
from pathlib import Path
import sys

from src.infrastructure.documents.extraction import MAX_FILE_BYTES, FileRejected


async def read_file(filename, data, timeout=10):
    if len(data) > MAX_FILE_BYTES:
        raise FileRejected('file_too_large', 'Максимальный размер файла — 2 МБ.')
    # The parser receives no API tokens, DB credentials or server configuration.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PYTHONPATH', 'VIRTUAL_ENV', 'LANG', 'LOCALAPPDATA',
    }}
    env['PYTHONIOENCODING'] = 'utf-8'
    root = Path(__file__).resolve().parents[3]
    executable = sys.executable
    if os.name == 'nt' and hasattr(sys, '_base_executable'):
        # Direct interpreter => timeout kills the parser, not just a venv launcher.
        executable = sys._base_executable
        env['PYTHONPATH'] = os.pathsep.join((str(root), str(Path(sys.executable).parent.parent / 'Lib/site-packages')))
    process = await asyncio.create_subprocess_exec(executable, '-m', 'src.infrastructure.documents.worker',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        cwd=root, env=env)
    try:
        payload = json.dumps({'filename': filename, 'data': base64.b64encode(data).decode('ascii')}).encode()
        async with asyncio.timeout(timeout):
            output, _ = await process.communicate(payload)
        if process.returncode or len(output) > 512 * 1024:
            raise FileRejected('parser_failed', 'Не удалось безопасно прочитать файл. Попробуйте TXT или небольшой фрагмент.')
        response = json.loads(output)
        if not response['ok']:
            raise FileRejected(response['code'], response['message'])
        return response['result']
    except TimeoutError:
        raise FileRejected('parser_timeout', 'Чтение файла заняло слишком долго. Попробуйте отдельные страницы или TXT.') from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
