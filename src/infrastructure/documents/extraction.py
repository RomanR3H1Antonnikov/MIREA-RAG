from __future__ import annotations

from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from io import BytesIO
from pathlib import PurePosixPath
import re
from zipfile import BadZipFile, ZipFile

from bs4 import BeautifulSoup
from defusedxml import ElementTree
from pypdf import PdfReader

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 60000
MAX_PAGES = 30
SUPPORTED = {'.txt', '.eml', '.pdf', '.docx'}


class FileRejected(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def checked_text(text):
    text = text.replace('\x00', '').strip()
    if len(text) > MAX_TEXT_CHARS:
        raise FileRejected('text_too_long', 'В файле слишком много текста. Отправьте отдельный документ или фрагмент до 60 000 символов.')
    if len(text) < 10:
        raise FileRejected('no_text', 'Не удалось прочитать текст. Если это скан или фотография, сначала распознайте текст: OCR пока не подключён.')
    return text


def _plain(data):
    if data.startswith((b'MZ', b'PK\x03\x04', b'%PDF')):
        raise FileRejected('format_mismatch', 'Содержимое не соответствует текстовому файлу.')
    try:
        text = data.decode('utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
    except UnicodeError:
        try: text = data.decode('cp1251')
        except UnicodeError:
            raise FileRejected('encoding', 'Сохраните текст в кодировке UTF-8.')
    if sum(ord(c) < 32 and c not in '\t\n\r' for c in text) > max(2, len(text) // 100):
        raise FileRejected('binary_file', 'Файл содержит двоичные данные вместо текста.')
    return text


def _docx(data, result):
    ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    rid = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if len({entry.filename for entry in entries}) != len(entries):
            raise FileRejected('unsafe_archive', 'В DOCX есть неоднозначные повторяющиеся части.')
        if len(entries) > 1000 or sum(i.file_size for i in entries) > 12 * 1024 * 1024:
            raise FileRejected('archive_limit', 'DOCX превышает допустимый объём распакованных данных.')
        for item in entries:
            path = PurePosixPath(item.filename.replace('\\', '/'))
            if path.is_absolute() or '..' in path.parts or item.flag_bits & 1:
                raise FileRejected('unsafe_archive', 'Зашифрованные или некорректные DOCX не поддерживаются.')
            if item.file_size > 4 * 1024 * 1024 or item.file_size > max(1, item.compress_size) * 200:
                raise FileRejected('archive_limit', 'Превышен предел размера или сжатия DOCX.')
            if 'vbaproject' in item.filename.lower() or item.filename.lower().startswith('word/embeddings/'):
                raise FileRejected('active_content', 'Файлы с макросами или встроенными объектами не принимаются.')
        if 'word/document.xml' not in archive.namelist() or '[Content_Types].xml' not in archive.namelist():
            raise FileRejected('invalid_docx', 'В DOCX не найден основной документ.')
        types = ElementTree.fromstring(archive.read('[Content_Types].xml'), forbid_dtd=True)
        if not any(n.get('PartName') == '/word/document.xml' and n.get('ContentType') ==
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml' for n in types):
            raise FileRejected('invalid_docx', 'Файл не является обычным DOCX без макросов.')
        doc = ElementTree.fromstring(archive.read('word/document.xml'), forbid_dtd=True)
        rels = {}
        if 'word/_rels/document.xml.rels' in archive.namelist():
            root = ElementTree.fromstring(archive.read('word/_rels/document.xml.rels'), forbid_dtd=True)
            for rel in root:
                if rel.get('TargetMode') == 'External':
                    target = rel.get('Target', '')
                    kind = rel.get('Type', '')
                    if not kind.endswith('/hyperlink'):
                        raise FileRejected('active_content', 'DOCX со внешними объектами или шаблонами не принимается.')
                    rels[rel.get('Id')] = target
        for link in doc.iter(ns + 'hyperlink'):
            target = rels.get(link.get(rid))
            if target:
                result['links'].append({'url': target[:2000], 'label': ''.join(n.text or '' for n in link.iter(ns + 't'))[:300]})
        return '\n'.join(''.join(n.text or '' for n in paragraph.iter(ns + 't')) for paragraph in doc.iter(ns + 'p'))


def _pdf(data, result):
    if not data.lstrip().startswith(b'%PDF-'):
        raise FileRejected('format_mismatch', 'Содержимое не соответствует PDF.')
    reader = PdfReader(BytesIO(data), strict=True)
    if reader.is_encrypted:
        raise FileRejected('encrypted', 'PDF защищён паролем. Отправьте незашифрованную копию без личных данных.')
    if len(reader.pages) > MAX_PAGES:
        raise FileRejected('page_limit', 'Для одного разбора поддерживается до 30 страниц PDF.')
    root = reader.trailer['/Root']
    names = root.get('/Names', {})
    if hasattr(names, 'get_object'): names = names.get_object()
    if root.get('/OpenAction') or root.get('/AA') or '/JavaScript' in names or '/EmbeddedFiles' in names:
        raise FileRejected('active_content', 'PDF с активными действиями не принимается.')
    texts = []
    for page in reader.pages:
        annotations = page.get('/Annots', [])
        if len(annotations) > 200:
            raise FileRejected('annotation_limit', 'Слишком много интерактивных элементов PDF.')
        for ref in annotations:
            annotation = ref.get_object()
            action = annotation.get('/A')
            if hasattr(action, 'get_object'): action = action.get_object()
            if annotation.get('/AA') or action and action.get('/S') not in {'/URI', '/GoTo'}:
                raise FileRejected('active_content', 'PDF с активными действиями не принимается.')
            if action and action.get('/URI'):
                result['links'].append({'url': str(action['/URI'])[:2000], 'label': ''})
        texts.append(page.extract_text() or '')
        if sum(map(len, texts)) > MAX_TEXT_CHARS:
            raise FileRejected('text_too_long', 'В PDF слишком много текста. Отправьте отдельные страницы.')
    result['pages'] = len(reader.pages)
    result['warnings'].append('Электронные подписи и печати не проверялись.')
    return '\n\n'.join(texts)


def _eml(data, result):
    mail = BytesParser(policy=policy.default).parsebytes(data)
    result['subject'] = str(mail.get('Subject', ''))[:300]
    result['sender'] = parseaddr(str(mail.get('From', '')))[1][:320]
    result['warnings'].append('Заголовки письма, включая SPF/DKIM/Authentication-Results, не удостоверяют отправителя без независимой проверки.')
    if len(mail.get_all('From', [])) > 1:
        result['warnings'].append('В письме несколько заголовков From.')
    texts, parts = [], list(mail.walk())
    if len(parts) > 50:
        raise FileRejected('mime_limit', 'Слишком сложная структура письма.')
    for part in parts:
        if part.get_content_disposition() == 'attachment' or part.get_filename():
            result['warnings'].append('Вложения внутри письма не открывались и не проверялись.')
            continue
        if part.get_content_type() not in {'text/plain', 'text/html'}:
            continue
        content = part.get_content()
        if not isinstance(content, str):
            continue
        if part.get_content_type() == 'text/html':
            soup = BeautifulSoup(content, 'html.parser')
            for tag in soup(['script', 'style', 'iframe']): tag.decompose()
            for a in soup.find_all('a', href=True):
                result['links'].append({'url': str(a['href'])[:2000], 'label': a.get_text(' ', strip=True)[:300]})
            content = soup.get_text('\n', strip=True)
        texts.append(content)
    return '\n\n'.join(texts)


def extract_file(filename, data):
    filename = filename.replace('\\', '/').rsplit('/', 1)[-1]
    if not filename or len(filename) > 200 or any(ord(c) < 32 for c in filename):
        raise FileRejected('filename', 'Некорректное имя файла.')
    if len(data) > MAX_FILE_BYTES:
        raise FileRejected('file_too_large', 'Максимальный размер файла — 2 МБ.')
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise FileRejected('unsupported', 'Поддерживаются PDF с текстом, DOCX, EML и TXT. Изображения и сканы пока не распознаются.')
    result = {'filename': filename, 'format': suffix[1:], 'pages': None, 'sender': '', 'subject': '', 'links': [], 'warnings': []}
    try:
        text = {'.txt': lambda: _plain(data), '.eml': lambda: _eml(data, result),
                '.pdf': lambda: _pdf(data, result), '.docx': lambda: _docx(data, result)}[suffix]()
    except FileRejected:
        raise
    except Exception:
        raise FileRejected('invalid_file', 'Файл повреждён или его структура не поддерживается.') from None
    result['text'] = checked_text(text)
    if len(result['links']) > 200:
        raise FileRejected('link_limit', 'Слишком много ссылок для одного разбора.')
    result['warnings'] = list(dict.fromkeys(result['warnings']))
    return result
