"""Flexible gift distribution with guardian-managed recipients."""
import secrets
import sqlite3
import time
import unicodedata
from collections import deque
from datetime import date

from flask import g, jsonify
from translations import translate

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS flex_events(
 id TEXT PRIMARY KEY, owner INTEGER REFERENCES users ON DELETE SET NULL,
 title TEXT NOT NULL, date TEXT NOT NULL, budget TEXT NOT NULL, invitation TEXT NOT NULL,
 retention INTEGER NOT NULL DEFAULT 24, expires INTEGER, drawn INTEGER,
 invalidated INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS flex_people(
 id INTEGER PRIMARY KEY, event TEXT NOT NULL REFERENCES flex_events ON DELETE CASCADE,
 user_id INTEGER REFERENCES users ON DELETE SET NULL, name TEXT NOT NULL, gives INTEGER NOT NULL,
 receives INTEGER NOT NULL, wishes TEXT NOT NULL DEFAULT '', UNIQUE(event,name));
CREATE TABLE IF NOT EXISTS flex_managers(
 event TEXT NOT NULL REFERENCES flex_events ON DELETE CASCADE,
 recipient INTEGER NOT NULL REFERENCES flex_people ON DELETE CASCADE,
 manager INTEGER NOT NULL REFERENCES flex_people ON DELETE CASCADE,
 PRIMARY KEY(event,recipient,manager));
CREATE TABLE IF NOT EXISTS flex_exclusions(
 event TEXT NOT NULL REFERENCES flex_events ON DELETE CASCADE,
 giver INTEGER NOT NULL REFERENCES flex_people ON DELETE CASCADE,
 receiver INTEGER NOT NULL REFERENCES flex_people ON DELETE CASCADE,
 PRIMARY KEY(event,giver,receiver));
CREATE TABLE IF NOT EXISTS flex_assignments(
 event TEXT NOT NULL REFERENCES flex_events ON DELETE CASCADE,
 giver INTEGER NOT NULL REFERENCES flex_people ON DELETE CASCADE,
 receiver INTEGER NOT NULL REFERENCES flex_people ON DELETE CASCADE,
 PRIMARY KEY(event,receiver));
CREATE TABLE IF NOT EXISTS flex_mail(
 event TEXT NOT NULL REFERENCES flex_events ON DELETE CASCADE,
 user_id INTEGER REFERENCES users ON DELETE SET NULL,
 kind TEXT NOT NULL CHECK(kind IN ('invite','draw')), status TEXT NOT NULL DEFAULT 'queued',
 attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL DEFAULT 0, mailed INTEGER,
 PRIMARY KEY(event,user_id,kind));
CREATE INDEX IF NOT EXISTS flex_people_event ON flex_people(event);
CREATE INDEX IF NOT EXISTS flex_events_expiry ON flex_events(expires);
CREATE INDEX IF NOT EXISTS flex_mail_due ON flex_mail(status,next_attempt);
"""


def install_schema(conn):
    conn.executescript(SCHEMA)
    if 'invalidated' not in {row[1] for row in conn.execute('PRAGMA table_info(flex_events)')}:
        conn.execute('ALTER TABLE flex_events ADD COLUMN invalidated INTEGER NOT NULL DEFAULT 0')


class _Dinic:
    def __init__(self, size):
        self.graph = [[] for _ in range(size)]

    def add(self, source, target, capacity):
        forward = [target, capacity, None]
        reverse = [source, 0, forward]
        forward[2] = reverse
        self.graph[source].append(forward)
        self.graph[target].append(reverse)
        return forward

    def flow(self, source, sink):
        total = 0
        while True:
            level = [-1] * len(self.graph)
            level[source] = 0
            queue = deque([source])
            while queue:
                node = queue.popleft()
                for target, capacity, _ in self.graph[node]:
                    if capacity and level[target] < 0:
                        level[target] = level[node] + 1
                        queue.append(target)
            if level[sink] < 0:
                return total
            cursor = [0] * len(self.graph)

            def send(node, amount):
                if node == sink:
                    return amount
                while cursor[node] < len(self.graph[node]):
                    edge = self.graph[node][cursor[node]]
                    if edge[1] and level[edge[0]] == level[node] + 1:
                        pushed = send(edge[0], min(amount, edge[1]))
                        if pushed:
                            edge[1] -= pushed
                            edge[2][1] += pushed
                            return pushed
                    cursor[node] += 1
                return 0

            while pushed := send(source, 10**9):
                total += pushed


def balanced_assignment(givers, recipients, allowed):
    """Return recipient->giver with floor/ceil loads, randomized but not uniform."""
    if not givers or not recipients:
        return None
    rng = secrets.SystemRandom()
    givers, recipients = list(givers), list(recipients)
    rng.shuffle(givers); rng.shuffle(recipients)
    q, remainder = divmod(len(recipients), len(givers))
    source = 0
    giver_nodes = {g: i+1 for i, g in enumerate(givers)}
    receiver_nodes = {r: len(givers)+i+1 for i, r in enumerate(recipients)}
    sink = len(givers)+len(recipients)+1
    super_source, super_sink = sink+1, sink+2
    network = _Dinic(super_sink+1)
    demand = [0] * (super_sink+1)
    assignment_edges = {}

    def bounded(a, b, low, high):
        edge = network.add(a, b, high-low)
        demand[a] -= low
        demand[b] += low
        return edge

    for giver in givers:
        bounded(source, giver_nodes[giver], q, q + (1 if remainder else 0))
        choices = [r for r in recipients if r in allowed.get(giver, ())]
        rng.shuffle(choices)
        for recipient in choices:
            assignment_edges[giver, recipient] = bounded(giver_nodes[giver], receiver_nodes[recipient], 0, 1)
    for recipient in recipients:
        bounded(receiver_nodes[recipient], sink, 1, 1)
    bounded(sink, source, 0, len(recipients))
    required = 0
    for node, value in enumerate(demand[:sink+1]):
        if value > 0:
            network.add(super_source, node, value); required += value
        elif value < 0:
            network.add(node, super_sink, -value)
    if network.flow(super_source, super_sink) != required:
        return None
    return {recipient: giver for (giver, recipient), edge in assignment_edges.items() if edge[2][1]}


def register(app, helpers):
    db = helpers['db']; user = helpers['user']; data = helpers['data']; text = helpers['text']
    email_address = helpers['email_address']; ensure_user = helpers['ensure_user']
    require_event_creator = helpers['require_event_creator']; fail = helpers['fail']
    send_link = helpers['send_link']; mail_language = helpers['mail_language']

    def row_event(event_id, owner=False):
        uid = user()
        row = db().execute('SELECT * FROM flex_events WHERE id=? AND (expires IS NULL OR expires>?)', (event_id, int(time.time()))).fetchone()
        member = db().execute('SELECT * FROM flex_people WHERE event=? AND user_id=?', (event_id, uid)).fetchone()
        if not row or (row['owner'] != uid and (owner or not member)):
            fail('Flexible Runde nicht gefunden.', 404)
        return row, member

    def values(payload):
        title = text(payload, 'title', 100, True)
        day = text(payload, 'date', 10, True)
        try:
            when = date.fromisoformat(day)
        except ValueError:
            fail('Ungültiges Datum.')
        if when < date.today() or when.year > date.today().year + 10:
            fail('Bitte ein Datum in den nächsten zehn Jahren wählen.')
        retention = payload.get('retention', 24)
        if type(retention) is not int or retention not in (0, 6, 12, 24, 60):
            fail('Ungültige Aufbewahrung.')
        expires = int(time.time()) + ((when-date.today()).days + retention*31 + 1)*86400 if retention else None
        return title, day, text(payload, 'budget', 50), text(payload, 'invitation', 3000), retention, expires

    def roster(payload):
        raw = payload.get('people')
        if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
            fail('Bitte 1 bis 100 Personen angeben.')
        people = []
        names, emails = set(), set()
        for item in raw:
            if not isinstance(item, dict): fail('Ungültige Person.')
            name = unicodedata.normalize('NFC', text(item, 'name', 100, True))
            key = name.casefold()
            if key in names: fail('Namen müssen eindeutig sein.')
            names.add(key)
            gives, receives = item.get('gives'), item.get('receives')
            if type(gives) is not bool or type(receives) is not bool or not (gives or receives):
                fail('Jede Person muss schenken, empfangen oder beides.')
            email = item.get('email', '')
            if not isinstance(email, str): fail('Ungültige E-Mail-Adresse.')
            if email:
                email = email_address(email)
                if email in emails: fail('E-Mail-Adressen müssen eindeutig sein.')
                emails.add(email)
            if gives and not email: fail('Schenkende Personen brauchen eine E-Mail-Adresse.')
            managers = item.get('managers', [])
            if not isinstance(managers, list) or any(type(i) is not int for i in managers) or len(set(managers)) != len(managers):
                fail('Ungültige Betreuung.')
            people.append({'name':name,'email':email,'gives':gives,'receives':receives,'managers':managers})
        for index, person in enumerate(people):
            if any(i < 0 or i >= len(people) or i == index or not people[i]['email'] for i in person['managers']):
                fail('Betreuende Personen müssen Konten aus dieser Runde sein.')
            if person['receives'] and not person['email'] and not person['managers']:
                fail('Empfangende Personen ohne E-Mail brauchen mindestens eine Betreuung.')
        raw_exclusions = payload.get('exclusions', [])
        if not isinstance(raw_exclusions, list) or len(raw_exclusions) > 10000:
            fail('Ungültige Ausschlüsse.')
        exclusions = set()
        for pair in raw_exclusions:
            if not isinstance(pair, list) or len(pair) != 2 or any(type(i) is not int or i < 0 or i >= len(people) for i in pair) or pair[0] == pair[1]:
                fail('Ungültige Ausschlüsse.')
            exclusions.add(tuple(pair))
        givers = [i for i,p in enumerate(people) if p['gives']]
        recipients = [i for i,p in enumerate(people) if p['receives']]
        allowed = {giver: {receiver for receiver in recipients if giver != receiver and (giver,receiver) not in exclusions and giver not in people[receiver]['managers']} for giver in givers}
        if balanced_assignment(givers, recipients, allowed) is None:
            fail('Keine ausgewogene Geschenkverteilung möglich. Rollen, Betreuung und Ausschlüsse prüfen.', 409)
        return people, exclusions

    @app.get('/api/flex/events')
    def flex_list():
        uid = user()
        rows = db().execute('SELECT DISTINCT e.id,e.title,e.date,e.drawn,e.owner FROM flex_events e LEFT JOIN flex_people p ON p.event=e.id WHERE (e.owner=? OR p.user_id=?) AND (e.expires IS NULL OR e.expires>?) ORDER BY e.created DESC', (uid,uid,int(time.time()))).fetchall()
        return jsonify(events=[dict(row) for row in rows])

    @app.post('/api/flex/events')
    def flex_create():
        uid = require_event_creator(); payload = data(); event_values = values(payload); people, exclusions = roster(payload)
        if db().execute('SELECT count(*) FROM flex_events WHERE owner=?',(uid,)).fetchone()[0] >= 30:
            fail('Maximal 30 Runden pro Konto.')
        event_id = secrets.token_urlsafe(16); conn = db(); conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute('INSERT INTO flex_events(id,owner,title,date,budget,invitation,retention,expires,created) VALUES(?,?,?,?,?,?,?,?,?)',(event_id,uid,*event_values,int(time.time())))
            ids=[]
            for person in people:
                account = ensure_user(person['email']) if person['email'] else None
                ids.append(conn.execute('INSERT INTO flex_people(event,user_id,name,gives,receives) VALUES(?,?,?,?,?)',(event_id,account,person['name'],person['gives'],person['receives'])).lastrowid)
            conn.executemany('INSERT INTO flex_managers VALUES(?,?,?)',[(event_id,ids[i],ids[m]) for i,p in enumerate(people) for m in p['managers']])
            conn.executemany('INSERT INTO flex_exclusions VALUES(?,?,?)',[(event_id,ids[a],ids[b]) for a,b in exclusions])
            conn.commit()
        except Exception:
            conn.rollback(); raise
        return jsonify(id=event_id)

    @app.get('/api/flex/events/<event_id>')
    def flex_view(event_id):
        row, member = row_event(event_id); uid = user(); organizer = row['owner'] == uid
        result = {key:row[key] for key in ('id','title','date','budget','invitation','retention','expires','drawn')}
        result['organizer'] = organizer; result['member_name'] = member['name'] if member else None
        result['gives'] = bool(member and member['gives'])
        managed = db().execute('SELECT DISTINCT r.id,r.name,r.wishes FROM flex_people r LEFT JOIN flex_managers m ON m.recipient=r.id LEFT JOIN flex_people manager ON manager.id=m.manager WHERE r.event=? AND r.receives=1 AND (r.user_id=? OR manager.user_id=?) ORDER BY r.id',(event_id,uid,uid)).fetchall()
        result['wishes'] = [dict(item) for item in managed]
        result['assignments'] = []
        if row['drawn'] and member and member['gives']:
            assigned = db().execute('SELECT r.id,r.name,r.wishes FROM flex_assignments a JOIN flex_people r ON r.id=a.receiver WHERE a.event=? AND a.giver=? ORDER BY r.id',(event_id,member['id'])).fetchall()
            result['assignments'] = [{'recipient':dict(item)} for item in assigned]
        if organizer:
            result['people'] = [dict(person) for person in db().execute("SELECT p.id,p.name,p.gives,p.receives,p.user_id,u.email,p.wishes<>'' AS wishes_filled FROM flex_people p LEFT JOIN users u ON u.id=p.user_id WHERE p.event=? ORDER BY p.id",(event_id,))]
            for person in result['people']:
                person['wishes_filled'] = bool(person['wishes_filled'])
            result['mail'] = [dict(mail) for mail in db().execute('SELECT user_id,kind,status,attempts,mailed FROM flex_mail WHERE event=? ORDER BY kind,user_id',(event_id,))]
        return jsonify(result)

    @app.post('/api/flex/events/<event_id>/wishes')
    def flex_wishes(event_id):
        row_event(event_id); uid=user(); payload=data(); person=payload.get('person')
        if type(person) is not int: fail('Ungültige Person.')
        authorized = db().execute('SELECT r.id FROM flex_people r LEFT JOIN flex_managers m ON m.recipient=r.id LEFT JOIN flex_people manager ON manager.id=m.manager WHERE r.event=? AND r.id=? AND r.receives=1 AND (r.user_id=? OR manager.user_id=?)',(event_id,person,uid,uid)).fetchone()
        if not authorized: fail('Wunschzettel nicht gefunden.',403)
        db().execute('UPDATE flex_people SET wishes=? WHERE id=?',(text(payload,'wishes',5000),person))
        return jsonify(ok=True)

    @app.post('/api/flex/events/<event_id>/invite')
    def flex_invite(event_id):
        if data().get('confirmed') is not True: fail('Bitte den Versand bestätigen.')
        conn=db(); conn.execute('BEGIN IMMEDIATE')
        try:
            row,_=row_event(event_id,True)
            if row['drawn']: fail('Die Runde wurde bereits ausgelost.',409)
            accounts=conn.execute('SELECT DISTINCT user_id FROM flex_people WHERE event=? AND user_id IS NOT NULL',(event_id,)).fetchall()
            queued=0
            for account in accounts:
                queued += conn.execute("INSERT INTO flex_mail(event,user_id,kind) VALUES(?,?,'invite') ON CONFLICT(event,user_id,kind) DO UPDATE SET status='queued',attempts=0,next_attempt=0 WHERE status='failed'",(event_id,account['user_id'])).rowcount
            conn.commit()
        except Exception: conn.rollback(); raise
        return jsonify(queued=queued)

    def draw_plan(event_id):
        people=db().execute('SELECT id,user_id,gives,receives FROM flex_people WHERE event=?',(event_id,)).fetchall()
        if any(p['gives'] and p['user_id'] is None for p in people): fail('Ein schenkendes Konto wurde gelöscht. Die Runde kann nicht ausgelost werden.',409)
        givers=[p['id'] for p in people if p['gives']]; recipients=[p['id'] for p in people if p['receives']]
        blocked={(p['giver'],p['receiver']) for p in db().execute('SELECT giver,receiver FROM flex_exclusions WHERE event=?',(event_id,))}
        blocked.update((p['manager'],p['recipient']) for p in db().execute('SELECT manager,recipient FROM flex_managers WHERE event=?',(event_id,)))
        allowed={giver:{receiver for receiver in recipients if giver != receiver and (giver,receiver) not in blocked} for giver in givers}
        return balanced_assignment(givers,recipients,allowed)

    @app.post('/api/flex/events/<event_id>/draw')
    def flex_draw(event_id):
        if data().get('confirmed') is not True: fail('Bitte die endgültige Auslosung bestätigen.')
        conn=db(); conn.execute('BEGIN IMMEDIATE')
        try:
            row,_=row_event(event_id,True)
            if row['drawn']: fail('Die Runde wurde bereits ausgelost.',409)
            if row['invalidated']: fail('Ein Konto wurde gelöscht. Die Runde kann nicht ausgelost werden.',409)
            assignment=draw_plan(event_id)
            if assignment is None: fail('Keine ausgewogene Geschenkverteilung möglich.',409)
            conn.executemany('INSERT INTO flex_assignments(event,giver,receiver) VALUES(?,?,?)',[(event_id,giver,receiver) for receiver,giver in assignment.items()])
            now=int(time.time()); conn.execute('UPDATE flex_events SET drawn=? WHERE id=?',(now,event_id))
            accounts=conn.execute('SELECT DISTINCT user_id FROM flex_people WHERE event=? AND user_id IS NOT NULL',(event_id,)).fetchall()
            conn.executemany("INSERT INTO flex_mail(event,user_id,kind) VALUES(?,?,'draw')",[(event_id,a['user_id']) for a in accounts])
            conn.commit()
        except Exception: conn.rollback(); raise
        return jsonify(ok=True)

    @app.post('/api/flex/events/<event_id>/retry-mail')
    def flex_retry(event_id):
        if data().get('confirmed') is not True: fail('Bitte den erneuten Versand bestätigen.')
        row_event(event_id,True)
        changed=db().execute("UPDATE flex_mail SET status='queued',attempts=0,next_attempt=0 WHERE event=? AND kind='draw' AND status='failed'",(event_id,)).rowcount
        if not changed: fail('Keine fehlgeschlagenen Auslosungsnachrichten.',409)
        return jsonify(queued=changed)

    @app.post('/api/flex/events/<event_id>/delete')
    def flex_delete(event_id):
        row_event(event_id,True)
        if data().get('confirm') not in ('LÖSCHEN','DELETE'): fail('Bitte LÖSCHEN bestätigen.')
        db().execute('DELETE FROM flex_events WHERE id=?',(event_id,))
        return jsonify(ok=True)

    def drain(limit=100):
        processed=0
        for _ in range(limit):
            conn=db(); conn.execute('BEGIN IMMEDIATE')
            try:
                now=int(time.time())
                job=conn.execute("SELECT q.*,e.title FROM flex_mail q JOIN flex_events e ON e.id=q.event WHERE q.status='queued' AND q.next_attempt<=? AND q.user_id IS NOT NULL AND (e.expires IS NULL OR e.expires>?) ORDER BY q.next_attempt LIMIT 1",(now,now)).fetchone()
                if not job: conn.rollback(); break
                language=mail_language(job['user_id'])
                if job['kind']=='invite':
                    subject=translate('Einladung: ',language)+job['title']; intro='Du bist zu einer flexiblen Geschenkverteilung eingeladen. Wünsche und Rollen findest du nur in deinem Konto. Zugang gilt 31 Tage.'
                else:
                    subject=translate('Ausgelost: ',language)+job['title']; intro='Die flexible Geschenkverteilung ist ausgelost. Deine Aufgaben findest du nur in deinem Konto. Zugang gilt 31 Tage.'
                sent=send_link(job['user_id'],subject,intro,31*86400,language=language,path='/static/flex/index.html')
                attempts=job['attempts']+1; status='submitted' if sent else ('failed' if attempts>=8 else 'queued')
                delay=min(86400,60*2**min(attempts,10))
                conn.execute('UPDATE flex_mail SET status=?,attempts=?,next_attempt=?,mailed=? WHERE event=? AND user_id=? AND kind=?',(status,attempts,now+delay,now,job['event'],job['user_id'],job['kind']))
                conn.commit(); processed+=1
            except Exception: conn.rollback(); raise
        return processed

    app.extensions['flex_drain_mail'] = drain


def tombstone_account(conn, uid):
    conn.execute('DELETE FROM flex_events WHERE owner=?',(uid,))
    conn.execute('UPDATE flex_events SET invalidated=1 WHERE id IN (SELECT event FROM flex_people WHERE user_id=?)',(uid,))
    conn.execute('DELETE FROM flex_people WHERE user_id=?',(uid,))


def cleanup(conn, now):
    return conn.execute('DELETE FROM flex_events WHERE expires IS NOT NULL AND expires<?',(now,)).rowcount
