from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
import re
from pathlib import Path
import subprocess
import sys
import threading

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class CSPHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:")
        super().end_headers()


def test_flex_demo_is_same_frontend_interactive_safe_and_mobile(tmp_path):
    output = tmp_path/'preview'
    subprocess.run([sys.executable, str(ROOT/'scripts/build_demo.py'), str(output)], check=True)
    html = (output/'static/flex/index.html').read_text()
    assert 'flex-demo.js' in html
    assert (output/'static/flex/app.js').read_bytes() == (ROOT/'static/flex/app.js').read_bytes()
    handler = partial(CSPHandler, directory=str(tmp_path))
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}/preview/static/flex/index.html'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get('CHROME_PATH', p.chromium.executable_path))
            page = browser.new_page(locale='de-DE', viewport={'width':390,'height':844})
            requests, errors = [], []
            page.on('request', lambda request: requests.append(request.url))
            page.on('pageerror', lambda error: errors.append(str(error)))
            response = page.goto(url)
            assert "default-src 'self'" in response.headers['content-security-policy']
            expect(page.locator('#demo-banner')).to_contain_text('Testversion')
            expect(page.get_by_role('heading', name='Flexible Geschenkverteilung')).to_be_visible()
            page.get_by_role('button', name='Demo: Organisation').click()
            page.get_by_role('link', name='Neue Runde').click()
            expect(page.get_by_role('heading', name='Runde erstellen')).to_be_visible()
            rows = page.locator('.person-row')
            expect(rows).to_have_count(2)
            page.locator('[name=title]').fill('Flex-Test')
            for i,name in enumerate(('Alice','Bob')):
                rows.nth(i).locator('[name=name]').fill(name)
                rows.nth(i).locator('[name=email]').fill(name.lower()+'@example.invalid')
            page.get_by_role('button', name='Person hinzufügen').click()
            rows.nth(2).locator('[name=gives]').uncheck()
            rows.nth(2).get_by_role('checkbox', name='Alice', exact=True).check()
            rows.nth(2).locator('[name=name]').fill('<img src=x onerror=alert(1)>')
            page.get_by_role('button', name='Person hinzufügen').click()
            expect(rows).to_have_count(4)
            rows.nth(3).locator('[name=name]').fill('Oma')
            rows.nth(3).locator('[name=email]').fill('oma@example.invalid')
            rows.nth(3).locator('[name=receives]').uncheck()
            page.get_by_role('button', name='Runde erstellen', exact=True).click()
            expect(page.get_by_role('heading', name='<img src=x onerror=alert(1)>')).to_be_visible()
            page.on('dialog', lambda dialog: dialog.accept())
            page.get_by_role('button', name='Einladungen vormerken').click()
            expect(page.locator('#mailbox')).to_contain_text('Einladung')
            page.get_by_role('button', name='Endgültig auslosen').click()
            expect(page.locator('#mailbox')).to_contain_text('Ausgelost')
            page.get_by_role('button', name='Demo: Alice').click()
            page.get_by_role('link', name=re.compile('Flex-Test')).click()
            expect(page.get_by_text('Deine Geschenkaufgaben')).to_be_visible()
            wishes = page.locator('textarea')
            expect(wishes).to_have_count(2)
            wishes.nth(0).fill('Bücher & Tee')
            wishes.nth(1).fill('Unsaved child draft')
            page.get_by_role('button', name='Wünsche speichern').first.click()
            expect(wishes.nth(1)).to_have_value('Unsaved child draft')
            page.get_by_role('button', name='Demo: Organisation').click()
            page.get_by_role('button', name='Demo zurücksetzen').click()
            expect(page.get_by_role('heading', name='Flexible Geschenkverteilung')).to_be_visible()
            page.goto(url+'?lang=en')
            expect(page.get_by_role('heading', name='Flexible gift distribution')).to_be_visible()
            page.set_viewport_size({'width':320,'height':844})
            assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
            assert not errors, errors
            assert not any('/api/' in request for request in requests), requests
            browser.close()
    finally:
        server.shutdown(); server.server_close()


def test_production_flex_html_never_loads_demo_adapter():
    html = (ROOT/'static/flex/index.html').read_text()
    assert 'flex-demo.js' not in html
    assert '/static/flex/app.js' in html
