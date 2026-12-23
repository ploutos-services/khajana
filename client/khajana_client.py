"""A caller of khajana, in one file with no other library. Copy it into an application, or call the same addresses without it.

    from khajana_client import Khajana, Keep, REMOVE, thing

    k = Khajana('https://khajana.example', key, person='asha')
    k.describe('lamp', {'identity': ['id'], 'fields': {'id': 'text', 'room': 'text', 'watts': 'number(2)'}})
    k.save(thing('lamp', {'id': 'porch', 'room': 'porch', 'watts': 9}))
    k.ask('select room, sum(watts) as watts from lamp group by room')['rows']
    k.change('lamp', {'id': 'porch'}, lambda lamp: {'watts': lamp['watts'] + 1})     # asked again when somebody else was first

    readings = Keep(k, '/var/lib/rooms/readings.sqlite', refused=print)              # for what never changes
    readings.keep('reading', [{'sensor': 'hall', 'at': '2026-12-01T10:00:00Z', 'value': 20.5}])

An application hears back in three cases: Malformed, what it said makes no sense; Clash, somebody else changed the same thing;
Away, khajana or its database does not answer. keep() returns at once, and what is kept is sent until khajana has it.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import socket
import sqlite3
import ssl
import threading
import time
import urllib.parse
import uuid

log = logging.getLogger('khajana_client')
REMOVE = object()


class NotSaved(Exception):
    """why holds a line for each thing: its place, kind, which, reason and code."""
    def __init__(self, why, status=0):
        super().__init__('; '.join(f"{w['kind']} {w.get('which')}: {w['reason']}" if w.get('kind') else str(w.get('reason')) for w in why))
        self.why, self.status = why, status
        self.code = why[0].get('code') if why else None


class Malformed(NotSaved):
    """What was said makes no sense, or this program may not say it. Sending it again does not help."""


class Clash(NotSaved):
    """Somebody else changed the same thing: why[0]['now'] is what is there, and why[0]['mark'] its mark."""


class Away(NotSaved):
    """No answer. saved is False when nothing was saved, and None when that is not known."""
    def __init__(self, why, status=0, saved=False):
        super().__init__(why, status)
        self.saved = saved


class Full(Exception):
    """The file of what waits is as large as it may be: this was not kept."""


def thing(kind, fields, mark=None, remove=False, whole=False):
    """whole: these are all its fields, and one left out is empty now."""
    return {'kind': kind, 'thing': fields, **({'mark': mark} if mark is not None else {}), **({'remove': True} if remove else {}),
            **({'whole': True} if whole else {})}


class Khajana:
    def __init__(self, address, key, person=None, timeout=75, tries=4):
        """address: https://name, http://host:port or unix:/path; or a list of them, khajana's workers, of which any will do.
        tries: how often a save whose answer was lost is sent."""
        self.workers = [address] if isinstance(address, str) else list(address)
        self.key, self.person, self.timeout, self.tries = key, person, timeout, tries
        self.last = 0                                           # the worker that answered last

    # ── one request ──
    def _connection(self, address):
        if address.startswith('unix:'):
            c = http.client.HTTPConnection('khajana', timeout=self.timeout)
            c.sock = socket.socket(socket.AF_UNIX)
            c.sock.settimeout(self.timeout)
            c.sock.connect(address[5:])
            return c
        u = urllib.parse.urlsplit(address)
        if u.scheme not in ('http', 'https'):
            raise ValueError(f'{address!r} is not https://name, http://host:port or unix:/path')
        soon = min(self.timeout, 5)                             # a machine that is gone says nothing; the answer may take longer
        c = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=soon, context=ssl.create_default_context()) \
            if u.scheme == 'https' else http.client.HTTPConnection(u.hostname, u.port or 80, timeout=soon)
        c.connect()
        c.sock.settimeout(self.timeout)
        return c

    def _turn(self):
        """Every worker once, the one that answered last first."""
        return [(self.last + n) % len(self.workers) for n in range(len(self.workers))]

    def request(self, method, path, body=None, person=None):
        """For what may be asked twice, which is everything but a save."""
        for i in (turn := self._turn()):
            try:
                said = self._one(self.workers[i], method, path, body, person)
                self.last = i
                return said
            except Away:
                if i == turn[-1]:
                    raise

    def _one(self, address, method, path, body=None, person=None):
        head = {'X-Khajana-Key': self.key, 'Content-Type': 'application/json'}
        if person or self.person:
            head['X-Khajana-Person'] = person or self.person
        text = None if body is None else json.dumps(body, default=str)
        c = None
        try:
            c = self._connection(address)
            c.request(method, path, text, head)
            r = c.getresponse()
            status, raw = r.status, r.read()
        except (OSError, http.client.HTTPException) as e:
            raise Away([{'reason': f'khajana does not answer: {type(e).__name__}: {e}', 'code': 'away'}], saved=None) from e
        finally:
            if c:
                c.close()
        try:
            said = json.loads(raw)
        except ValueError:
            said = None
        if not isinstance(said, dict):                          # a proxy's own page, while khajana behind it is away
            raise (Malformed if 400 <= status < 500 else Away)([{'reason': f'{status}, and no answer of khajana', 'code': 'away'}], status, **(
                {} if 400 <= status < 500 else {'saved': None}))
        if status == 200:
            return said
        why = said.get('why') or [{'reason': said.get('refused') or f'khajana answered {status}', 'code': said.get('code')}]
        if status == 409:
            raise Clash(why, status)
        if status >= 500:
            raise Away(why, status, said.get('saved'))
        raise Malformed(why, status)

    # ── what there is to say ──
    def describe(self, kind, said):
        return self.request('PUT', f'/v1/kinds/{kind}', said)

    def save(self, *things, all=None, each=False, id=None, person=None):
        """Every save has an id, so one whose answer was lost is sent again and counts once. each: every thing on its own; the
        answer's refused names those that were not saved."""
        body = {'things': list(things), 'id': id or uuid.uuid4().hex, **({'all': all} if all else {}), **({'each': True} if each else {})}
        unknown = False                                         # whether an earlier try may have been saved
        for n in range(self.tries):
            held, no, again = None, None, False
            for i in self._turn():
                try:
                    said = self._one(self.workers[i], 'POST', '/v1/save', body, person)
                except Away as e:
                    unknown, again, no = unknown or e.saved is None, again or e.code == 'busy', e
                    continue
                if not said.get('held'):
                    self.last = i
                    return said
                held = held or said                             # it waits there; perhaps another worker reaches the database
            if held:
                return held
            if n + 1 == self.tries or not (unknown or again):
                raise Away(no.why, no.status, None if unknown else False) from no
            time.sleep(min(.2 * 4 ** n, 5))

    def get(self, kind, person=None, **question):
        return self.request('POST', '/v1/get', {'kind': kind, **question}, person)

    def one(self, kind, which, person=None, **question):
        """The thing and its mark, or None and None."""
        found = self.get(kind, person, which=which, **question)['things']
        return (found[0]['thing'], found[0]['mark']) if found else (None, None)

    def ask(self, sql, person=None, at=None, age_ok=None, if_away=None, limit=None, **values):
        """A question in SQL. Each :name in it is one of values. The answer's more says there are rows beyond these."""
        body = {'sql': sql, 'with': values, 'at': at, 'age_ok': age_ok, 'if_away': if_away, 'limit': limit}
        return self.request('POST', '/v1/ask', {k: v for k, v in body.items() if v is not None}, person)

    def change(self, kind, which, decide, person=None, tries=8):
        """decide is given the thing as it is, or None, and answers the fields to save, REMOVE, or None for nothing. It is asked
        again when somebody else was first, so it only decides, and does nothing else."""
        for n in range(tries):
            now, mark = self.one(kind, which, person)
            said = decide(now)
            if said is None or said is REMOVE and now is None:
                return now
            try:
                r = self.save(thing(kind, which, mark, remove=True) if said is REMOVE else thing(kind, {**said, **which}, mark), person=person)
                if said is REMOVE:
                    return None
                if not r['things'][0].get('already'):           # else somebody saved the very same meanwhile: 4 + 1, twice, is not 5
                    return self.one(kind, which, person)[0]
                if n + 1 == tries:
                    raise Clash([{'kind': kind, 'which': which, 'reason': 'somebody else changed it each time', 'code': 'clash'}])
            except Clash:
                if n + 1 == tries:
                    raise
            time.sleep(.02 * 2 ** min(n, 6) * (1 + uuid.uuid4().int % 100 / 100))


class Keep:
    """For things that never change. Each is in a file on the disk before keep() returns, and is sent, in order within its kind,
    until khajana has it. refused(kind, thing, why) is told of one khajana will never take; it leaves the file when that returns,
    so after a crash it may be told twice. A kind not described, or not this program's, is nobody's reading at fault: it waits,
    and state() says so. What waits here is in no answer of khajana's: a thing a rule reads back before it acts is for save()."""
    WAITS = ('not_described', 'not_allowed', 'away', 'busy', 'unsure', 'failed')

    def __init__(self, khajana, file, refused, most_bytes=256 * 2**20, batch=500, longest_wait=60):
        self.k, self.refused, self.batch, self.longest = khajana, refused, batch, longest_wait
        self.lock, self.wake, self.stop = threading.RLock(), threading.Event(), False
        self.why = {}                                           # by kind: why it waits
        self.db = sqlite3.connect(file, check_same_thread=False, isolation_level=None, timeout=30)
        os.chmod(file, 0o600)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS waits (n INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, thing TEXT NOT NULL, '
                        'at REAL NOT NULL)')
        self.db.execute('CREATE INDEX IF NOT EXISTS by_kind ON waits (kind, n)')
        self.db.execute(f"PRAGMA max_page_count={max(most_bytes // self.db.execute('PRAGMA page_size').fetchone()[0], 16)}")
        self.thread = threading.Thread(target=self._work, name='khajana-keep', daemon=True)
        self.thread.start()

    def keep(self, kind, things):
        rows = [(kind, json.dumps(t, default=str), time.time()) for t in things]
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                self.db.executemany('INSERT INTO waits (kind, thing, at) VALUES (?,?,?)', rows)
                self.db.execute('COMMIT')
            except BaseException as e:
                if self.db.in_transaction:
                    self.db.execute('ROLLBACK')
                if isinstance(e, sqlite3.OperationalError) and 'full' in str(e):
                    raise Full(f'{len(rows)} {kind} not kept: {e}') from e
                raise
        self.wake.set()

    def state(self):
        with self.lock:
            n, oldest = self.db.execute('SELECT count(*), min(at) FROM waits').fetchone()
        return {'waiting': n, 'oldest_seconds': round(time.time() - oldest, 1) if oldest else 0, 'why': dict(self.why)}

    def wait(self, seconds):
        """Until everything has gone; whether it has."""
        end = time.monotonic() + seconds
        while self.state()['waiting'] and time.monotonic() < end:
            self.wake.set()
            time.sleep(.05)
        return not self.state()['waiting']

    def close(self):
        """What still waits is sent after the next start."""
        self.stop = True
        self.wake.set()
        self.thread.join(self.k.timeout + 5)
        with self.lock:
            self.db.close()

    def _work(self):
        pause = 0
        while not self.stop:
            self.wake.wait(pause or None)
            self.wake.clear()
            if self.stop:
                return
            try:
                pause = 0 if self._send() else min(max(pause * 2, 1), self.longest)
            except Exception:                                   # such as refused() failing: what it was told of stays
                log.exception('sending what is kept failed')
                pause = min(max(pause * 2, 1), self.longest)

    def _send(self):
        """Everything that waits. False when something still does."""
        with self.lock:
            kinds = [r[0] for r in self.db.execute('SELECT DISTINCT kind FROM waits')]
        clean = True
        for kind in kinds:
            many = self.batch
            while not self.stop:
                with self.lock:
                    rows = self.db.execute('SELECT n, thing FROM waits WHERE kind = ? ORDER BY n LIMIT ?', (kind, many)).fetchall()
                if not rows:
                    self.why.pop(kind, None)
                    break
                try:
                    no = self.k.save(*[thing(kind, json.loads(t)) for _, t in rows], each=True).get('refused', [])
                except Malformed as e:
                    if e.status == 413 and len(rows) > 1:       # too much for one request
                        many = max(len(rows) // 2, 1)
                        continue
                    if e.status != 413:
                        self.why[kind], clean = str(e), False
                        break
                    no = [{'place': 0, 'reason': str(e), 'code': 'malformed'}]
                except Away as e:
                    self.why[kind] = str(e)
                    return False                                # khajana itself is away, for every kind
                later = {w['place'] for w in no if w.get('code') in self.WAITS}
                for w in no:
                    if w['place'] not in later:
                        self.refused(kind, json.loads(rows[w['place']][1]), w)
                with self.lock:
                    self.db.executemany('DELETE FROM waits WHERE n = ?', [(n,) for i, (n, _) in enumerate(rows) if i not in later])
                if later:
                    self.why[kind], clean = next(w['reason'] for w in no if w['place'] in later), False
                    break
        return clean
