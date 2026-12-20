"""Disposable text extractor. stdin/stdout are private pipes, never server logs."""
import base64
import json
import sys


def main():
    try:
        from src.infrastructure.documents.limits import constrain_parser
        constrain_parser()
    except Exception:
        sys.stdout.buffer.write(json.dumps({'ok': False, 'code': 'isolation_unavailable',
            'message': 'Изоляция чтения файлов недоступна. Пока используйте вставку текста.'}, ensure_ascii=False).encode('utf-8'))
        return
    from src.infrastructure.documents.extraction import extract_file, FileRejected
    try:
        payload = json.loads(sys.stdin.buffer.read(3 * 1024 * 1024))
        result = extract_file(payload['filename'], base64.b64decode(payload['data'], validate=True))
        response = {'ok': True, 'result': result}
    except FileRejected as exc:
        response = {'ok': False, 'code': exc.code, 'message': str(exc)}
    except Exception:
        response = {'ok': False, 'code': 'invalid_file', 'message': 'Не удалось прочитать файл.'}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode('utf-8'))


if __name__ == '__main__': main()
