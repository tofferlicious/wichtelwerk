import itertools
import re
import sqlite3
import time
from datetime import date, timedelta

import pytest

from wichtelwerk import create_app


@pytest.fixture
def app(tmp_path):
    return create_app({
        'TESTING': True, 'MAIL_MODE': 'memory', 'COOKIE_SECURE': False,
        'DATABASE': str(tmp_path/'db.sqlite'), 'PUBLIC_EVENT_CREATION': False,
        'EVENT_CREATOR_EMAILS': 'owner@example.invalid',
    })


def post(client, path, payload):
    csrf = client.get('/api/me').json['csrf']
    return client.post('/api'+path, json=payload, headers={'X-CSRF-Token': csrf})


def login(app, email, context=None):
    client = app.test_client()
    request = {'email': email}
    if context is not None:
        request['context'] = context
    assert post(client, '/login', request).status_code == 200
    token = re.search(r'#token=([^\s]+)', app.extensions['outbox'][-1]['body']).group(1)
    assert post(client, '/auth', {'token': token}).status_code == 200
    return client


def payload(people=None, exclusions=None):
    return {
        'title': 'Flexible Familie',
        'date': (date.today()+timedelta(days=30)).isoformat(),
        'budget': '20 €', 'invitation': 'Nur Beispieldaten', 'retention': 24,
        'people': people or [
            {'name': 'Alice', 'email': 'alice@example.invalid', 'gives': True, 'receives': True, 'managers': []},
            {'name': 'Bob', 'email': 'bob@example.invalid', 'gives': True, 'receives': True, 'managers': []},
            {'name': 'Kind', 'gives': False, 'receives': True, 'managers': [0]},
        ],
        'exclusions': exclusions or [],
    }


def test_flex_schema_is_idempotent_and_solver_balances_varied_sizes(app):
    from flex import balanced_assignment, install_schema
    with sqlite3.connect(app.config['DATABASE']) as conn:
        install_schema(conn); install_schema(conn)
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='flex_events'").fetchone()[0] == 1
        assert 'invalidated' in {row[1] for row in conn.execute('PRAGMA table_info(flex_events)')}
    for givers, recipients in [(3, 5), (5, 6), (8, 16), (20, 30), (5, 3)]:
        allowed = {g: set(range(recipients)) for g in range(givers)}
        result = balanced_assignment(list(range(givers)), list(range(recipients)), allowed)
        assert result is not None
        assert sorted(result) == list(range(recipients))
        loads = [sum(a == g for a in result.values()) for g in range(givers)]
        assert max(loads)-min(loads) <= 1
    assert balanced_assignment([0, 1], [0, 1], {0: {1}, 1: set()}) is None


def test_solver_matches_exhaustive_oracle_for_small_graphs():
    from flex import balanced_assignment
    for givers in range(1, 4):
        for recipients in range(1, 5):
            edges = [(g, r) for g in range(givers) for r in range(recipients)]
            for mask in range(1 << len(edges)):
                allowed = {g: set() for g in range(givers)}
                for bit, (g, r) in enumerate(edges):
                    if mask & (1 << bit): allowed[g].add(r)
                q, extra = divmod(recipients, givers)
                possible = any(
                    all(r in allowed[g] for r, g in enumerate(choice)) and
                    all(q <= choice.count(g) <= q+bool(extra) for g in range(givers))
                    for choice in itertools.product(range(givers), repeat=recipients)
                )
                assert (balanced_assignment(list(range(givers)), list(range(recipients)), allowed) is not None) == possible


def test_create_validates_everything_before_writes_and_rejects_impossible(app):
    owner = login(app, 'owner@example.invalid')
    invalid = payload()
    invalid['people'][2]['managers'] = [True]
    assert post(owner, '/flex/events', invalid).status_code == 400
    duplicate = payload()
    duplicate['people'][1]['name'] = ' Alice '
    assert post(owner, '/flex/events', duplicate).status_code == 400
    impossible = payload([
        {'name':'A','email':'a@example.invalid','gives':True,'receives':False,'managers':[]},
        {'name':'B','email':'b@example.invalid','gives':False,'receives':True,'managers':[0]},
    ])
    assert post(owner, '/flex/events', impossible).status_code == 409
    with sqlite3.connect(app.config['DATABASE']) as conn:
        assert conn.execute('SELECT count(*) FROM flex_events').fetchone()[0] == 0


@pytest.mark.parametrize('bad_email', [False, 0, None, []])
def test_create_rejects_non_string_optional_email(app, bad_email):
    owner = login(app, 'owner@example.invalid')
    invalid = payload()
    invalid['people'][2]['email'] = bad_email
    assert post(owner, '/flex/events', invalid).status_code == 400


def test_flex_lifecycle_privacy_guardians_and_balanced_draw(app):
    owner = login(app, 'owner@example.invalid')
    created = post(owner, '/flex/events', payload())
    assert created.status_code == 200
    eid = created.json['id']
    assert not app.extensions['outbox'][3:]  # creation sends no mail
    event = owner.get('/api/flex/events/'+eid).json
    assert event['organizer'] and len(event['people']) == 3 and event['drawn'] is None
    assert event['gives'] is False
    assert all('wishes' not in person and person['wishes_filled'] is False for person in event['people'])
    assert post(owner, '/flex/events/'+eid+'/invite', {'confirmed': True}).status_code == 200
    runner = app.test_cli_runner().invoke(args=['send-draw-mail'])
    assert runner.exit_code == 0
    assert {mail['to'] for mail in app.extensions['outbox'][-2:]} == {'alice@example.invalid','bob@example.invalid'}

    alice = login(app, 'alice@example.invalid')
    bob = login(app, 'bob@example.invalid')
    alice_view = alice.get('/api/flex/events/'+eid).json
    assert 'people' not in alice_view
    assert alice_view['gives'] is True
    assert {w['name'] for w in alice_view['wishes']} == {'Alice', 'Kind'}
    assert {w['name'] for w in bob.get('/api/flex/events/'+eid).json['wishes']} == {'Bob'}
    assert post(alice, '/flex/events/'+eid+'/wishes', {'person': 3, 'wishes': 'Lego <script>'}).status_code == 200
    assert post(bob, '/flex/events/'+eid+'/wishes', {'person': 3, 'wishes': 'no'}).status_code == 403
    owner_people = owner.get('/api/flex/events/'+eid).json['people']
    assert next(person for person in owner_people if person['name'] == 'Kind')['wishes_filled'] is True

    assert post(owner, '/flex/events/'+eid+'/draw', {'confirmed': True}).status_code == 200
    assert post(owner, '/flex/events/'+eid+'/draw', {'confirmed': True}).status_code == 409
    assert app.test_cli_runner().invoke(args=['send-draw-mail']).exit_code == 0
    views = [alice.get('/api/flex/events/'+eid).json, bob.get('/api/flex/events/'+eid).json]
    assignments = [a for view in views for a in view['assignments']]
    assert sorted(a['recipient']['name'] for a in assignments) == ['Alice','Bob','Kind']
    assert all(a['recipient']['name'] != view['member_name'] for view in views for a in view['assignments'])
    assert not any(a['recipient']['name']=='Kind' for a in views[0]['assignments'])  # manager exclusion
    assert 'assignments' not in owner.get('/api/flex/events/'+eid).json or owner.get('/api/flex/events/'+eid).json['assignments'] == []
    assert post(alice, '/flex/events/'+eid+'/wishes', {'person': 3, 'wishes': 'Updated'}).status_code == 200


def test_retry_failed_draw_mail_delete_and_cleanup(app):
    owner = login(app, 'owner@example.invalid')
    eid = post(owner, '/flex/events', payload()).json['id']
    post(owner, '/flex/events/'+eid+'/invite', {'confirmed': True})
    app.config['MAIL_MODE'] = 'disabled'
    for _ in range(8):
        with sqlite3.connect(app.config['DATABASE']) as conn:
            conn.execute('UPDATE flex_mail SET next_attempt=0')
        assert app.test_cli_runner().invoke(args=['send-draw-mail']).exit_code == 0
    status = owner.get('/api/flex/events/'+eid).json['mail']
    assert any(row['status']=='failed' for row in status)
    assert post(owner, '/flex/events/'+eid+'/retry-mail', {'confirmed': True}).status_code == 409
    app.config['MAIL_MODE'] = 'memory'
    post(owner, '/flex/events/'+eid+'/draw', {'confirmed': True})
    with sqlite3.connect(app.config['DATABASE']) as conn:
        conn.execute("UPDATE flex_mail SET status='failed',attempts=8 WHERE kind='draw' AND event=?", (eid,))
    assert post(owner, '/flex/events/'+eid+'/retry-mail', {'confirmed': True}).status_code == 200

    assert post(owner, '/flex/events/'+eid+'/delete', {'confirm':'LÖSCHEN'}).status_code == 200

    old = post(owner, '/flex/events', payload()).json['id']
    with sqlite3.connect(app.config['DATABASE']) as conn:
        conn.execute('UPDATE flex_events SET expires=? WHERE id=?',(int(time.time())-1,old))
    assert app.test_cli_runner().invoke(args=['cleanup']).exit_code == 0
    assert owner.get('/api/flex/events/'+old).status_code == 404


def test_flex_mail_uses_account_language_and_flex_login_path(app):
    owner = login(app, 'owner@example.invalid')
    eid = post(owner, '/flex/events', payload()).json['id']
    bob = login(app, 'bob@example.invalid')
    assert post(bob, '/language', {'language':'en'}).status_code == 200
    app.extensions['outbox'].clear()
    assert post(owner, '/flex/events/'+eid+'/invite', {'confirmed':True}).status_code == 200
    assert app.test_cli_runner().invoke(args=['send-draw-mail']).exit_code == 0
    mail = next(item for item in app.extensions['outbox'] if item['to']=='bob@example.invalid')
    assert 'flexible gift distribution' in mail['body']
    assert '/static/flex/index.html#token=' in mail['body']


def test_login_uses_only_fixed_flex_context_and_tokens_remain_one_use(app):
    flex_client = app.test_client()
    assert post(flex_client, '/login', {'email':'fresh-flex@example.invalid', 'context':'flex'}).status_code == 200
    flex_mail = app.extensions['outbox'][-1]
    assert '/static/flex/index.html#token=' in flex_mail['body']
    token = re.search(r'#token=([^\s]+)', flex_mail['body']).group(1)
    assert post(flex_client, '/auth', {'token':token}).status_code == 200
    assert post(flex_client, '/auth', {'token':token}).status_code == 400

    for email, request in [
        ('fresh-normal@example.invalid', {'email':'fresh-normal@example.invalid'}),
        ('fresh-other@example.invalid', {'email':'fresh-other@example.invalid', 'context':'/static/flex/index.html'}),
    ]:
        client = app.test_client()
        assert post(client, '/login', request).status_code == 200
        body = app.extensions['outbox'][-1]['body']
        assert app.config['BASE_URL'].rstrip('/') + '/#token=' in body
        assert '/static/flex/index.html#token=' not in body


def test_wishlist_view_deduplicates_own_recipient_with_two_guardians_and_rejects_nonrecipient(app):
    owner = login(app, 'owner@example.invalid')
    people = [
        {'name':'Recipient','email':'recipient@example.invalid','gives':False,'receives':True,'managers':[1,2]},
        {'name':'Guardian A','email':'ga@example.invalid','gives':True,'receives':True,'managers':[]},
        {'name':'Guardian B','email':'gb@example.invalid','gives':True,'receives':True,'managers':[]},
        {'name':'Giver','email':'giver@example.invalid','gives':True,'receives':False,'managers':[]},
    ]
    eid = post(owner, '/flex/events', payload(people)).json['id']
    recipient = login(app, 'recipient@example.invalid')
    view = recipient.get('/api/flex/events/'+eid).json
    assert [wish['name'] for wish in view['wishes']] == ['Recipient']
    assert view['gives'] is False
    giver = login(app, 'giver@example.invalid')
    with sqlite3.connect(app.config['DATABASE']) as conn:
        giver_id = conn.execute("SELECT id FROM flex_people WHERE event=? AND name='Giver'", (eid,)).fetchone()[0]
    assert post(giver, '/flex/events/'+eid+'/wishes', {'person':giver_id, 'wishes':'Not a recipient'}).status_code == 403


def test_invite_is_idempotent_and_requeues_only_failed_invites(app):
    owner = login(app, 'owner@example.invalid')
    eid = post(owner, '/flex/events', payload()).json['id']
    base = '/flex/events/'+eid+'/invite'
    assert post(owner, base, {'confirmed':True}).json['queued'] == 2
    assert post(owner, base, {'confirmed':True}).json['queued'] == 0
    with sqlite3.connect(app.config['DATABASE']) as conn:
        assert conn.execute("SELECT count(*) FROM flex_mail WHERE event=? AND kind='invite' AND status='queued'", (eid,)).fetchone()[0] == 2
    assert app.test_cli_runner().invoke(args=['send-draw-mail']).exit_code == 0
    delivered = len(app.extensions['outbox'])
    assert post(owner, base, {'confirmed':True}).json['queued'] == 0
    assert app.test_cli_runner().invoke(args=['send-draw-mail']).exit_code == 0
    assert len(app.extensions['outbox']) == delivered

    with sqlite3.connect(app.config['DATABASE']) as conn:
        alice = conn.execute("SELECT user_id FROM flex_people WHERE event=? AND name='Alice'", (eid,)).fetchone()[0]
        bob = conn.execute("SELECT user_id FROM flex_people WHERE event=? AND name='Bob'", (eid,)).fetchone()[0]
        conn.execute("UPDATE flex_mail SET status='failed',attempts=8,next_attempt=123 WHERE event=? AND user_id=? AND kind='invite'", (eid, alice))
        conn.execute("INSERT INTO flex_mail(event,user_id,kind,status,attempts,next_attempt) VALUES(?,?,'draw','failed',8,456)", (eid, bob))
    assert post(owner, base, {'confirmed':True}).json['queued'] == 1
    with sqlite3.connect(app.config['DATABASE']) as conn:
        invite = {row[0]:row[1:] for row in conn.execute("SELECT user_id,status,attempts,next_attempt FROM flex_mail WHERE event=? AND kind='invite'", (eid,))}
        assert invite[alice] == ('queued',0,0)
        assert invite[bob][:2] == ('submitted',1) and invite[bob][2] > 0
        assert conn.execute("SELECT status,attempts,next_attempt FROM flex_mail WHERE event=? AND kind='draw'", (eid,)).fetchone() == ('failed',8,456)
    assert app.test_cli_runner().invoke(args=['send-draw-mail']).exit_code == 0
    assert [mail['to'] for mail in app.extensions['outbox'][delivered:]] == ['alice@example.invalid']


def test_deleted_participant_removes_own_data_keeps_ward_and_invalidates_draw(app):
    owner = login(app, 'owner@example.invalid')
    people = [
        {'name':'Alice','email':'alice@example.invalid','gives':False,'receives':True,'managers':[]},
        {'name':'Bob','email':'bob@example.invalid','gives':True,'receives':True,'managers':[]},
        {'name':'Cara','email':'cara@example.invalid','gives':True,'receives':True,'managers':[]},
        {'name':'Kind','gives':False,'receives':True,'managers':[0]},
    ]
    eid = post(owner, '/flex/events', payload(people)).json['id']
    assert post(owner, '/flex/events/'+eid+'/invite', {'confirmed':True}).status_code == 200
    alice = login(app, 'alice@example.invalid')
    with sqlite3.connect(app.config['DATABASE']) as conn:
        alice_id = conn.execute("SELECT id FROM flex_people WHERE event=? AND name='Alice'",(eid,)).fetchone()[0]
        child_id = conn.execute("SELECT id FROM flex_people WHERE event=? AND name='Kind'",(eid,)).fetchone()[0]
    assert post(alice, '/flex/events/'+eid+'/wishes', {'person':alice_id,'wishes':'Delete this'}).status_code == 200
    assert post(alice, '/flex/events/'+eid+'/wishes', {'person':child_id,'wishes':'Keep ward wish'}).status_code == 200
    assert post(alice, '/account/delete', {'confirm':'DELETE'}).status_code == 200
    rejected = post(owner, '/flex/events/'+eid+'/draw', {'confirmed':True})
    assert rejected.status_code == 409
    assert 'Konto wurde gelöscht' in rejected.json['error']
    with sqlite3.connect(app.config['DATABASE']) as conn:
        assert conn.execute("SELECT count(*) FROM flex_people WHERE event=? AND (name='Alice' OR wishes='Delete this')",(eid,)).fetchone()[0] == 0
        assert conn.execute("SELECT wishes FROM flex_people WHERE event=? AND name='Kind'",(eid,)).fetchone()[0] == 'Keep ward wish'
        assert conn.execute('SELECT count(*) FROM flex_assignments WHERE event=?',(eid,)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM flex_mail WHERE event=? AND kind='invite'",(eid,)).fetchone()[0] == 3


def test_draw_rejects_deleted_giver_even_when_reduced_roster_is_feasible(app):
    owner = login(app, 'owner@example.invalid')
    people = [
        {'name':'Alice','email':'alice@example.invalid','gives':True,'receives':False,'managers':[]},
        {'name':'Bob','email':'bob@example.invalid','gives':True,'receives':True,'managers':[]},
        {'name':'Cara','email':'cara@example.invalid','gives':True,'receives':True,'managers':[]},
    ]
    eid = post(owner, '/flex/events', payload(people)).json['id']
    alice = login(app, 'alice@example.invalid')
    assert post(alice, '/account/delete', {'confirm':'DELETE'}).status_code == 200
    assert post(owner, '/flex/events/'+eid+'/draw', {'confirmed':True}).status_code == 409


def test_deleting_owner_removes_manual_retention_flex_round(app):
    owner = login(app, 'owner@example.invalid')
    request = payload()
    request['retention'] = 0
    eid = post(owner, '/flex/events', request).json['id']
    assert post(owner, '/account/delete', {'confirm':'DELETE'}).status_code == 200
    with sqlite3.connect(app.config['DATABASE']) as conn:
        assert conn.execute('SELECT count(*) FROM flex_events WHERE id=?', (eid,)).fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM flex_people WHERE event=?', (eid,)).fetchone()[0] == 0


def test_account_delete_rolls_back_flex_and_user_changes_together(app, monkeypatch):
    import flex
    owner = login(app, 'owner@example.invalid')
    eid = post(owner, '/flex/events', payload()).json['id']

    def fail_after_flex_delete(conn, uid):
        conn.execute('DELETE FROM flex_events WHERE owner=?', (uid,))
        raise RuntimeError('synthetic rollback check')

    monkeypatch.setattr(flex, 'tombstone_account', fail_after_flex_delete)
    with pytest.raises(RuntimeError, match='synthetic rollback check'):
        post(owner, '/account/delete', {'confirm':'DELETE'})
    with sqlite3.connect(app.config['DATABASE']) as conn:
        assert conn.execute('SELECT count(*) FROM flex_events WHERE id=?', (eid,)).fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM users WHERE email='owner@example.invalid'").fetchone()[0] == 1
