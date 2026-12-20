"""Real API + PostgreSQL + browser smoke test. Only a disposable TEST_DATABASE_URL is accepted."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4
import httpx
from playwright.sync_api import sync_playwright


def main():
    database = os.environ.get('TEST_DATABASE_URL', '')
    if 'neuroguide_test' not in database:
        raise ValueError('Use a disposable TEST_DATABASE_URL named neuroguide_test')
    root = Path(__file__).resolve().parents[1]
    output = root / '.test-artifacts'; output.mkdir(exist_ok=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    env = {**os.environ, 'DATABASE_URL': database, 'NEUROGUIDE_MODE': 'offline',
        'NEUROGUIDE_SECURE_COOKIES': 'false', 'NEUROGUIDE_RATE_PER_MINUTE': '120',
        'NEUROGUIDE_ADMIN_TOKEN': 'test-e2e-admin-key', 'NEUROGUIDE_EDITOR_TOKEN': 'test-e2e-editor-key'}
    with (output / 'e2e-server.log').open('w', encoding='utf-8') as log:
        process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'src.presentation.web_api.app:app',
            '--host', '127.0.0.1', '--port', str(port), '--no-access-log'], cwd=root, env=env,
            stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        try:
            base = f'http://127.0.0.1:{port}'
            for _ in range(50):
                try:
                    if httpx.get(base + '/api/health').status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(.2)
            else:
                raise RuntimeError('Local API did not start; see e2e-server.log')
            with sync_playwright() as p:
                browser = p.chromium.launch(channel='msedge', headless=True)
                context = browser.new_context(viewport={'width': 1440, 'height': 1000})
                admin = context.new_page(); errors = []
                admin.on('pageerror', lambda error: errors.append(str(error)))
                admin.goto(base + '/admin.html')
                admin.locator('#access-key').fill('test-e2e-admin-key')
                admin.get_by_role('button', name='Войти', exact=True).click()
                admin.locator('#console').wait_for(state='visible')
                unique = uuid4().hex[:8]
                source_title = 'Тестовый источник smoke-' + unique
                admin.locator('#source-title').fill(source_title)
                admin.locator('#source-url').fill('https://example.test/smoke-' + unique)
                admin.locator('#source-content').fill('Синтетическое правило для проверки: общежитие оформляется по заявлению. Не действующий регламент.')
                admin.get_by_role('button', name='Сохранить черновик', exact=True).click()
                admin.locator('#editor-title').filter(has_text='версия 1').wait_for()
                admin.locator('#publish').click()
                admin.locator('#source-list button').filter(has_text=source_title).get_by_text('опубликована v1', exact=False).wait_for()
                admin.locator('#source-content').fill('Новая синтетическая редакция: документы принимаются в учебном офисе. Не действующий регламент.')
                assert admin.locator('#publish').is_disabled()
                admin.get_by_role('button', name='Сохранить черновик', exact=True).click()
                admin.locator('#editor-title').filter(has_text='версия 2').wait_for()
                admin.locator('#versions details').last.locator('summary').click()
                admin.locator('#versions details').last.get_by_role('button', name='Восстановить как черновик').click()
                admin.locator('#editor-title').filter(has_text='версия 3').wait_for()
                assert 'общежитие' in admin.locator('#source-content').input_value()
                admin.locator('#publish').click()
                admin.locator('#source-list button').filter(has_text=source_title).get_by_text('опубликована v3', exact=False).wait_for()
                admin.screenshot(path=str(output / 'admin.png'), full_page=True)
                visitor = context.new_page(); visitor.goto(base + '/tickets.html')
                question = 'Тестовый вопрос smoke-' + uuid4().hex[:8]
                visitor.locator('#ticket-question').fill(question)
                visitor.get_by_role('button', name='Создать обращение', exact=True).click()
                visitor.locator('.ticket-row').filter(has_text=question).wait_for()
                admin.get_by_role('button', name='Обращения', exact=True).click()
                row = admin.locator('.ticket-row').filter(has_text=question); row.wait_for()
                row.locator('select').select_option('closed')
                row.locator('input').fill('Тестовый оператор')
                row.locator('textarea').fill('Ответ по тестовому обращению сохранён.')
                row.get_by_role('button', name='Сохранить ответ и статус').click()
                admin.locator('#status').filter(has_text='Готово').wait_for()
                visitor.get_by_role('button', name='Обновить', exact=True).click()
                visitor.get_by_text('Ответ по тестовому обращению сохранён.', exact=True).wait_for()
                assert visitor.locator('.ticket-row').filter(has_text=question).get_by_text('Закрыто', exact=True).count() == 1
                assert not errors, errors
                browser.close()
                print('E2E passed with real PostgreSQL/API: draft -> publish -> edit -> restore -> publish; ticket -> staff response -> user history.')
        finally:
            process.terminate()
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired: process.kill(); process.wait()


if __name__ == '__main__':
    main()
