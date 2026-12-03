"""Exercise the user's five/six setup, other accounts, mailbox and variable counts."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os
import subprocess
import sys
import threading
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]


def test_five_givers_six_children_mail_links_and_adjustable_seventh(tmp_path):
    site=tmp_path/'nested'
    subprocess.run([sys.executable,str(ROOT/'scripts/build_demo.py'),str(site)],check=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    url=f'http://127.0.0.1:{server.server_port}/nested/static/flex/index.html?lang=de'
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=os.environ.get('CHROME_PATH',p.chromium.executable_path))
            page=browser.new_page(viewport={'width':390,'height':844});requests=[];errors=[]
            page.on('request',lambda r:requests.append(r.url));page.on('pageerror',lambda e:errors.append(str(e)))
            accept={'yes':True};page.on('dialog',lambda d:d.accept() if accept['yes'] else d.dismiss())
            page.goto(url+'#event=demo-flex')
            expect(page.locator('[data-wishlist-summary]')).to_contain_text('6 von 6')
            page.get_by_role('button',name='Einladungen vormerken',exact=True).click()
            expect(page.locator('#mailbox .mail-row')).to_have_count(5)
            expect(page.locator('#mailbox')).to_contain_text('Cara')
            page.get_by_role('button',name='Einladungen vormerken',exact=True).click()
            expect(page.locator('#demo-mail a')).to_have_count(5)
            page.locator('#demo-banner summary').click()
            page.locator('#demo-mail a').first.click()
            expect(page.get_by_role('heading',name='Anmeldung bestätigen',exact=True)).to_be_visible()
            page.get_by_role('button',name='Anmelden',exact=True).click()
            page.get_by_role('link',name='Beispiel: 5 Schenkende, 6 Kinder').click()
            expect(page.locator('[data-form=wishes]')).to_have_count(2)
            wishes=page.locator('textarea[name=wishes]');wishes.nth(0).fill('Gespeicherter Wunsch');wishes.nth(1).fill('Noch ungespeichert')
            page.get_by_role('button',name='Wünsche speichern').first.click()
            expect(wishes.nth(1)).to_have_value('Noch ungespeichert')
            accept['yes']=False
            page.locator('[data-demo-account]').select_option('4')
            expect(wishes.nth(1)).to_have_value('Noch ungespeichert')
            expect(page.locator('[data-demo-account]')).to_have_value('2')
            accept['yes']=True
            page.get_by_role('button',name='Demo: Organisation').click()
            page.get_by_role('link',name='Beispiel: 5 Schenkende, 6 Kinder').click()
            page.get_by_role('button',name='Endgültig auslosen',exact=True).click()
            recipients=[];loads=[]
            for uid in range(2,7):
                page.locator('[data-demo-account]').select_option(str(uid))
                page.get_by_role('link',name='Beispiel: 5 Schenkende, 6 Kinder').click()
                expect(page.get_by_role('heading',name='Deine Geschenkaufgaben',exact=True)).to_be_visible()
                assigned=page.locator('.recipient-wishes h3').all_text_contents()
                loads.append(len(assigned));recipients.extend(assigned)
                if uid<=4:
                    own={f'Kind {2*(uid-2)+1}',f'Kind {2*(uid-2)+2}'}
                    assert not own.intersection(assigned)
            assert sorted(recipients)==[f'Kind {n}' for n in range(1,7)]
            assert sorted(loads)==[1,1,1,1,2]
            page.get_by_role('button',name='Demo: Organisation').click()
            page.get_by_role('link',name='Neue Runde',exact=True).click()
            page.get_by_role('button',name='5/6-Beispiel eintragen',exact=True).click()
            rows=page.locator('.person-row')
            expect(rows).to_have_count(11)
            expect(rows.nth(10).locator('[name=name]')).to_have_value('Kind 6')
            page.get_by_role('button',name='Person hinzufügen',exact=True).click()
            rows.nth(11).locator('[name=name]').fill('Kind 7')
            rows.nth(11).locator('[name=gives]').uncheck()
            rows.nth(11).get_by_role('checkbox',name='Alice',exact=True).check()
            pair=page.locator('#flex-exclusions');pair.locator('[name=pairA]').select_option(label='Alice');pair.locator('[name=pairB]').select_option(label='Kind 3');pair.get_by_role('button',name='Paar ausschließen').click()
            expect(pair.locator('.exclusion')).to_have_count(1)
            page.set_viewport_size({'width':320,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.get_by_role('button',name='Runde erstellen',exact=True).click()
            expect(page.locator('[data-wishlist-summary]')).to_contain_text('0 von 7')
            page.get_by_role('button',name='Endgültig auslosen',exact=True).click()
            expect(page.locator('#notice')).to_contain_text('Ausgelost')
            assert not errors,errors
            assert not any('/api/' in r for r in requests),requests
            browser.close()
    finally:
        server.shutdown();server.server_close()
