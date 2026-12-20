"""Deterministic browser checks with explicitly simulated API responses; no LLM calls."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright


def main():
    root = Path(__file__).resolve().parents[1]
    directory = root / 'src/presentation/web_api/static'
    output = root / '.test-artifacts'
    output.mkdir(exist_ok=True)
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(directory)))
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1)
            errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
            consent = {'academic': False}
            bodies = []; interrupted = [False]
            def route_api(route):
                path = route.request.url.split('/api/')[1]
                if path == 'session':
                    value = {**consent, 'mode': 'offline'}
                elif path == 'consent':
                    consent.update(route.request.post_data_json); value = consent
                elif path == 'ask/stream':
                    bodies.append(route.request.post_data_json)
                    answer = '<img src=x onerror="window.__xss=1"> **Общежитие**\n[опасно](javascript:alert(1))'
                    events = [{'token': answer}]
                    if not interrupted[0]:
                        events.append({'done': True, 'needs_human_fallback': False,
                            'request_id': 'a' * 32, 'sources': [{'title': 'Официальные правила', 'url': 'https://mirea.ru/',
                            'excerpt': 'Тестовый фрагмент для проверки интерфейса.', 'revision': 1, 'reviewed_at': '2026-11-28T00:00:00Z'}]})
                    route.fulfill(status=200, content_type='text/event-stream', body=''.join('data: ' + json.dumps(e, ensure_ascii=False) + '\n\n' for e in events)); return
                elif path == 'feedback': value = {'saved': True}
                elif path == 'tickets': value = []
                else: value = {}
                route.fulfill(status=200, content_type='application/json', body=json.dumps(value))
            page.route('**/api/**', route_api)
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.wait_for_function('window._chat && window._chat.mode === "offline"')
            page.locator('[data-question]').first.click()
            assert page.locator('.chat-input').input_value() == 'Как получить место в общежитии?'
            assert bodies == []  # Choosing a topic must not send the question.
            page.screenshot(path=str(output / 'desktop.png'), full_page=True)
            page.locator('.chat-input').fill('Как получить общежитие?')
            page.locator('.chat-send').click()
            page.get_by_text('Использованный контекст · 1').wait_for()
            assert page.locator('.msg-bubble img').count() == 0
            assert page.locator('.msg-bubble a[href^="javascript:"]').count() == 0
            assert page.evaluate('window.__xss || 0') == 0
            assert page.locator('.chat-send').is_enabled()
            assert 'user_context' not in bodies[-1]
            interrupted[0] = True
            page.locator('.chat-input').fill('Второй вопрос')
            page.locator('.chat-send').click()
            page.get_by_text('Ответ прервался.', exact=False).wait_for()
            assert page.locator('.chat-send').is_enabled()
            page.set_viewport_size({'width': 390, 'height': 844})
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.wait_for_function('window._chat && window._chat.mode === "offline"')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path=str(output / 'mobile.png'), full_page=True)
            page.goto(f'http://127.0.0.1:{server.server_port}/lcs.html')
            page.get_by_role('button', name='Открыть помощника').click()
            page.get_by_role('button', name='Настройки приватности', exact=True).click()
            page.locator('#academic-consent').check()
            page.get_by_role('button', name='Сохранить', exact=True).click()
            page.wait_for_function('window._chat.consent === true')
            page.get_by_role('button', name='Настройки приватности', exact=True).click()
            page.locator('#academic-consent').uncheck()
            page.get_by_role('button', name='Сохранить', exact=True).click()
            page.wait_for_function('window._chat.consent === false')
            assert consent['academic'] is False
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert errors == [], errors
            browser.close()
            print('Browser checks passed: safe rendering, interrupted stream, mobile layout, consent enable/revoke.')
            print(f'Screenshots: {output}')
    finally:
        server.shutdown(); server.server_close()


if __name__ == '__main__':
    main()
