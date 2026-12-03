"""Standard exclusions are unordered pairs, including legacy directed rows."""
import re
import sqlite3
import time
from datetime import date, timedelta

import pytest
from wichtelwerk import create_app, matching


@pytest.fixture
def app(tmp_path):
    return create_app({'TESTING': True, 'MAIL_MODE': 'memory', 'COOKIE_SECURE': False,
                       'DATABASE': str(tmp_path / 'pairs.sqlite'),
                       'EVENT_CREATOR_EMAILS': 'owner@example.invalid',
                       'PUBLIC_EVENT_CREATION': False})


def post(client, path, payload):
    csrf = client.get('/api/me').json['csrf']
    return client.post('/api' + path, json=payload, headers={'X-CSRF-Token': csrf})


def login(app, address):
    client = app.test_client()
    assert post(client, '/login', {'email': address}).status_code == 200
    token = re.search(r'#token=([^\s]+)', app.extensions['outbox'][-1]['body']).group(1)
    assert post(client, '/auth', {'token': token}).status_code == 200
    return client


def round_with(app, count=4):
    owner = login(app, 'owner@example.invalid')
    response = post(owner, '/events', {'title': 'Mutual exclusions',
                    'date': (date.today() + timedelta(days=30)).isoformat(), 'retention': 24})
    eid = response.json['id']
    base = '/events/' + eid
    assert post(owner, base + '/join', {'name': 'Owner'}).status_code == 200
    for number in range(1, count):
        assert post(owner, base + '/invite', {'name': f'Person {number}',
                    'email': f'person{number}@example.invalid'}).status_code == 200
    with sqlite3.connect(app.config['DATABASE']) as connection:
        connection.execute("UPDATE participants SET status='accepted' WHERE event=?", (eid,))
    people = owner.get('/api' + base).json['participants']
    return owner, eid, [person['id'] for person in people]


def pairs(app, eid):
    with sqlite3.connect(app.config['DATABASE']) as connection:
        return set(connection.execute('SELECT giver,receiver FROM exclusions WHERE event=?', (eid,)))


def test_matching_expands_a_legacy_one_way_exclusion():
    # With three participants there are just two directed cycles. Blocking a
    # pair in both directions makes both impossible, not just one of them.
    assert matching([1, 2, 3], {(1, 2)}) is None
    for _ in range(40):
        result = matching([1, 2, 3, 4], {(1, 2)})
        assert result is not None
        assert result[1] != 2 and result[2] != 1


def test_save_deduplicates_and_stores_both_directions(app):
    owner, eid, (a, b, c, d) = round_with(app)
    response = post(owner, f'/events/{eid}/exclusions', {'pairs': [[a, b]]})
    assert response.status_code == 200
    assert pairs(app, eid) == {(a, b), (b, a)}
    assert post(owner, f'/events/{eid}/exclusions', {'pairs': [[a, b], [a, b], [b, a]]}).status_code == 200
    assert pairs(app, eid) == {(a, b), (b, a)}
    assert post(owner, f'/events/{eid}/feasibility', {}).json['possible']
    assert post(owner, f'/events/{eid}/draw', {'confirmed': True}).status_code == 200
    with sqlite3.connect(app.config['DATABASE']) as connection:
        results = dict(connection.execute('SELECT giver,receiver FROM assignments WHERE event=?', (eid,)))
    assert results[a] != b and results[b] != a


def test_replace_and_remove_pair_removes_both_directions(app):
    owner, eid, (a, b, c, d) = round_with(app)
    url = f'/events/{eid}/exclusions'
    assert post(owner, url, {'pairs': [[a, b]]}).status_code == 200
    assert post(owner, url, {'pairs': [[c, a]]}).status_code == 200
    assert pairs(app, eid) == {(a, c), (c, a)}
    assert post(owner, url, {'pairs': []}).status_code == 200
    assert pairs(app, eid) == set()


def test_invalid_update_keeps_existing_mutual_pairs(app):
    owner, eid, (a, b, c, d) = round_with(app)
    url = f'/events/{eid}/exclusions'
    assert post(owner, url, {'pairs': [[a, b]]}).status_code == 200
    for invalid in ([[a, c], [c, 999999]], [[True, c]], [[a, a]], [[a]], 'not a list'):
        assert post(owner, url, {'pairs': invalid}).status_code == 400
        assert pairs(app, eid) == {(a, b), (b, a)}


def test_legacy_pair_is_effective_without_rewriting_source(app):
    owner, eid, (a, b, c) = round_with(app, 3)
    assert post(owner, f'/events/{eid}/feasibility', {}).json['possible']
    with sqlite3.connect(app.config['DATABASE']) as connection:
        connection.execute('INSERT INTO exclusions VALUES(?,?,?)', (eid, a, b))
    assert not post(owner, f'/events/{eid}/feasibility', {}).json['possible']
    assert post(owner, f'/events/{eid}/draw', {'confirmed': True}).status_code == 409
    assert pairs(app, eid) == {(a, b)}
    with sqlite3.connect(app.config['DATABASE']) as connection:
        assert connection.execute('SELECT count(*) FROM assignments WHERE event=?', (eid,)).fetchone()[0] == 0
        assert connection.execute('SELECT drawn FROM events WHERE id=?', (eid,)).fetchone()[0] is None


def test_copy_expands_legacy_pair_only_in_new_round(app):
    owner, eid, (a, b, c, d) = round_with(app)
    with sqlite3.connect(app.config['DATABASE']) as connection:
        connection.execute('INSERT INTO exclusions VALUES(?,?,?)', (eid, a, b))
    copied = post(owner, f'/events/{eid}/copy', {'title': 'Next round',
                  'date': (date.today() + timedelta(days=400)).isoformat(),
                  'participants': [a, b, c, d], 'copy_exclusions': True})
    assert copied.status_code == 200
    new_id = copied.json['id']
    people = owner.get('/api/events/' + new_id).json['participants']
    names = {p['name']: p['id'] for p in people}
    new_a, new_b = names['Owner'], names['Person 1']
    assert pairs(app, new_id) == {(new_a, new_b), (new_b, new_a)}
    assert pairs(app, eid) == {(a, b)}


def test_old_draws_are_never_recalculated_or_mutated(app):
    owner, eid, (a, b, c) = round_with(app, 3)
    old_results = {(a, c), (b, a), (c, b)}
    with sqlite3.connect(app.config['DATABASE']) as connection:
        connection.execute('INSERT INTO exclusions VALUES(?,?,?)', (eid, a, b))
        connection.executemany('INSERT INTO assignments VALUES(?,?,?)', [(eid, x, y) for x, y in old_results])
        connection.execute('UPDATE events SET drawn=? WHERE id=?', (int(time.time()), eid))
    # Historically B->A was legal under the stored A->B exclusion. It must stay
    # intact even though NEW draws apply pair exclusions symmetrically.
    participant = login(app, 'person1@example.invalid')
    assert participant.get('/api/events/' + eid).json['recipient']['id'] == a
    assert post(owner, f'/events/{eid}/draw', {'confirmed': True}).status_code == 409
    assert post(owner, f'/events/{eid}/exclusions', {'pairs': []}).status_code == 409
    with sqlite3.connect(app.config['DATABASE']) as connection:
        assert set(connection.execute('SELECT giver,receiver FROM assignments WHERE event=?', (eid,))) == old_results
    assert pairs(app, eid) == {(a, b)}
