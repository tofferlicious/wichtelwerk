"""Reviewed regressions exercised against the real production Flex entry page."""
import os
import threading
import pytest
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server
from wichtelwerk import create_app
import re
from datetime import date, timedelta


def post(client, path, body):
    csrf = client.get('/api/me').json['csrf']
    return client.post('/api'+path, json=body, headers={'X-CSRF-Token':csrf})


def login(app, address):
    client = app.test_client()
    assert post(client, '/login', {'email':address}).status_code == 200
    token = re.search(r'#token=([^\s]+)', app.extensions['outbox'][-1]['body']).group(1)
    assert post(client, '/auth', {'token':token}).status_code == 200
    return client


def payload(people):
    return {'title':'UI round','date':(date.today()+timedelta(days=30)).isoformat(),
            'retention':24,'people':people,'exclusions':[]}


@pytest.fixture
def live(tmp_path):
    app = create_app({'TESTING': True, 'MAIL_MODE': 'memory', 'COOKIE_SECURE': False,
                      'DATABASE': str(tmp_path/'ui.sqlite'),
                      'EVENT_CREATOR_EMAILS': 'owner@example.invalid'})
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}'
    app.config['BASE_URL'] = url
    try:
        yield app, url
    finally:
        server.shutdown(); server.server_close()


def browser_page(browser, client=None):
    context = browser.new_context(locale='de-DE')
    if client:
        context.add_cookies([{'name': 'ww_session', 'value': client.get_cookie('ww_session').value,
                             'domain': '127.0.0.1', 'path': '/'}])
    return context.new_page()


def test_production_setup_is_blank_not_demo_seed(live):
    app, url = live
    owner = login(app, 'owner@example.invalid')
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get('CHROME_PATH', p.chromium.executable_path))
        page = browser_page(browser, owner)
        page.goto(url+'/static/flex/index.html#new')
        expect(page.get_by_role('heading', name='Runde erstellen', exact=True)).to_be_visible()
        assert page.locator('input[name=title]').input_value() == ''
        assert all(value == '' for value in page.locator('.person-row input[name=name]').evaluate_all('(nodes)=>nodes.map(n=>n.value)'))
        assert all(value == '' for value in page.locator('.person-row input[name=email]').evaluate_all('(nodes)=>nodes.map(n=>n.value)'))
        assert page.locator('textarea[name=invitation]').input_value() == ''
        assert page.locator('.person-row').count() >= 2
        browser.close()


def test_organizer_who_gives_sees_only_own_assignment(live):
    app, url = live
    owner = login(app, 'owner@example.invalid')
    people = [{'name':'Owner','email':'owner@example.invalid','gives':True,'receives':True,'managers':[]},
              {'name':'Bob','email':'bob@example.invalid','gives':True,'receives':True,'managers':[]}]
    eid = post(owner, '/flex/events', payload(people)).json['id']
    assert post(owner, '/flex/events/'+eid+'/draw', {'confirmed':True}).status_code == 200
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get('CHROME_PATH', p.chromium.executable_path))
        page = browser_page(browser, owner)
        page.goto(url+'/static/flex/index.html#event='+eid)
        expect(page.get_by_role('heading', name='Organisation', exact=True)).to_be_visible()
        expect(page.get_by_role('heading', name='Deine Geschenkaufgaben', exact=True)).to_be_visible()
        expect(page.locator('.recipient-wishes').get_by_role('heading', name='Bob', exact=True)).to_be_visible()
        browser.close()


def test_storage_denial_does_not_break_flex_or_language_switch(live):
    app, url = live
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get('CHROME_PATH', p.chromium.executable_path))
        page = browser_page(browser)
        errors=[]; page.on('pageerror', lambda e: errors.append(str(e)))
        page.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw new DOMException('blocked','SecurityError')}})")
        page.goto(url+'/static/flex/index.html')
        expect(page.get_by_role('heading', name='Flexible Geschenkverteilung', exact=True)).to_be_visible()
        page.get_by_role('button', name='English', exact=True).click()
        expect(page.get_by_role('heading', name='Flexible gift distribution', exact=True)).to_be_visible()
        assert not errors, errors
        browser.close()
