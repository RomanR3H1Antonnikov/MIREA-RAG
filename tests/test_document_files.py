import asyncio
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape

import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from src.infrastructure.documents.extraction import extract_file, FileRejected, MAX_FILE_BYTES
from src.infrastructure.documents.reader import read_file


def docx(text='Заявление нужно принести в учебный офис.', extra=None):
    output = BytesIO()
    entries = {'[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        'word/document.xml': '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + escape(text) + '</w:t></w:r></w:p></w:body></w:document>'}
    entries.update(extra or {})
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for name, value in entries.items(): archive.writestr(name, value)
    return output.getvalue()


def pdf(with_text=True):
    writer = PdfWriter(); page = writer.add_blank_page(width=595, height=842)
    if with_text:
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
        content = DecodedStreamObject(); content.set_data(b'BT /F1 12 Tf 40 790 Td (Test notice: bring enrollment documents to the office.) Tj ET')
        page[NameObject('/Contents')] = writer._add_object(content)
    output = BytesIO(); writer.write(output); return output.getvalue()


def test_real_text_pdf_and_docx_extract_without_executing_content():
    assert 'bring enrollment documents' in extract_file('notice.pdf', pdf())['text']
    assert 'учебный офис' in extract_file('notice.docx', docx())['text']
    assert extract_file('notice.pdf', pdf())['pages'] == 1


def test_scanned_or_empty_pdf_is_not_invented_as_readable_text():
    with pytest.raises(FileRejected) as caught: extract_file('scan.pdf', pdf(False))
    assert caught.value.code == 'no_text'


@pytest.mark.parametrize('filename,content', [('program.exe', b'MZprogram'), ('renamed.txt', b'MZprogram'),
    ('broken.pdf', b'not a PDF'), ('broken.docx', b'not a zip'), ('huge.txt', b'x' * (MAX_FILE_BYTES + 1)),
    ('macro.docx', docx(extra={'word/vbaProject.bin': b'macro'})),
    ('traversal.docx', docx(extra={'../escape.txt': b'bad'})),
    ('entity.docx', docx(extra={'word/document.xml': '<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///private">]><x>&secret;</x>'}))])
def test_dangerous_broken_oversized_formats_are_rejected(filename, content):
    with pytest.raises(FileRejected): extract_file(filename, content)


def test_html_email_preserves_target_link_and_does_not_trust_forged_auth_headers():
    eml = b'From: University <help@evil.example>\r\nSubject: Account verification\r\nAuthentication-Results: fake; dkim=pass\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<p>Confirm your account.</p><a href="https://evil.example/login">https://www.mirea.ru/</a><script>run()</script>'
    result = extract_file('mail.eml', eml)
    assert result['sender'] == 'help@evil.example'
    assert result['links'][0]['url'] == 'https://evil.example/login'
    assert result['links'][0]['label'] == 'https://www.mirea.ru/'
    assert 'run()' not in result['text']
    assert any('SPF/DKIM' in w for w in result['warnings'])


def test_docx_zip_bomb_is_rejected_before_xml_parsing():
    with pytest.raises(FileRejected) as caught: extract_file('bomb.docx', docx('x' * 1000000))
    assert caught.value.code == 'archive_limit'


def test_active_pdf_is_rejected():
    writer = PdfWriter(); writer.add_blank_page(width=595, height=842)
    writer._root_object[NameObject('/OpenAction')] = DictionaryObject({NameObject('/S'): NameObject('/JavaScript')})
    output = BytesIO(); writer.write(output)
    with pytest.raises(FileRejected) as caught: extract_file('active.pdf', output.getvalue())
    assert caught.value.code == 'active_content'


def test_encrypted_pdf_is_rejected_without_requesting_password():
    writer = PdfWriter(); writer.add_blank_page(width=595, height=842); writer.encrypt('test-only-password')
    output = BytesIO(); writer.write(output)
    with pytest.raises(FileRejected) as caught: extract_file('locked.pdf', output.getvalue())
    assert caught.value.code == 'encrypted'


def test_too_many_pdf_pages_are_rejected():
    writer = PdfWriter()
    for _ in range(31): writer.add_blank_page(width=595, height=842)
    output = BytesIO(); writer.write(output)
    with pytest.raises(FileRejected) as caught: extract_file('long.pdf', output.getvalue())
    assert caught.value.code == 'page_limit'


@pytest.mark.asyncio
async def test_worker_reads_in_memory_and_returns_bounded_result():
    result = await read_file('notice.txt', 'Нужно принести заявление в учебный офис.'.encode())
    assert result['format'] == 'txt'
    assert 'учебный офис' in result['text']


@pytest.mark.asyncio
async def test_worker_timeout_kills_and_reaps_parser(monkeypatch):
    import src.infrastructure.documents.reader as reader
    class Process:
        returncode = None
        killed = False
        reaped = False
        async def communicate(self, value): await asyncio.sleep(10)
        def kill(self): self.killed = True; self.returncode = -9
        async def wait(self): self.reaped = True
    process = Process()
    async def spawn(*args, **kwargs):
        assert 'OPENAI_API_KEY' not in kwargs['env']
        assert 'DATABASE_URL' not in kwargs['env']
        return process
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', spawn)
    with pytest.raises(FileRejected) as caught: await reader.read_file('test.txt', b'test content long enough', timeout=.01)
    assert caught.value.code == 'parser_timeout'
    assert process.killed and process.reaped
