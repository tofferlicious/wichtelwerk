"""Organizer notification when a round becomes ready for manual draw."""
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from wichtelwerk import create_app
from .test_creation_permissions import ADMIN, app_for, login, payload, post
from .test_localization import localized_post


def ready_round(tmp_path, title='Ready round', owner_participates=False):
    app = app_for(tmp_path, EVENT_CREATOR_EMAILS=ADMIN)
    owner = login(app, ADMIN)
    guests = [login(app, f'guest{i}@example.invalid') for i in range(2)]
    eid = post(owner, '/api/events', payload(title=title)).json['id']
    base = '/api/events/'+eid
    for i, guest in enumerate(guests):
        assert post(owner, base+'/invite', {'email':f'guest{i}@example.invalid', 'name':f'Guest {i}'}).status_code == 200
        assert post(guest, base+'/respond', {'status':'accepted'}).status_code == 200
        assert post(guest, base+'/wishes', {'wishes':f'Wish {i}'}).status_code == 200
    if owner_participates:
        assert post(owner, base+'/join', {'name':'Owner'}).status_code == 200
        assert post(owner, base+'/wishes', {'wishes':'Owner wish'}).status_code == 200
    app.extensions['outbox'].clear()
    return app, owner, guests, eid


def run_worker(app):
    result = app.test_cli_runner().invoke(args=['send-draw-mail'])
    assert result.exit_code == 0, result.output
    return result


def ready_mails(app):
    return [mail for mail in app.extensions['outbox'] if 'Auslosung' in mail['subject'] or 'draw' in mail['subject'].lower()]


def test_readiness_requires_responses_wishes_participants_and_valid_matching(tmp_path):
    app, owner, guests, eid = ready_round(tmp_path)
    base = '/api/events/'+eid
    assert post(owner, base+'/invite', {'email':'pending@example.invalid', 'name':'Pending'}).status_code == 200
    app.extensions['outbox'].clear()
    run_worker(app)
    assert ready_mails(app) == []

    pending = login(app, 'pending@example.invalid')
    assert post(pending, base+'/respond', {'status':'declined'}).status_code == 200
    run_worker(app)
    assert len(ready_mails(app)) == 1

    app2, owner2, guests2, eid2 = ready_round(tmp_path/'blank')
    base2 = '/api/events/'+eid2
    assert post(guests2[0], base2+'/wishes', {'wishes':'   '}).status_code == 200
    run_worker(app2)
    assert ready_mails(app2) == []
    assert post(guests2[0], base2+'/wishes', {'wishes':'Restored'}).status_code == 200
    participants = owner2.get(base2).json['participants']
    assert post(owner2, base2+'/exclusions', {'pairs':[[participants[0]['id'], participants[1]['id']]]}).status_code == 200
    run_worker(app2)
    assert ready_mails(app2) == []
    assert post(owner2, base2+'/exclusions', {'pairs':[]}).status_code == 200
    run_worker(app2)
    assert len(ready_mails(app2)) == 1

    app3, owner3, guests3, eid3 = ready_round(tmp_path/'one')
    assert post(guests3[1], '/api/events/'+eid3+'/respond', {'status':'declined'}).status_code == 200
    run_worker(app3)
    assert ready_mails(app3) == []


def test_owner_need_not_participate_and_success_is_once_across_restart(tmp_path):
    app, _owner, _guests, eid = ready_round(tmp_path)
    run_worker(app)
    assert len(ready_mails(app)) == 1
    run_worker(app)
    assert len(ready_mails(app)) == 1

    restarted = app_for(tmp_path, EVENT_CREATOR_EMAILS=ADMIN)
    run_worker(restarted)
    assert ready_mails(restarted) == []
    with sqlite3.connect(app.config['DATABASE']) as db:
        assert db.execute('SELECT status FROM ready_mail WHERE event=?', (eid,)).fetchone()[0] == 'submitted'


def test_queued_notification_pauses_and_rechecks_then_reenables(tmp_path):
    app, _owner, guests, eid = ready_round(tmp_path)
    app.config['MAIL_MODE'] = 'disabled'
    run_worker(app)
    with sqlite3.connect(app.config['DATABASE']) as db:
        assert db.execute('SELECT status,attempts FROM ready_mail WHERE event=?', (eid,)).fetchone() == ('queued', 1)
    assert post(guests[0], '/api/events/'+eid+'/wishes', {'wishes':' '}).status_code == 200
    app.config['MAIL_MODE'] = 'memory'
    with sqlite3.connect(app.config['DATABASE']) as db:
        db.execute('UPDATE ready_mail SET next_attempt=0 WHERE event=?', (eid,))
    run_worker(app)
    assert ready_mails(app) == []
    with sqlite3.connect(app.config['DATABASE']) as db:
        assert db.execute('SELECT status,ready FROM ready_mail WHERE event=?', (eid,)).fetchone() == ('idle', 0)
    assert post(guests[0], '/api/events/'+eid+'/wishes', {'wishes':'Restored'}).status_code == 200
    run_worker(app)
    assert len(ready_mails(app)) == 1


def test_expired_drawn_and_deleted_rounds_do_not_send_and_delete_cascades(tmp_path):
    apps = [ready_round(tmp_path/name) for name in ('expired', 'drawn', 'deleted')]
    for app, _owner, _guests, _eid in apps:
        app.config['MAIL_MODE'] = 'disabled'
        run_worker(app)
        app.config['MAIL_MODE'] = 'memory'
    expired, drawn, deleted = apps
    with sqlite3.connect(expired[0].config['DATABASE']) as db:
        db.execute('UPDATE events SET expires=? WHERE id=?', (int(time.time())-1, expired[3]))
        db.execute('UPDATE ready_mail SET next_attempt=0 WHERE event=?', (expired[3],))
    with sqlite3.connect(drawn[0].config['DATABASE']) as db:
        db.execute('UPDATE events SET drawn=?, expires=NULL WHERE id=?', (int(time.time()), drawn[3]))
        db.execute('UPDATE ready_mail SET next_attempt=0 WHERE event=?', (drawn[3],))
    assert post(deleted[1], '/api/events/'+deleted[3]+'/delete', {'confirm':'DELETE'}).status_code == 200
    for app, _owner, _guests, _eid in apps:
        run_worker(app)
        assert ready_mails(app) == []
    with sqlite3.connect(deleted[0].config['DATABASE']) as db:
        assert db.execute('SELECT count(*) FROM ready_mail').fetchone()[0] == 0


def test_initial_migration_baselines_existing_ready_round_without_backfill(tmp_path):
    database = tmp_path/'legacy.db'
    schema = Path(__file__).resolve().parents[1].joinpath('schema.sql').read_text()
    future = (date.today()+timedelta(days=30)).isoformat()
    with sqlite3.connect(database) as db:
        db.executescript(schema)
        db.execute('INSERT INTO users VALUES(1,?,?,?)', (ADMIN, 'Owner', 1))
        db.execute('INSERT INTO users VALUES(2,?,?,?)', ('a@example.invalid', 'A', 1))
        db.execute('INSERT INTO users VALUES(3,?,?,?)', ('b@example.invalid', 'B', 1))
        db.execute('INSERT INTO events(id,owner,title,date,budget,invitation,created) VALUES(?,?,?,?,?,?,?)', ('old', 1, 'Old ready', future, '', '', 1))
        db.execute("INSERT INTO participants(id,event,user_id,name,status,wishes) VALUES(10,'old',2,'A','accepted','A wish')")
        db.execute("INSERT INTO participants(id,event,user_id,name,status,wishes) VALUES(11,'old',3,'B','accepted','B wish')")
    app = create_app({'TESTING':True, 'COOKIE_SECURE':False, 'MAIL_MODE':'memory', 'DATABASE':str(database), 'BASE_URL':'http://localhost'})
    run_worker(app)
    assert ready_mails(app) == []
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT ready,status FROM ready_mail WHERE event='old'").fetchone() == (1, 'idle')
        db.execute('INSERT INTO events(id,owner,title,date,budget,invitation,created) VALUES(?,?,?,?,?,?,?)', ('new', 1, 'New ready', future, '', '', 2))
        db.execute("INSERT INTO participants(id,event,user_id,name,status,wishes) VALUES(12,'new',2,'A','accepted','A wish')")
        db.execute("INSERT INTO participants(id,event,user_id,name,status,wishes) VALUES(13,'new',3,'B','accepted','B wish')")
    run_worker(app)
    assert [mail['subject'] for mail in ready_mails(app)] == ['Bereit zur Auslosung: New ready']


def test_disabled_transport_retries_with_backoff_and_stops_after_eight(tmp_path):
    app, _owner, _guests, eid = ready_round(tmp_path)
    app.config['MAIL_MODE'] = 'disabled'
    before = int(time.time())
    run_worker(app)
    with sqlite3.connect(app.config['DATABASE']) as db:
        status, attempts, next_attempt = db.execute('SELECT status,attempts,next_attempt FROM ready_mail WHERE event=?', (eid,)).fetchone()
        assert status == 'queued' and attempts == 1 and next_attempt >= before+120
        db.execute('UPDATE ready_mail SET attempts=7,next_attempt=0 WHERE event=?', (eid,))
    run_worker(app)
    with sqlite3.connect(app.config['DATABASE']) as db:
        assert db.execute('SELECT status,attempts FROM ready_mail WHERE event=?', (eid,)).fetchone() == ('failed', 8)
    app.config['MAIL_MODE'] = 'memory'
    run_worker(app)
    assert ready_mails(app) == []


def test_two_workers_submit_one_notification(tmp_path):
    app1, _owner, _guests, _eid = ready_round(tmp_path)
    app2 = app_for(tmp_path, EVENT_CREATOR_EMAILS=ADMIN)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run_worker, (app1, app2)))
    assert all(result.exit_code == 0 for result in results)
    assert len(ready_mails(app1)+ready_mails(app2)) == 1


def test_owner_language_neutral_private_body_and_normalized_subject(tmp_path):
    title = 'Line one\r\nLine two'
    app, owner, _guests, eid = ready_round(tmp_path, title=title)
    assert localized_post(owner, '/api/language', {'language':'en'}).status_code == 200
    run_worker(app)
    mail = ready_mails(app)[0]
    assert mail['to'] == ADMIN
    assert mail['subject'] == 'Ready for draw: Line one Line two'
    assert 'The round “Line one\r\nLine two” is ready for the draw.' in mail['body']
    assert 'You can now start the draw manually.' in mail['body']
    assert 'http://localhost/#event='+eid in mail['body']
    for private in ('Wish 0', 'Wish 1', 'Guest 0', 'Guest 1', 'address'):
        assert private not in mail['body']
    assert re.search(r'#token=\S+', mail['body'])


def test_participating_owner_needs_wishes_and_success_survives_edits(tmp_path):
    app, owner, guests, eid = ready_round(tmp_path, owner_participates=True)
    base = '/api/events/'+eid
    assert post(owner, base+'/wishes', {'wishes':'\u2003'}).status_code == 200
    run_worker(app)
    assert ready_mails(app) == []
    assert post(owner, base+'/wishes', {'wishes':'Owner wish restored'}).status_code == 200
    run_worker(app)
    assert len(ready_mails(app)) == 1
    assert post(guests[0], base+'/wishes', {'wishes':''}).status_code == 200
    run_worker(app)
    assert post(guests[0], base+'/wishes', {'wishes':'Changed wish'}).status_code == 200
    run_worker(app)
    assert len(ready_mails(app)) == 1
    with sqlite3.connect(app.config['DATABASE']) as db:
        assert db.execute('SELECT drawn FROM events WHERE id=?', (eid,)).fetchone()[0] is None
        assert db.execute('SELECT count(*) FROM assignments WHERE event=?', (eid,)).fetchone()[0] == 0
