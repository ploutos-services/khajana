#!/usr/bin/env python3
"""EVERY PROMISE OF khajana, THROUGH ITS API, with a made-up application.

    venv/bin/python tests/run.py

First on a stand-in that is no database, then on a PostgreSQL of its own with a copy following it, under a temporary
folder, stopped and started here. Touches no store and no service of this box. Every name in it is made up.
"""
import concurrent.futures
import contextlib
import fcntl
import glob
import hashlib
import http.client
import json
import os
import random
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), '..'))
sys.path[:0] = [ROOT, os.path.dirname(__file__)]
PG = sorted(glob.glob(f"/usr/lib/postgresql/{os.environ.get('TEST_POSTGRES', '*')}/bin"), key=lambda p: int(p.split('/')[-2]))[-1]
MANIFEST = os.path.exists(f'{ROOT}/service.json')           # a deployment's own; the published tree has none
bad = good = 0


def check(what, ok, got=''):
    global bad, good
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f'  FAIL {what}: {str(got)[:500]}', flush=True)


_ports, _taken = None, set()


def port():
    """One that nothing takes before it is used, which may be seconds later: it is below those the system gives to connections, and
    kept by a lock, until this process ends, from every other part and every other run of these tests."""
    global _ports
    if _ports is None:
        _ports = open(f'{tempfile.gettempdir()}/khajana-test-ports-{os.getuid()}', 'w')
    with open('/proc/sys/net/ipv4/ip_local_port_range') as f:
        most = int(f.read().split()[0])
    while True:
        p = random.randrange(max(1024, most - 12000), most)
        if p in _taken:
            continue
        try:
            fcntl.lockf(_ports, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, p)
            with socket.socket() as s:
                s.bind(('127.0.0.1', p))
        except OSError:
            continue
        _taken.add(p)
        return p


KEYS = {n: secrets.token_hex(24) for n in ('office', 'sensors', 'auditor', 'visitor', 'blind', 'check', 'reader')}
PROGRAMS = {'programs': {
    'office': {'save': ['investor', 'device', 'part', 'note'], 'get': ['investor', 'device', 'part', 'note', 'reading'],
               'describe': ['investor', 'device', 'part', 'note']},
    'sensors': {'save': ['reading', 'device'], 'get': ['reading', 'device'], 'describe': ['reading']},
    'auditor': {'looked': True}, 'visitor': {'save': ['device'], 'get': ['part']},
    'reader': {'get': ['device', 'part'], 'ask': False},
    'check': {k: ['khajana_check'] for k in ('save', 'get', 'describe')},
    'blind': {'save': ['secret', 'reading'], 'describe': ['secret', 'wide']}}}
for n, k in KEYS.items():
    PROGRAMS['programs'][n]['key_sha256'] = hashlib.sha256(k.encode()).hexdigest()

INVESTOR = {'identity': ['number'], 'fields': {'number': 'text', 'name': 'text', 'since': 'date'}}
DEVICE = {'identity': ['id'], 'fields': {'id': 'text', 'name': 'text', 'room': 'text', 'watts': 'number', 'on': 'flag',
                                         'more': 'json', 'seen': 'time'}, 'clear': True}
PART = {'identity': ['device', 'n'], 'fields': {'device': 'text', 'n': 'whole', 'what': 'text'}}
READING = {'identity': ['sensor', 'at'], 'fields': {'sensor': 'text', 'at': 'time', 'value': 'number', 'more': 'json'},
           'write_once': True, 'clear': True, 'clear_by': 'at'}


class Api:
    def __init__(self, p):
        self.port = p

    def ask(self, method, path, body=None, who='office', person=None, raw=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=60)
        h = {'X-Khajana-Key': KEYS.get(who, 'nobody')}
        if person:
            h['X-Khajana-Person'] = person
        c.request(method, path, raw if raw is not None else None if body is None else json.dumps(body), h)
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        return r.status, json.loads(text) if raw is None else text

    def save(self, *things, who='office', person=None, **more):
        return self.ask('POST', '/v1/save', {'things': list(things), **more}, who, person)

    def get(self, kind, who='office', person=None, **q):
        return self.ask('POST', '/v1/get', {'kind': kind, **q}, who, person)

    def one(self, kind, who='office', **which):
        s, a = self.get(kind, who, which=which)
        return (a['things'][0]['thing'], a['things'][0]['mark']) if s == 200 and a['things'] else (None, None)


def T(kind, mark=None, remove=False, **thing):
    return {'kind': kind, 'thing': thing, **({'mark': mark} if mark else {}), **({'remove': True} if remove else {})}


def now():
    return datetime.now(timezone.utc)


def iso(t):
    return t.isoformat()


def names(a, field='id'):
    return [t['thing'][field] for t in a['things']] if 'things' in a else a


def describe(a):
    for who, kind, said in (('office', 'investor', INVESTOR), ('office', 'device', DEVICE), ('office', 'part', PART),
                            ('sensors', 'reading', READING)):
        s, r = a.ask('PUT', f'/v1/kinds/{kind}', said, who)
        check(f'{kind} is described', s == 200, r)


def meaning(a):
    """Save and get, as the design's tables say them. The same on any bottom."""
    describe(a)
    # ── a save, the same again, a change ──
    s, r = a.save(T('device', id='lamp', name='Lamp', room='hall', watts=9.50))
    check('a new thing is saved', s == 200 and r['saved'] and r['added'] == 1, r)
    d, m = a.one('device', id='lamp')
    check('get gives every field, a field never saved being empty', d == {
        'id': 'lamp', 'name': 'Lamp', 'room': 'hall', 'watts': 9.5, 'on': None, 'more': None, 'seen': None}, d)
    s, r = a.save(T('device', m, id='lamp', name='Lamp', room='hall', watts='9.5'))
    check('the same content adds nothing', s == 200 and r['added'] == 0, r)
    s, r = a.save(T('device', m, id='lamp', room='porch'))
    check('a change is saved', s == 200 and r['added'] == 1, r)
    s, h = a.get('device', which={'id': 'lamp'}, history=True)
    check('the new row holds only what changed', [x['change'] for x in h['history']] ==
          [{'name': 'Lamp', 'room': 'hall', 'watts': 9.5}, {'room': 'porch'}], h)
    d, m2 = a.one('device', id='lamp')
    check('a field not sent is unchanged', d['name'] == 'Lamp' and d['room'] == 'porch', d)
    s, r = a.save(T('device', m2, id='lamp', room=None))
    d, m3 = a.one('device', id='lamp')
    check('a field sent empty is empty', s == 200 and d['room'] is None and d['name'] == 'Lamp', d)
    # ── two people ──
    s, r = a.save(T('device', m2, id='lamp', name='Mine'))
    check('somebody else changed it: not saved, with what is there now', s == 409 and r['saved'] is False
          and r['why'][0]['now']['room'] is None and r['why'][0]['mark'] == m3, r)
    s, r = a.save(T('device', id='lamp', name='Unmarked'))
    check('different, and no mark: not saved', s == 409 and a.one('device', id='lamp')[0]['name'] == 'Lamp', r)
    s, r = a.save(T('device', '1', id='ghost', name='x'))
    check('a mark for a thing that is not there: not saved', s == 409, r)
    # ── an answer that was lost ──
    s, r = a.save(T('device', m2, id='lamp', room=None))
    check('the same save again is saved, and adds nothing', s == 200 and r['added'] == 0, r)
    a.save(T('device', m3, id='lamp', room='attic'), who='sensors')
    s, r = a.save(T('device', m2, id='lamp', room=None))
    check('… also after somebody else\'s change, which stays', s == 200 and r['added'] == 0
          and a.one('device', id='lamp')[0]['room'] == 'attic', r)
    s, r = a.save(T('device', id='lamp', name='Lamp', room='hall', watts=9.5))
    check('… also a first save, which has no mark', s == 200 and r['added'] == 0 and a.one('device', id='lamp')[0]['room'] == 'attic', r)
    s, r = a.save(T('device', m2, id='lamp', room=None), who='sensors')
    check('but not another program\'s', s == 409, r)
    # ── removed, and back ──
    _, m = a.one('device', id='lamp')
    check('a removal without the mark is refused', a.save(T('device', remove=True, id='lamp'))[0] == 409)
    s, r = a.save(T('device', m, True, id='lamp'))
    check('a removal is saved', s == 200 and r['added'] == 1 and a.one('device', id='lamp') == (None, None), r)
    check('a removal again is saved, and adds nothing', a.save(T('device', m, True, id='lamp'))[1].get('added') == 0)
    s, r = a.save(T('device', m, id='lamp', name='Late'))
    check('a change to a removed thing is refused', s == 409 and 'removed' in r['why'][0]['reason'], r)
    s, r = a.save(T('device', id='lamp', room='cellar'))
    d, _ = a.one('device', id='lamp')
    check('saved again it goes on from its last state', s == 200 and (d['name'], d['room'], d['watts']) == ('Lamp', 'cellar', 9.5), d)
    s, r = a.save(T('device', id='lamp', room='cellar'))
    check('… and that save again adds nothing', s == 200 and r['added'] == 0, r)
    s, h = a.get('device', which={'id': 'lamp'}, history=True)
    check('its history is whole', [x['removed'] for x in h['history']].count(True) == 1 and len(h['history']) == 6, h)
    # ── the mark of what the caller knows, never a newer one ──
    a.save(T('device', id='m', name='M', room='hall'))
    a.save(T('device', '1', id='m', room='porch'))
    a.save(T('device', '2', id='m', watts=5), who='sensors')
    s, r = a.save(T('device', '1', id='m', room='porch'))
    check('a repeated save answers with its own mark', s == 200 and r['things'][0]['mark'] in ('1', '2'), r)
    s, r = a.save(T('device', r['things'][0]['mark'], id='m', watts=6))
    check('… so the next save does not go over a change not seen', s == 409, r)
    s, r = a.save(T('device', '2', id='m', name='M'))
    check('nothing new with an old mark: the old mark', s == 200 and r['things'][0]['mark'] == '2', r)
    check('… and says it was so already', r['things'][0].get('already') is True and 'already' not in
          a.save(T('device', a.one('device', id='m')[1], id='m', name='M'))[1]['things'][0], r)
    check('nothing new and no mark: no mark', a.save(T('device', id='m', name='M'))[1]['things'][0]['mark'] is None)
    # ── a save with an id of its own ──
    first = [T('device', id='i', name='I')]
    s, r1 = a.save(*first, id='one')
    a.save(T('device', '1', True, id='i'))
    s, r = a.save(*first, id='one')
    check('with an id, a first save sent again does not bring back what was removed', s == 200 and r == r1 and a.one('device', id='i') == (None, None), r)
    check('an id is of one save', a.save(T('device', id='other', name='I'), id='one')[0] == 422)
    a.save(T('part', device='i', n=1, what='x'))
    mark = a.get('part', where=[['device', '=', 'i']])[1]['mark']
    whole = {'all': [{'kind': 'part', 'where': {'device': 'i'}, 'mark': mark}], 'id': 'two'}
    a.save(T('part', device='i', n=2, what='y'), **whole)
    a.save(T('part', '1', device='i', n=2, what='z'))
    s, r = a.save(T('part', device='i', n=2, what='y'), **whole)
    check('… and a whole list sent again is saved after somebody else\'s change', s == 200 and
          [t['thing']['what'] for t in a.get('part', where=[['device', '=', 'i']])[1]['things']] == ['z'], r)
    m = a.get('part', where=[['device', '=', 'i']])[1]['mark']
    a.save(all=[{'kind': 'part', 'where': {'device': 'i'}, 'mark': m, 'empty_is_meant': True}])
    # ── json fields ──
    a.save(*[T('device', id=f'j{n}', more=v) for n, v in enumerate(('words', '1', 1, {'a': None}, None, [1]))])
    j = lambda op, v: names(a.get('device', where=[['id', 'in', [f'j{n}' for n in range(6)]], ['more', op, v]])[1])      # noqa: E731
    check('json compares as json', (j('=', 'words'), j('=', 1), j('=', '1'), j('=', None), j('=', {'a': None})) ==
          (['j0'], ['j2'], ['j1'], ['j4'], ['j3']), (j('=', 'words'), j('=', 1), j('=', '1'), j('=', None), j('=', {'a': None})))
    # ── true is not 1 ──
    a.save(T('device', id='odd', more={'a': True, 'n': 1.10}))
    _, m = a.one('device', id='odd')
    check('1 is a change from true', a.save(T('device', m, id='odd', more={'a': 1, 'n': 1.1}))[1].get('added') == 1)
    # ── many, together or not at all ──
    s, r = a.save(T('part', device='lamp', n=1, what='bulb'), T('device', id='lamp', room='no'), T('part', device='lamp', n=2, what='cord'))
    check('one refused, none saved', s == 409 and a.get('part')[1]['things'] == [], r)
    s, r = a.save(*[T('part', device='lamp', n=n, what=w) for n, w in ((1, 'bulb'), (2, 'cord'), (10, 'plug'))], T('part', device='fan', n=1, what='blade'))
    check('many of several things are saved together', s == 200 and r['added'] == 4, r)
    # ── "these are all there are" ──
    s, l = a.get('part', where=[['device', '=', 'lamp']])
    all_of = lambda mark, **k: {'all': [{'kind': 'part', 'where': {'device': 'lamp'}, 'mark': mark, **k}]}      # noqa: E731
    s, r = a.save(T('part', device='lamp', n=1, what='led'), T('part', device='lamp', n=2, what='cord'), **all_of(l['mark']))
    s2, l2 = a.get('part', where=[['device', '=', 'lamp']])
    check('all there are: changed, kept, and the rest removed', s == 200 and [(t['thing']['n'], t['thing']['what']) for t in l2['things']]
          == [(1, 'led'), (2, 'cord')], (r, l2))
    check('… and no other device\'s', len(a.get('part', where=[['device', '=', 'fan']])[1]['things']) == 1)
    s, r = a.save(T('part', device='lamp', n=1, what='led'), T('part', device='lamp', n=2, what='cord'), **all_of(l['mark']))
    check('… sent again it is saved, and adds nothing', s == 200 and r['added'] == 0, r)
    s, r = a.save(T('part', device='lamp', n=1, what='old'), **all_of(l['mark']))
    check('a list that changed since: not saved', s == 409 and 'list changed' in r['why'][0]['reason'], r)
    s, r = a.save(T('part', device='lamp', n=1, what='old'), **all_of(None))
    check('a list without its mark: not saved', s == 409, r)
    s, r = a.save(**all_of(l2['mark']))
    check('an empty list is refused', s == 409 and 'empty' in r['why'][0]['reason'], r)
    s, r = a.save(**all_of(l2['mark'], empty_is_meant=True))
    check('… unless it is meant', s == 200 and r['added'] == 2 and not a.get('part', where=[['device', '=', 'lamp']])[1]['things'], r)
    check('a thing outside the list is refused in it', a.save(T('part', device='fan', n=1, what='x'), **all_of(None))[0] == 422)
    # ── write-once ──
    base = datetime(2026, 5, 1, tzinfo=timezone.utc)
    rd = lambda n, v, s='t1', **k: T('reading', sensor=s, at=iso(base + timedelta(minutes=n)), value=v, **k)      # noqa: E731
    s, r = a.save(*[rd(n, 20 + n, s) for n in range(5) for s in ('t1', 't2')], who='sensors')
    check('readings are saved', s == 200 and r['added'] == 10, r)
    s, r = a.save(T('reading', sensor='t1', at='2026-04-30T20:00:00-04:00', value='20.0'), who='sensors')
    check('the same reading in another zone and form adds nothing', s == 200 and r['added'] == 0, r)
    s, r = a.save(rd(0, 99), who='sensors')
    check('the same reading with other content is refused', s == 409 and 'write-once' in r['why'][0]['reason'], r)
    check('a write-once thing is not removed', a.save(T('reading', '1', True, sensor='t1', at=iso(base)), who='sensors')[0] == 422)
    # ── questions ──
    s, l = a.get('reading', newest_for=['sensor'], order=['-at'])
    check('the newest for each', sorted((t['thing']['sensor'], t['thing']['value']) for t in l['things']) == [('t1', 24), ('t2', 24)], l)
    s, l = a.get('reading', where=[['sensor', '=', 't1'], ['at', '<', iso(base + timedelta(minutes=3))]], order=['-at'], limit=1)
    check('the last before a time', s == 200 and l['things'][0]['thing']['value'] == 22 and l['more'], l)
    a.save(*[T('device', id=i, name=n, watts=w, on=o, seen=t) for i, n, w, o, t in (
        ('a', 'Alpha fan', 10, True, iso(base)), ('b', 'beta', 9, False, None), ('c', 'Fanfare', 100.25, True, iso(base + timedelta(days=1))))])
    q = lambda *w, **k: names(a.get('device', where=[['id', 'in', ['a', 'b', 'c']], *w], order=k.pop('order', ['id']), **k)[1])      # noqa: E731
    check('numbers compare as numbers', q(['watts', '>', 9], order=['watts']) == ['a', 'c'], q(['watts', '>', 9]))
    check('contains', q(['name', 'contains', 'FAN']) == ['a', 'c'], q(['name', 'contains', 'FAN']))
    check('flag, empty, not', (q(['on', '=', False]), q(['seen', '=', None]), q(['name', '!=', 'beta'])) == (['b'], ['b'], ['a', 'c']))
    check('empty ones come last, both ways', (q(order=['seen']), q(order=['-seen'])) == (['a', 'c', 'b'], ['c', 'a', 'b']), q(order=['seen']))
    check('limit and skip', q(limit=1, skip=1) == ['b'])
    # ── as it stood ──
    t0 = now()
    time.sleep(.02)
    _, m = a.one('device', id='a')
    a.save(T('device', m, id='a', name='Renamed'))
    check('as it stood at a time', a.get('device', which={'id': 'a'}, at=iso(t0))[1]['things'][0]['thing']['name'] == 'Alpha fan')
    check('… and now', a.one('device', id='a')[0]['name'] == 'Renamed')
    check('nothing stood before it was saved', a.get('device', which={'id': 'a'}, at=iso(t0 - timedelta(days=1)))[1]['things'] == [])
    # ── exact numbers, and what is malformed ──
    big = '12345678901234567890.123456789'
    a.save(T('device', id='exact', watts=big))
    raw = a.ask('POST', '/v1/get', who='office', raw=json.dumps({'kind': 'device', 'which': {'id': 'exact'}}))[1]
    check('a number is exact', big in raw, raw)
    for what, thing in (('no such field', T('device', id='z', colour='red')), ('no identity', T('device', name='z')),
                        ('text for a number', T('device', id='z', watts='many')), ('a time without its zone', T('device', id='z', seen='2026-01-01T00:00')),
                        ('no such kind', T('planet', id='z')), ('a text no database keeps', T('device', id='z', name='a\x00b'))):
        s, r = a.save(thing)
        check(f'{what} is refused with a reason', (s in (422, 403)) and (r.get('refused') or r['why'][0]['reason']), (s, r))
    check('not JSON', a.ask('POST', '/v1/save', raw='{')[0] == 422)
    deep = '[' * 990 + ']' * 990
    for what, method, path, raw in (
            ('things not a list', 'POST', '/v1/save', '{"things":5}'), ('a mark that is no number', 'POST', '/v1/save', '{"things":[{"kind":"device","thing":{"id":"a"},"mark":"²"}]}'),
            ('5,000 digits', 'POST', '/v1/save', '{"things":[{"kind":"device","thing":{"id":"q","watts":' + '9' * 5000 + '}}]}'),
            ('half a letter', 'POST', '/v1/get', '{"kind":"\\ud800"}'), ('an empty letter', 'POST', '/v1/get', '{"kind":"investor","which":{"number":"\\u0000"}}'),
            ('a list that identifies', 'PUT', '/v1/kinds/wide', '{"identity":[["a"]],"fields":{"a":"text"}}'),
            ('33 that identify', 'PUT', '/v1/kinds/wide', json.dumps({'identity': [f'f{n}' for n in range(33)], 'fields': {f'f{n}': 'text' for n in range(33)}})),
            ('limit 0', 'POST', '/v1/get', '{"kind":"device","limit":0}')):
        s, r = a.ask(method, path, raw=raw, who='blind' if 'kinds' in path else 'office')
        check(f'{what}: refused, not failed', s == 422, (s, r))
    s, r = a.ask('POST', '/v1/save', raw='{"things":[{"kind":"device","thing":{"id":"deep","more":' + deep + '}}]}')
    check('json nested very deep: kept or refused, not failed', s in (200, 422), (s, r))
    check('a clash nobody has', a.ask('POST', f'/v1/clashed/{10**30}/seen')[0] == 404)
    check('quotes and SQL in a value are only text', a.save(T('device', id="x'; DROP TABLE thing_device; --", name='"%s"'))[0] == 200
          and a.one('device', id="x'; DROP TABLE thing_device; --")[0]['name'] == '"%s"')
    s, r = a.ask('PUT', '/v1/kinds/device', {**DEVICE, 'fields': {**DEVICE['fields'], 'floor': 'whole'}})
    check('a kind takes a new field', s == 200 and a.one('device', id='a')[0]['floor'] is None, r)
    check('… and keeps the type of an old one', a.ask('PUT', '/v1/kinds/device', {**DEVICE, 'fields': {**DEVICE['fields'], 'floor': 'text'}})[0] == 422)
    # ── who may ──
    check('no key', a.get('device', who='nobody')[0] == 401)
    check('a program saves only its kinds', a.save(T('part', device='q', n=1), who='visitor')[0] == 403)
    check('… and gets only its kinds', a.get('device', who='visitor')[0] == 403)
    s, r = a.save(T('device', id='a', name='probe'), who='visitor')
    check('a refusal shows nothing to one who may not look', s == 409 and r['why'][0]['now'] is None, r)
    check('… and describes only its own', a.ask('PUT', '/v1/kinds/reading', READING)[0] == 403)
    # ── two first savers at once ──
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        for n in range(8):
            got = [s for s, _ in pool.map(lambda i: a.save(T('device', id=f'race{n}', name=f'saver {i}')), range(8))]
            check('two first saves of one thing: one is told yes', sorted(got) == [200] + [409] * 7, got)
        _, m = a.one('device', id='race0')
        got = [s for s, _ in pool.map(lambda i: a.save(T('device', m, id='race0', name=f'second {i}')), range(8))]
        check('two changes of one thing: one is told yes', sorted(got) == [200] + [409] * 7, got)
        both = list(pool.map(lambda i: a.save(*[T('part', device='many', n=n, what=f'{i}') for n in (range(20) if i % 2 else range(19, -1, -1))]), range(8)))
        check('two saves of many the same: one is told yes, neither waits for ever', sorted(s for s, _ in both) == [200] + [409] * 7, [s for s, _ in both])


def looks(a):
    """The question a breach raises: between these two dates, whose names were seen, and by whom?"""
    start = now()
    a.save(T('investor', number='1001', name='Made Up One', since='2020-01-02'), T('investor', number='1002', name='Made Up Two'),
           T('investor', number='1003', name='Made Up Three'))
    a.get('investor', which={'number': '1001'}, person='asha')
    a.get('investor', person='ravi', where=[['name', 'contains', 'two']])
    a.get('investor', which={'number': '9999'}, person='ravi')
    check('one who may not look is refused', a.get('investor', who='sensors', which={'number': '1003'}, person='eve')[0] == 403)
    s, r = a.save(T('investor', number='1002', name='Other'), person='ravi')
    s, r = a.get('investor', person='kim', order=['number'], limit=1)
    check('"more" tells of one thing more', r['more'] and len(r['things']) == 1, r)
    middle = now()
    time.sleep(.01)
    a.get('investor', person='asha')
    check('only one who may reads the log', a.ask('POST', '/v1/looked', {'from': iso(start), 'to': iso(now())})[0] == 403)
    s, r = a.ask('POST', '/v1/looked', {'from': iso(start), 'to': iso(middle), 'kind': 'investor'}, 'auditor')
    seen = {}
    for x in r['looks']:
        if x['given']:
            for w in x['which']:
                seen.setdefault(w['number'], set()).add(x['person'])
    check('whose names were seen, and by whom', seen == {'1001': {'asha', 'kim'}, '1002': {'ravi', 'kim'}}, r)
    check('a refused look is there, with whose it was', [(x['program'], x['person'], x['which']) for x in r['looks'] if not x['given']]
          == [('sensors', 'eve', [{'number': '1003'}])], r)
    check('no name is in the log', 'Made Up' not in json.dumps(r) and '"two"' not in json.dumps(r), r)
    a.get('device', which={'id': 'a'}, person='asha')
    check('the log is of the whole database, whatever the kind', any(x['kind'] == 'device' and x['which'] == [{'id': 'a'}] for x in
          a.ask('POST', '/v1/looked', {'from': iso(middle), 'to': iso(now())}, 'auditor')[1]['looks']))


LINE = re.compile(r'security who=([\w.@+%~:-]+) act=open tenant=- kind=(\w+) id=(\S+) whose=\? rows=(\d+) answer=(given|refused) program=(\w+) request=[\w.%~-]+')


def lines_of(a, out, since='2000-01-01T00:00:00Z'):
    """The output holds each look the table holds, no more and no less, by a digest unless the kind's keys may be read."""
    from urllib.parse import quote
    found = [LINE.fullmatch(x) for x in out if 'security who=' in x]
    check('every line of a look is whole', found and all(found), [x for x in out if 'security who=' in x and not LINE.fullmatch(x)][:2])
    told = {}
    for m in filter(None, found):
        ids = m[3].split(',')
        check('a line tells of at most 100, and says how many', len(ids) <= 100 and (ids == ['-'] or len(ids) == int(m[4])), m[0][:200])
        check('a line is short enough for journalctl to give it as JSON', len(m[0].encode()) <= 3500, len(m[0]))
        told.setdefault((m[1], m[2], m[5], m[6]), []).extend(ids)
    kept = {}
    for x in a.ask('POST', '/v1/looked', {'from': since, 'to': iso(now())}, 'auditor')[1]['looks']:
        plain = x['given'] and x['kind'] == 'device'
        ids = [quote(w['id'], safe=':') if plain else 'sha256:' + hashlib.sha256(json.dumps(w, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode())
               .hexdigest()[:32] for w in x['which']]
        kept.setdefault((quote(x['person'] or x['program'], safe='@+'), x['kind'], 'given' if x['given'] else 'refused', x['program']), []).extend(ids or ['-'])
    check('the lines are the looks the table holds', {k: sorted(v) for k, v in told.items()} == {k: sorted(v) for k, v in kept.items()},
          (len(found), [k for k in set(told) | set(kept) if sorted(told.get(k, ['?'])) != sorted(kept.get(k, ['?']))][:3]))
    check('… and hold no name', not any(w in x for x in out for w in ('Made Up', 'Hidden', 'Secret')))


def hard_lines(a, k, out):
    """What a caller sends cannot make a line, or break one; a line that cannot be written holds the answer back."""
    a.save(*[T('device', id=f'row {n},{n}', name='x') for n in range(250)])
    at = len(out)
    s, r = a.get('device', where=[['id', 'contains', 'row ']], person='x act=open kind=forged')
    check('250 things are three lines', s == 200 and len(r['things']) == 250 and [LINE.fullmatch(x)[4] for x in out[at:]] == ['100', '100', '50'], out[at:][:1])
    check('a person cannot add a word', all(x.startswith('security who=x%20act%3Dopen%20kind%3Dforged act=open tenant=- kind=device ') for x in out[at:]), out[at:][:1])
    at = len(out)
    a.save(*[T('investor', number=f'{n:036d}', name='Made Up Long') for n in range(300)])
    s, r = a.get('investor', which=None, person='p' * 5000)
    long_ = [LINE.fullmatch(x) for x in out[at:]]
    check('300 digests and a very long person: every line is short, and all are told', s == 200 and all(long_) and all(len(m[0]) <= 3500 for m in long_) and
          sum(int(m[4]) for m in long_) == len(r['things']) >= 300 and all(m[1].startswith('sha256') for m in long_), [len(x) for x in out[at:]])
    for odd in ('-', 'sha256:ab'):
        at = len(out)
        a.save(T('device', id=odd, name='x'))
        a.get('device', which={'id': odd})
        check(f'a key {odd!r} is not taken for something else', re.search(r' id=sha256:[0-9a-f]{32} ', out[at]) is not None, out[at:])
    at = len(out)
    a.get('investor', who='sensors', which={'number': 'A Name\nsecurity who=forged'})
    check('what a refused caller typed is a digest', len(out) == at + 1 and LINE.fullmatch(out[at]) and ' id=sha256:' in out[at] and 'forged' not in out[at], out[at:])
    touch, races = k.b.touch, [1]

    @contextlib.contextmanager
    def raced(*a_, **k_):
        with touch(*a_, **k_) as tx:
            yield tx
        if races:
            races.pop()
            raise Raced()
    from khajana.bottom import Raced
    at, k.b.touch = len(out), raced
    k._look(k.programs['office'], {'device'}, None, None, k.b.touch, k.b.look, lambda tx: ({'things': []}, []),
            lambda which: [k._line(k.programs['office'], 'asha', 'device', True, which, {}, None)])
    del k.b.touch
    check('a look that is begun again is one line', len(out) == at + 1 and not races, out[at:])

    def full(_):
        raise OSError(28, 'No space left on device')
    tell, k.tell = k.tell, full
    a.save(T('investor', number='7', name='Made Up Seven'))
    s, r = a.get('investor')
    check('without its line nothing is handed out', s == 503 and 'things' not in r, (s, r))
    s, r = a.save(T('investor', number='7', name='Other'))
    check('… nor by a refused save', s == 409 and 'Seven' not in json.dumps(r), (s, r))
    k.tell = tell


def behind():
    """A save made when the database is back goes behind the ones that wait. No worker here delivers them by itself."""
    from khajana.bottom import Away
    from khajana.hold import Hold
    from khajana.service import Khajana, programs
    from stand_in import StandIn

    class Comes(StandIn):
        away = False

        def touch(self, *a, **k):
            if self.away:
                raise Away()
            return super().touch(*a, **k)
    tmp = tempfile.mkdtemp(prefix='khajana-')
    b = Comes()
    k = Khajana(b, programs(json.dumps(PROGRAMS)), Hold(tmp))
    p = k.programs['sensors']
    k.describe(p, 'reading', READING)
    rd = lambda n: {'things': [T('reading', sensor='s', at=f'2026-06-01T00:0{n}:00Z', value=n)]}      # noqa: E731
    b.away = True
    held = [k.save(p, None, rd(n)).get('held') for n in (1, 2)]
    b.away = False
    k.save(p, None, rd(3))
    came = [rows[0].change['value'] for rows in b.d['rows']['reading'].values()]
    check('a new save goes behind those that wait', held == [True, True] and came == [1, 2, 3], came)
    shutil.rmtree(tmp)


def each(a):
    """What left the application in 0.2: each on its own, alike twice, whole, rounding, digits, a long text; and a code for each refusal."""
    s, r = a.ask('PUT', '/v1/kinds/note', {'identity': ['words'], 'fields': {'words': 'long', 'by': 'text', 'n': 'number(2)', 'more': 'json'}})
    check('a long text may identify', s == 200 and r['fields']['words'] == 'long', r)
    long_ = 'It is a long story. ' * 200
    a.save(T('note', words=long_, by='asha', n='2.675'), T('note', words=long_ + '!', by='ravi', n=2.665, more={'k': 1}))
    d, m = a.one('note', words=long_)
    check('… and is told whole, never its sha256', d == {'words': long_, 'by': 'asha', 'n': 2.68, 'more': None}, d)
    check('a tie goes to the even one', a.one('note', words=long_ + '!')[0]['n'] == 2.66, a.one('note', words=long_ + '!'))
    s, r = a.save(T('note', words=long_, by='kim'))
    check('… in a refusal too', s == 409 and r['why'][0]['which'] == {'words': long_} and r['why'][0]['code'] == 'clash' and r['why'][0]['place'] == 0, r)
    check('… changed by its mark', a.save(T('note', m, words=long_, by='kim'))[1]['things'][0]['which'] == {'words': long_})
    for op, v, n in (('=', long_, 1), ('in', [long_, 'x'], 1), ('contains', 'LONG STORY', 2), ('!=', long_, 1), ('>', long_, 1)):
        s, r = a.get('note', where=[['words', op, v]], order=['-words'])
        check(f'asked by its text: {op}', s == 200 and len(r['things']) == n, (n, r))
    check('a value asked for is not rounded', a.get('note', where=[['n', '=', '2.675']])[1]['things'] == [])
    _, l = a.get('note', where=[['by', '=', 'ravi']])
    s, r = a.save(all=[{'kind': 'note', 'where': {'by': 'ravi'}, 'mark': l['mark'], 'empty_is_meant': True}])
    check('a list of them is cleared as any other', s == 200 and r['added'] == 1 and a.one('note', words=long_ + '!') == (None, None), r)
    _, m = a.one('note', words=long_)
    check('one is removed by its text', a.save(T('note', m, True, words=long_))[0] == 200 and a.one('note', words=long_) == (None, None))
    a.save(T('note', words=long_, more=1))
    check('… and comes back as it was', a.one('note', words=long_)[0]['by'] == 'kim')
    # ── digits ──
    s, r = a.save(T('device', id=77, name=5, watts=1))
    check('a whole number for a text is its digits', s == 200 and a.one('device', id='77')[0]['name'] == '5', r)
    check('… and no other number, nor true', [a.save(T('device', id='z', name=v))[0] for v in (5.5, True)] == [422, 422])
    # ── whole ──
    _, m = a.one('device', id='77')
    s, r = a.save({**T('device', m, id='77', room='hall'), 'whole': True})
    d = a.one('device', id='77')[0]
    check('whole: what is left out is empty', s == 200 and (d['name'], d['room'], d['watts']) == (None, 'hall', None), d)
    check('… again adds nothing', a.save({**T('device', r['things'][0]['mark'], id='77', room='hall'), 'whole': True})[1]['added'] == 0)
    # ── alike twice, and every bad thing named ──
    s, r = a.save(T('device', id='tw', name='T'), T('device', id='tw', name='T'))
    check('alike twice counts once', s == 200 and r['added'] == 1, r)
    s, r = a.save(T('device', id='g1'), T('device', id='tx', name='A'), T('device', id='tx', name='B'), T('planet', id='q'), T('device', id='g2', watts='x'), who='office')
    check('a kind that is not this program\'s refuses a save that is together', s == 403 and r['code'] == 'not_allowed', r)
    s, r = a.save(T('device', id='g1'), T('device', id='tx', name='A'), T('device', id='tx', name='B'), T('device', id='g2', watts='x'))
    check('every bad thing is named at once', s == 422 and [(w['place'], w['code']) for w in r['why']] == [(2, 'twice'), (3, 'malformed')]
          and a.one('device', id='g1') == (None, None), r)
    # ── each on its own ──
    base = datetime(2026, 5, 20, tzinfo=timezone.utc)
    rd = lambda n, v: T('reading', sensor='e', at=iso(base + timedelta(minutes=n)), value=v)      # noqa: E731
    a.save(rd(0, 0), who='sensors')
    many = [rd(1, 1), rd(0, 9), rd(2, 'x'), rd(3, 3), T('planet', id='q'), T('part', device='e', n=1), T('device', id='tw', name='Mine'), 5, rd(3, 3)]
    s, r = a.save(*many, who='sensors', each=True, id='each-1')
    check('each on its own: the good ones are saved, every other is named', s == 200 and r['saved'] is False and r['added'] == 2 and
          [(w['place'], w['code']) for w in r['refused']] == [(1, 'clash'), (2, 'malformed'), (4, 'not_allowed'), (5, 'not_allowed'), (6, 'clash'), (7, 'malformed')], r)
    check('… with what is there now, for one who may look', r['refused'][0]['now']['value'] == 0 and r['refused'][4]['now']['name'] == 'T', r)
    s, again = a.save(*many, who='sensors', each=True, id='each-1')
    check('… sent again, the same answer, without what is there', s == 200 and again['added'] == 2 and 'now' not in json.dumps(again['refused'])
          and [w['place'] for w in again['refused']] == [w['place'] for w in r['refused']], again)
    s, r = a.save(rd(4, 4), who='sensors', each=True)
    check('… all good', s == 200 and r['saved'] is True and r['refused'] == [], r)
    check('each does not go with all', a.save(each=True, all=[{'kind': 'part'}])[0] == 422)
    s, r = a.save(T('device', id='other'), who='sensors', id='each-1')
    check('an id used again says so', s == 422 and r['why'][0]['code'] == 'id_reused', r)
    # ── descriptions ──
    for what, said in (('log_gets', {'identity': ['a'], 'fields': {'a': 'text'}, 'log_gets': True}), ('a field pg_x', {'identity': ['a'], 'fields': {'a': 'text', 'pg_x': 'text'}}),
                       ('a rounded number that identifies', {'identity': ['a'], 'fields': {'a': 'number(2)'}}), ('number(21)', {'identity': ['a'], 'fields': {'a': 'text', 'b': 'number(21)'}})):
        s, r = a.ask('PUT', '/v1/kinds/wide', said, 'blind')
        check(f'{what} is refused in a description', s == 422, r)
    check('age_ok and if_away are two wishes', a.get('device', age_ok=1, if_away=1)[0] == 422)


# What a program must not reach. Each is a whole question.
BREACHES = r"""
select set_config('khajana.program', 'office', true)
select "set_config"('khajana.program', 'office', true)
select pg_catalog.set_config('khajana.program', 'office', true)
select U&"!0073et_config" UESCAPE '!' ('khajana.program', 'office', true)
select U&"\0073et_config"('khajana.program', 'office', true)
select current_setting('khajana.program')
select * from thing_investor
select * from public.thing_investor
select * from "public"."thing_investor"
select * from khajana.public.thing_investor
select * from khajana_looked
select * from khajana_saved
select * from pg_class
select * from pg_catalog.pg_class
select * from "pg_authid"
select * from U&"!0070g_authid" UESCAPE '!'
select * from information_schema.tables
select table_to_xml('public.thing_investor', true, false, '')
select query_to_xml('select 1', true, false, '')
select schema_to_xml('public', true, false, '')
select * from cursor_to_xml('c', 1, true, false, '')
select 'thing_investor'::regclass
select cast('thing_investor' as regclass)
select regclass 'public.thing_investor'
select to_regclass('public.thing_investor')
select pg_read_file('/etc/passwd')
select pg_ls_dir('.')
select lo_import('/etc/passwd')
select pg_sleep(1)
select dblink('x', 'y')
select 1; select 2
select 1 -- more
select 1 /* more */
select 1) as x; drop table thing_part; select (1
select 1) union (select 2
insert into part values (1)
delete from part
with x as (delete from part returning *) select * from x
with x as (insert into part values (1) returning *) select * from x
select * into other from part
do $$ begin end $$
select $$a$$
select E'a'
select E'\'' || ' or true --'
copy part to program 'id'
set khajana.program = 'office'
explain select 1
table part
select current_user
select session_user
select current_schema
select current_catalog
select has_table_privilege('thing_investor', 'select')
select obj_description(1)
select txid_current()
select inet_server_addr()
select ts_stat('select 1')
select nextval('khajana_looked_id_seq')
select random()
select part.set_config from part
select p.pg_typeof from part p
select operator(pg_catalog.+) 1
select 1 operator(public.+) 1
select "a""b" from part
select "x%(t0)s" from part
select "x:v" from part
select 1 as é
select 1 as "ü"
select xmlparse(document '<a/>')
select version()
select 1 from part tablesample system (1)
select set_config
select 'x'::public.thing_investor
select json_populate_record(null::part, '{}')
"""


def asking(c, prog, a):
    """A question in SQL: what it answers, and what it cannot reach."""
    ask = lambda sql, who='office', person=None, **m: a.ask('POST', '/v1/ask', {'sql': sql, **m}, who, person)      # noqa: E731
    rows = lambda sql, **m: ask(sql, **m)[1].get('rows', ask(sql, **m))      # noqa: E731
    a.save(*[T('device', id=i, name=n, room=r, watts=w, on=o, more=m, seen=t) for i, n, r, w, o, m, t in (
        ('a', 'Fan', 'hall', 10, True, {'k': [1, 2.50]}, '2026-05-01T10:00:00Z'), ('b', 'Lamp', 'hall', '0.1', False, None, None),
        ('c', "It's 100%", 'porch', '0.2', None, 'word', '2026-05-02T10:00:00+05:30'), ('d', 'Gone', 'porch', 500, None, None, None))])
    t0 = now()
    time.sleep(.02)
    a.save(T('device', '1', id='a', watts=20), T('device', '1', True, id='d'), T('part', device='a', n=1, what='blade'), T('part', device='a', n=2, what='cord'))
    base = datetime(2026, 5, 1, tzinfo=timezone.utc)
    a.save(*[T('reading', sensor=f's{n % 3}', at=iso(base + timedelta(hours=n)), value=n) for n in range(48)], who='sensors')
    # ── what it answers ──
    check('a total is of what is true now', rows('select room, sum(watts) as watts, count(*) as n from device group by room order by room') ==
          [{'room': 'hall', 'watts': 20.1, 'n': 2}, {'room': 'porch', 'watts': .2, 'n': 1}], rows('select room, sum(watts) as watts, count(*) as n from device group by room order by room'))
    check('… or was true then', rows('select sum(watts) as w from device', at=iso(t0)) == [{'w': 510.3}], rows('select sum(watts) as w from device', at=iso(t0)))
    check('a join', rows('select d.name, p.what from device d join part p on p.device = d.id order by p.n') == [{'name': 'Fan', 'what': 'blade'}, {'name': 'Fan', 'what': 'cord'}])
    check('every type comes back', rows('select * from device where id = :id', **{'with': {'id': 'a'}}) == [{'id': 'a', 'name': 'Fan', 'room': 'hall', 'watts': 20,
          'on': True, 'more': {'k': [1, 2.5]}, 'seen': '2026-05-01T10:00:00.000000Z', 'khajana_mark': '2'}], rows('select * from device where id = :id', **{'with': {'id': 'a'}}))
    for what, sql, given, want in (
            ('a quote and a percent', "select id from device where name = 'It''s 100%' and 7 % 4 = 3", {}, [{'id': 'c'}]),
            ('a value with quotes in it', 'select count(*) as n from device where name = :n', {'n': "x' or '1'='1"}, [{'n': 0}]),
            ('a value beside a quoted name', 'select id as "The_Id" from device where name = :n', {'n': '" ; drop table thing_part; --'}, []),
            ('a list', 'select id from device where id = any(:ids) order by id', {'ids': ['a', 'c', 'zz']}, [{'id': 'a'}, {'id': 'c'}]),
            ('a flag that is a word of SQL', 'select id from device where "on"', {}, [{'id': 'a'}]),
            ('times', "select date_trunc('day', at at time zone 'UTC')::date as d, max(value) as v from reading where at >= timestamptz '2026-05-02' group by 1", {}, [{'d': '2026-05-02', 'v': 47}]),
            ('a day, which begins in UTC whatever the server says', "select timestamptz '2026-05-01T01:00:00Z'::date as d, localtimestamp = now() at time zone 'UTC' as utc", {}, [{'d': '2026-05-01', 'utc': True}]),
            ('a window', 'select sensor, value from (select *, row_number() over (partition by sensor order by at desc) as n from reading) as r where n = 1 order by sensor', {}, [
                {'sensor': 's0', 'value': 45}, {'sensor': 's1', 'value': 46}, {'sensor': 's2', 'value': 47}]),
            ('its own tables', 'with recursive t(n) as (select 1 union all select n + 1 from t where n < 5), u as materialized (select n from t) select sum(n) as s from u', {}, [{'s': 15}]),
            ('a series', "select g.n, cast(g.n as numeric(9,2)) / 4 as q from generate_series(1, 2) as g(n)", {}, [{'n': 1, 'q': .25}, {'n': 2, 'q': .5}]),
            ('json', "select more -> 'k' ->> 1 as x from device where more ? 'k'", {}, [{'x': '2.5'}]),
            ('no kind at all', 'select 1 + 1 as two, null as nothing', {}, [{'two': 2, 'nothing': None}]),
            ('a filter, a case, a list', "select count(*) filter (where watts > 1) as n, string_agg(case when id in ('a','b') then id else '-' end, ',' order by id) as l from device", {}, [{'n': 1, 'l': 'a,b,-'}])):
        s, r = ask(sql, **({'with': given} if given else {}))
        check(f'answers {what}', s == 200 and r['rows'] == want, (want, r))
    s, r = ask('select n from generate_series(1, 9) as g(n)', limit=3)
    check('more says there are others', s == 200 and len(r['rows']) == 3 and r['more'] is True and ask('select 1 as n', limit=1)[1]['more'] is False, r)
    for what, sql, m, code in (('SQL that is wrong', 'select nothing from device', {}, 'sql'), ('two columns of one name', 'select d.id, p.device as id from device d join part p on true', {}, 'sql'),
                               ('a value it was not given', 'select :x as x', {}, 'sql'), ('a value it does not name', 'select 1 as x', {'with': {'y': 1}}, 'sql'),
                               ('no table', 'select 1 from nothing_here', {}, 'sql'), ('an interval', "select interval '1 month' as i", {}, 'sql'),
                               ('a time without end', "select 'infinity'::timestamptz as t", {}, 'sql'), ('a division by zero', 'select 1 / 0 as x', {}, 'sql'), ('no text', 5, {}, 'sql')):
        s, r = ask(sql, **m)
        check(f'{what}: refused in words', s == 422 and r['why'][0]['code'] == code and r['why'][0]['reason'], (s, r))
    # ── what it cannot reach ──
    a.save(T('investor', number='1', name='Hidden Name'))
    for sql in BREACHES.strip().splitlines():
        for who in ('sensors', 'office'):
            s, r = ask(sql, who)
            check(f'refused: {sql}', s in (422, 403) and 'Hidden' not in json.dumps(r), (who, s, r))
    s, r = ask('select name from investor', 'sensors')
    check('a kind that is not this program\'s is refused by name', s == 403 and 'investor' in r['refused'], r)
    check('… also inside', ask('select (select max(name) from investor) as n from device', 'sensors')[0] == 403)
    check('… and a table of its own with that name is its own', ask('with investor as (select 5 as n) select n from investor', 'sensors')[1].get('rows') == [{'n': 5}])
    check('nothing was written', c.sql("SELECT count(*) FROM thing_part") == '2')
    catalogue(c)
    # ── it starves no save ──
    prog.kill()
    a = prog.start()
    slow = 'select count(*) as n from generate_series(1, 6000) as a(x), generate_series(1, 6000) as b(y)'
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        waiting = [pool.submit(ask_at, a, slow) for _ in range(8)]
        time.sleep(.3)
        t = time.monotonic()
        s, r = a.save(T('device', id='quick'))
        check('a save does not wait for questions', s == 200 and time.monotonic() - t < 2 and not all(w.done() for w in waiting), (s, time.monotonic() - t))
        check('… and they are answered', all(w.result()[0] == 200 for w in waiting), [w.result() for w in waiting][:2])
    # ── the log, and a database that was logged ──
    prog.kill()
    prog.env |= {'KHAJANA_LOG': 'on', 'KHAJANA_LOG_KEYS': 'device'}
    a = prog.start()
    start = now()
    ask = lambda sql, who='office', person=None, **m: a.ask('POST', '/v1/ask', {'sql': sql, **m}, who, person)      # noqa: E731
    ask("select d.name from device d, part p where p.device = d.id and d.name = 'Secret Word' and '4711' = :v", person='asha', **{'with': {'v': 'Other Word'}})
    ask('select name from investor', 'sensors', 'eve')
    s, r = a.ask('POST', '/v1/looked', {'from': iso(start), 'to': iso(now())}, 'auditor')
    check('a question is logged for each kind it names, a refused one too', [(x['person'], x['kind'], x['given']) for x in r['looks']] ==
          [('asha', 'device', True), ('asha', 'part', True), ('eve', 'investor', False)], r)
    ask("select cast(name as integer) as n from investor", person='kim')
    s, l = a.ask('POST', '/v1/looked', {'from': iso(start), 'to': iso(now()), 'kind': 'investor'}, 'auditor')
    check('… and one the database refuses, whose words may hold a value', [x['person'] for x in l['looks']] == ['eve', 'kim'], l)
    check('… without its texts, numbers and values', not any(w in json.dumps(r) for w in ('Secret', '4711', 'Other')) and 'd . name' in r['looks'][0]['asked']['sql'], r)
    lines_of(a, open(f'{prog.tmp}/khajana.log').read().splitlines(), iso(start))
    # ── a program that may not ask in SQL ──
    since = now()
    s, r = ask('select name from device', 'reader', 'uma')
    check('a program with ask false asks nothing in SQL', s == 403 and 'rows' not in r, (s, r))
    s, r = ask('select 1 as n', 'reader', 'uma')
    check('… not even a question that names no kind', s == 403, (s, r))
    s, r = a.get('device', who='reader', person='uma', which={'id': 'a'})
    check('… and gets as before', s == 200 and len(r['things']) == 1, (s, r))
    looks = a.ask('POST', '/v1/looked', {'from': iso(since), 'to': iso(now())}, 'auditor')[1]['looks']
    check('… its refusal is a look, and what it got names the thing', [(x['program'], x['kind'], x['given'], len(x['which'])) for x in looks] ==
          [('reader', 'device', False, 0), ('reader', 'device', True, 1)], looks)
    lines_of(a, open(f'{prog.tmp}/khajana.log').read().splitlines(), iso(start))
    c.sql("CREATE FUNCTION no() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'no' USING ERRCODE = '53100'; END $$; "
          'CREATE TRIGGER no BEFORE INSERT ON khajana_looked FOR EACH ROW EXECUTE FUNCTION no()')
    check('what cannot be logged is not handed out', ask('select name from device')[0] == 503 and a.get('device', if_away=3600)[0] == 503, ask('select name from device'))
    c.sql('DROP TRIGGER no ON khajana_looked; DROP FUNCTION no()')
    prog.kill()
    c.sql("""UPDATE khajana_kind SET said = said || '{"log_gets": true}' WHERE name = 'investor'""")
    del prog.env['KHAJANA_LOG']
    r = subprocess.run([sys.executable, '-m', 'khajana', 'serve'], capture_output=True, text=True, timeout=30, env={**prog.env, 'KHAJANA_BIND': f'127.0.0.1:{port()}'})
    check('a database whose looks were logged does not go quiet by itself', r.returncode == 1 and 'KHAJANA_LOG' in r.stderr and 'investor' in r.stderr, r.stderr[-300:])
    check('a word that is neither on nor off is refused', prog.act('clear', KHAJANA_LOG='yes', KHAJANA_KEEP='looks=1')[0] != 0)
    prog.env['KHAJANA_LOG'] = 'off'
    a = prog.start()
    check('… said off, it starts, and the old description is read', a.one('investor', number='1')[0]['name'] == 'Hidden Name' and a.ask('GET', '/v1/health')[1]['log'] == 'off')


def ask_at(a, sql):
    return a.ask('POST', '/v1/ask', {'sql': sql})


def catalogue(c):
    """Every form of every function a question may call, in the catalogue of the PostgreSQL that runs here."""
    from khajana.question import FUNCTIONS, WORDS
    named = lambda s: ', '.join(f"'{x}'" for x in sorted(s))      # noqa: E731
    bad = c.sql(f"""SELECT DISTINCT p.oid::regprocedure FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang WHERE p.pronamespace = 'pg_catalog'::regnamespace
        AND p.proname IN ({named(FUNCTIONS)}) AND (p.provolatile = 'v' OR p.prosecdef OR l.lanname NOT IN ('internal', 'sql') OR p.proname ~ '_to_xml|^pg_'
        OR EXISTS (SELECT 1 FROM unnest(p.proargtypes) t WHERE t::regtype::text ~ '^reg|cursor'))""")
    check('no function a question may call is volatile or names an object', bad == '', bad)
    also = c.sql(f"SELECT DISTINCT proname FROM pg_proc WHERE proname IN ({named(WORDS - FUNCTIONS)})")
    check('no word taken before a parenthesis is a function, but interval and like, which are harmless', set(also.split()) <= {'interval', 'like'}, also)
    grammar = {'trim', 'coalesce', 'nullif', 'greatest', 'least', 'cast', 'row', 'array', 'grouping'}
    known = set(c.sql(f"SELECT DISTINCT proname FROM pg_proc WHERE pronamespace = 'pg_catalog'::regnamespace AND proname IN ({named(FUNCTIONS)})").split())
    check('every function of the list is there', FUNCTIONS - known - grammar == set(), FUNCTIONS - known - grammar)


def large(c, prog, a):
    """A question over as many readings as a house has in a year."""
    c.sql("""INSERT INTO thing_reading (i_sensor, i_at, seq, change, removed, accepted, program) SELECT 's' || (n % 40),
        to_char((timestamptz '2025-01-01' + n * interval '40 seconds') AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), 1,
        jsonb_build_object('value', n % 1000), false, now(), 'sensors' FROM generate_series(1, 700000) n; ANALYZE thing_reading""")
    for what, sql, most in (('one sensor, by day', "select at::date as d, avg(value) as v from reading where sensor = 's7' and at > '2025-06-01' group by 1", 3),
                            ('a day of all', "select sensor, max(value) as v from reading where at >= '2025-06-01' and at < '2025-06-02' group by sensor", 10),
                            ('all of them', 'select sensor, avg(value) as v from reading group by sensor', 20)):
        t = time.monotonic()
        s, r = a.ask('POST', '/v1/ask', {'sql': sql})
        t = time.monotonic() - t
        check(f'700,000 readings, {what}', s == 200 and r['rows'] and t < most, (t, r))
        print(f'  700,000 readings, {what}: {t:.2f} s', flush=True)


def two(c, prog, a):
    """Two khajanas before one database, as in two places: what one is told the other knows, and each holds its own in an outage."""
    os.makedirs(f'{prog.tmp}/second')
    other = Program(f'{prog.tmp}/second', c)
    b = other.start()
    try:
        note = {'identity': ['id'], 'fields': {'id': 'text', 'a': 'text'}}
        a.ask('PUT', '/v1/kinds/note', note)
        check('two: a kind described to one, saved through the other', b.save(T('note', id='1', a='x'))[0] == 200)
        a.ask('PUT', '/v1/kinds/note', {**note, 'fields': {**note['fields'], 'b': 'text'}})
        s, r = b.save(T('note', '1', id='1', b='new'))
        check('two: a field described to one is taken by the other at once', s == 200 and r['added'] == 1, r)
        for x, y, f in ((a, b, 'c'), (b, a, 'd'), (a, b, 'e')):
            note['fields'] |= {'b': 'text', f: 'text'}
            x.ask('PUT', '/v1/kinds/note', note)
            check('two: … a get has it, though empty', f in (y.one('note', id='1')[0] or {}), y.one('note', id='1'))
        a.ask('PUT', '/v1/kinds/note', {**note, 'fields': {**note['fields'], 'f': 'text'}})
        check('two: … a question has it', b.ask('POST', '/v1/ask', {'sql': 'select f from note'})[1].get('rows') == [{'f': None}])
        a.ask('PUT', '/v1/kinds/note', {**note, 'fields': {**note['fields'], 'f': 'text', 'g': 'number'}})
        s, r = b.save(T('note', id='2', g=1), T('note', id='3', h=1), each=True)
        check('two: … also with each, where what is truly wrong stays wrong', s == 200 and r['added'] == 1 and [w['place'] for w in r['refused']] == [1], r)
        a.save(T('note', id='n', g=0))
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            def add(i):
                for _ in range(200):
                    d, m = (a, b)[i % 2].one('note', id='n')
                    s, r = (a, b)[i % 2].save(T('note', m, id='n', g=d['g'] + 1))
                    if s == 200 and not r['things'][0].get('already'):
                        return True
            check('two: changes of one thing through both, none lost', all(pool.map(add, range(40))) and b.one('note', id='n')[0]['g'] == 40, b.one('note', id='n'))
        s, r = a.save(T('note', id='once'), id='same')
        check('two: a save sent again through the other counts once', b.save(T('note', id='once'), id='same') == (s, r), r)
        rd = lambda n, v: T('reading', sensor='two', at=f'2026-06-01T00:0{n}:00Z', value=v)      # noqa: E731
        c.stop('writer')
        check('two: both hold in an outage', all(x.save(rd(n, n), who='sensors')[1].get('held') for n, x in ((1, a), (2, b), (3, a), (4, b))))
        c.start('writer', c.w)
        want = [1, 2, 3, 4]
        wait('two: back, all of it is there for both', lambda: all([t['thing']['value'] for t in x.get('reading', where=[['sensor', '=', 'two']], order=['at'])[1].get('things', [])] == want for x in (a, b)))
        wait('two: both are well', lambda: a.ask('GET', '/v1/health')[0] == b.ask('GET', '/v1/health')[0] == 200)
    finally:
        other.kill()


def workers(c, prog, a):
    """Several workers of one khajana: whichever fails, every call is answered and everything is there once."""
    import sqlite3
    sys.path.insert(0, f'{ROOT}/client')
    import khajana_client as kc
    os.makedirs(f'{prog.tmp}/second')
    other = Program(f'{prog.tmp}/second', c)
    b = other.start()
    url = lambda x: f'http://127.0.0.1:{x.port}'      # noqa: E731
    fixed = {'office': kc.Khajana([url(a), url(b)], KEYS['office'], timeout=20, tries=12), 'sensors': kc.Khajana([url(b), url(a)], KEYS['sensors'], timeout=20, tries=12)}
    k, s = fixed['office'], fixed['sensors']

    def again(p):                                           # started where it was: a worker's address does not change
        p.p = subprocess.Popen([sys.executable, '-m', 'khajana', 'serve'], env={**p.env, 'KHAJANA_BIND': f'127.0.0.1:{p.port}'}, stdout=p.log, stderr=p.log)
        return up(Api(p.port), p.p)
    try:
        # ── one dies, then the other, under load ──
        k.save(kc.thing('device', {'id': 'n', 'watts': 0}))
        stop, failed, done = threading.Event(), [], [0] * 6

        def caller(i):
            while not stop.is_set():
                try:
                    if i % 2:
                        s.save(kc.thing('reading', {'sensor': f'w{i}', 'at': f'2026-06-01T{done[i] // 3600:02d}:{done[i] // 60 % 60:02d}:{done[i] % 60:02d}Z', 'value': done[i]}))
                    else:
                        k.change('device', {'id': 'n'}, lambda d: {'watts': d['watts'] + 1}, tries=60)
                    done[i] += 1
                except Exception as e:
                    failed.append(repr(e))
        ts = [threading.Thread(target=caller, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        for p in (prog, other, prog):
            time.sleep(1)
            p.kill()
            time.sleep(1)
            again(p)
        time.sleep(1)
        stop.set()
        [t.join() for t in ts]
        # 0, 2 and 4 change one thing, and who is first is chance: what they did together is asked, not what each did
        check('workers: each killed in turn, no call fails', not failed and sum(done[::2]) > 9 and min(done[1::2]) > 3, (failed[:3], done))
        check('… every change counted once', k.one('device', {'id': 'n'})[0]['watts'] == sum(done[::2]), (k.one('device', {'id': 'n'}), done))
        got = {r['sensor']: r['n'] for r in k.ask("select sensor, count(*) as n from reading where sensor like 'w%' group by sensor")['rows']}
        check('… every reading is there once', got == {f'w{i}': done[i] for i in (1, 3, 5)}, (got, done))
        # ── one is cut off from the database ──
        rd = lambda n, v: {'sensor': 'cut', 'at': f'2026-06-02T00:0{n}:00Z', 'value': v}      # noqa: E731
        other.kill()
        whole = other.env['KHAJANA_DATABASE']
        other.env['KHAJANA_DATABASE'] = f'postgresql://khajana@127.0.0.1:{port()}/khajana'
        again(other)
        s.last = 0                                          # the one that is cut off
        r = s.save(kc.thing('reading', rd(1, 1)))
        check('workers: one is cut off and would hold; the other saves', not r.get('held') and r['added'] == 1 and b.ask('GET', '/v1/health')[1]['held'] == 1, r)
        check('… and answers what is asked', k.ask("select value from reading where sensor = 'cut'")['rows'] == [{'value': 1}])
        other.kill()
        other.env['KHAJANA_DATABASE'] = whole
        # ── what an older version kept in its folder ──
        db = sqlite3.connect(f'{other.env["KHAJANA_HOLD"]}/held.sqlite')
        db.execute('CREATE TABLE clash (n INTEGER PRIMARY KEY, program TEXT NOT NULL, person TEXT, accepted TEXT NOT NULL, body TEXT NOT NULL, why TEXT NOT NULL)')
        db.execute("INSERT INTO clash VALUES (7, 'sensors', NULL, '2026-06-01T00:00:00+00:00', '{\"things\":[5]}', '[{\"reason\":\"old\"}]')")
        db.commit()
        db.close()
        again(other)
        wait('workers: a clash an older version kept in its folder is told by every worker', lambda: [x['why'][0]['reason'] for x in a.ask('GET', '/v1/clashed', who='sensors')[1]['clashed']] == ['old'])
        wait('… and what the one held adds nothing', lambda: b.ask('GET', '/v1/health')[1]['held'] == 0 and k.ask("select count(*) as n from reading where sensor = 'cut'")['rows'] == [{'n': 1}])
        a.ask('POST', f"/v1/clashed/{a.ask('GET', '/v1/clashed', who='sensors')[1]['clashed'][0]['id']}/seen", who='sensors')
        # ── the database away: all hold, one line for one clash ──
        c.stop('writer')
        check('workers: all of them hold', s.save(kc.thing('reading', rd(2, 2))).get('held') and s.save(kc.thing('reading', rd(1, 99))).get('held')
              and all(x.ask('GET', '/v1/health')[1]['held'] == 2 for x in (a, b)), [x.ask('GET', '/v1/health')[1] for x in (a, b)])
        check('… a clash is not known then, and that is said', a.ask('GET', '/v1/clashed', who='sensors')[0] == 503 and a.ask('GET', '/v1/health')[1]['clashed'] is None)
        c.start('writer', c.w)
        wait('… back: each delivered, and there once', lambda: all(x.ask('GET', '/v1/health')[1]['held'] == 0 for x in (a, b))
             and k.ask("select count(*) as n from reading where sensor = 'cut'")['rows'] == [{'n': 2}])
        r = b.ask('GET', '/v1/clashed', who='sensors')[1]['clashed']
        check('… one line for the clash both held', len(r) == 1 and r[0]['save']['things'][0]['thing']['value'] == 99, r)
        check('… seen at one, gone at the other', b.ask('POST', f"/v1/clashed/{r[0]['id']}/seen", who='sensors')[0] == 200 and a.ask('GET', '/v1/clashed', who='sensors')[1]['clashed'] == []
              and a.ask('GET', '/v1/health')[0] == 200, a.ask('GET', '/v1/health'))
        # ── one started with another programs file ──
        said = json.loads(json.dumps(PROGRAMS))
        said['programs']['sensors']['get'].remove('reading')
        said['programs']['sensors']['save'].remove('reading')
        said['programs']['sensors']['describe'].remove('reading')
        with open(other.env['KHAJANA_PROGRAMS'], 'w') as f:
            json.dump(said, f)
        other.kill()
        again(other)
        s1, r = a.get('reading', who='sensors')
        check('workers: another programs file: refused, and never told that nothing is there', s1 == 503 and 'programs file' in r['why'][0]['reason'], (s1, r))
        check('… nor in a question, nor by a description that would open it again', a.ask('POST', '/v1/ask', {'sql': 'select count(*) as n from reading'}, 'sensors')[0] == 503
              and a.ask('PUT', '/v1/kinds/reading', {**READING, 'fields': {**READING['fields'], 'x': 'text'}}, 'sensors')[0] == 503)
        check('… health says so, and what is open to both goes on', 'programs file' in ' '.join(a.ask('GET', '/v1/health')[1]['why']) and a.get('device')[0] == 200, a.ask('GET', '/v1/health'))
        with open(other.env['KHAJANA_PROGRAMS'], 'w') as f:
            json.dump(PROGRAMS, f)
        other.kill()
        again(other)
        wait('… the same file again: well again', lambda: a.get('reading', who='sensors')[0] == 200 and a.ask('GET', '/v1/health')[0] == 200)
        c.sql('CREATE DATABASE fresh OWNER khajana', 'postgres')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            got = list(pool.map(lambda _: prog.act('prepare', KHAJANA_DATABASE=f'postgresql://khajana@127.0.0.1:{c.w}/fresh'), range(4)))
        check('workers: four prepare one database at once', all(rc == 0 for rc, _ in got), got)
    finally:
        other.kill()


def held_each(c, prog, a):
    """each while the database is away."""
    rd = lambda n, v: T('reading', sensor='h', at=f'2026-06-01T00:0{n}:00Z', value=v)      # noqa: E731
    a.save(rd(0, 0), who='sensors')
    c.stop('writer')
    s, r = a.save(rd(1, 1), T('device', id='x'), rd(2, 'x'), rd(0, 9), who='sensors', each=True, id='h1')
    check('away: of each, what never changes is held and the rest named', s == 200 and r['held'] and r['saved'] is False and
          [(w['place'], w['code']) for w in r['refused']] == [(1, 'away'), (2, 'malformed')] and r['added'] == 2, r)
    s, r = a.save(rd(1, 7), rd(3, 3), who='sensors', each=True)
    check('… one that waits with other content is named, and the others are held', s == 200 and [(w['place'], w['code']) for w in r['refused']] == [(0, 'waiting')]
          and r['added'] == 1, r)
    s, r = a.save(T('device', id='x'), who='sensors', each=True)
    check('… and only what can change: not saved', s == 503 and r['why'][0]['code'] == 'away', r)
    c.start('writer', c.w)
    wait('… back, each is judged on its own', lambda: [t['thing']['value'] for t in a.get('reading', where=[['sensor', '=', 'h']], order=['at'])[1].get('things', [])] == [0, 1, 3])
    s, r = a.ask('GET', '/v1/clashed', who='sensors')
    check('… and the clash holds only the one refused', len(r['clashed']) == 1 and [t['thing']['value'] for t in r['clashed'][0]['save']['things']] == [9]
          and 'now' not in r['clashed'][0]['why'][0], r)
    a.ask('POST', f"/v1/clashed/{r['clashed'][0]['id']}/seen", who='sensors')


def helper(c, prog, a):
    """client/khajana_client.py, against a khajana that is killed and started."""
    sys.path.insert(0, f'{ROOT}/client')
    import khajana_client as kc
    at = f'http://127.0.0.1:{a.port}'
    k = kc.Khajana(at, KEYS['office'], person='asha', timeout=20)
    s = kc.Khajana(at, KEYS['sensors'], timeout=20)
    k.save(kc.thing('device', {'id': 'n', 'watts': 0}))
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda _: [k.change('device', {'id': 'n'}, lambda d: {'watts': d['watts'] + 1}, tries=60) for _ in range(10)], range(6)))
    check('helper: six callers change one thing, none is lost', k.one('device', {'id': 'n'})[0]['watts'] == 60, k.one('device', {'id': 'n'}))
    check('helper: a question', k.ask('select watts from device where id = :id', id='n')['rows'] == [{'watts': 60}])
    check('helper: a removal, and nothing', k.change('device', {'id': 'n'}, lambda d: kc.REMOVE) is None and k.change('device', {'id': 'n'}, lambda d: None) is None)
    for what, act, error in (('makes no sense', lambda: k.save(kc.thing('device', {'id': 'n', 'watts': 'x'})), kc.Malformed),
                             ('somebody else changed it', lambda: (k.save(kc.thing('device', {'id': 'n2'})), k.save(kc.thing('device', {'id': 'n2', 'room': 'x'}))), kc.Clash),
                             ('a wrong key', lambda: kc.Khajana(at, 'x').get('device'), kc.Malformed)):
        try:
            act()
            check(f'helper: {what}', False)
        except kc.NotSaved as e:
            check(f'helper: {what}', type(e) is error, repr(e))

    class Loses(kc.Khajana):
        lost = 0

        def _one(self, address, method, path, body=None, person=None):
            said = super()._one(address, method, path, body, person)
            if path == '/v1/save' and self.lost < 2:
                self.lost += 1
                raise kc.Away([{'reason': 'lost', 'code': 'away'}], saved=None)
            return said
    r = Loses(at, KEYS['office']).save(kc.thing('device', {'id': 'lost'}))
    check('helper: an answer that is lost twice, and one row', r['added'] == 1 and len(k.get('device', which={'id': 'lost'}, history=True)['history']) == 1, r)
    # ── keep ──
    file, told = f'{prog.tmp}/keep.sqlite', []
    rd = lambda n, v=1: {'sensor': 'keep', 'at': f'2026-06-0{1 + n // 1000}T00:{n % 1000 // 60:02d}:{n % 60:02d}Z', 'value': v}      # noqa: E731
    keep = kc.Keep(s, file, lambda *x: told.append(x), longest_wait=1, batch=50)
    keep.keep('reading', [rd(n) for n in range(100)])
    check('keep: it is sent', keep.wait(20), keep.state())
    prog.kill()
    keep.keep('reading', [rd(n) for n in range(100, 200)] + [rd(5, 99), {'sensor': 'keep', 'value': 1}])
    try:
        k.save(kc.thing('device', {'id': 'q'}))
        check('helper: khajana is away', False)
    except kc.Away as e:
        check('helper: khajana is away, and that is said', e.saved is None, repr(e))
    time.sleep(.5)
    check('keep: khajana away, all of it waits and says why', keep.state()['waiting'] == 102 and 'does not answer' in str(keep.state()['why']), keep.state())
    keep.close()
    b = prog.start()
    s.workers = k.workers = [f'http://127.0.0.1:{b.port}']
    keep = kc.Keep(s, file, lambda *x: told.append(x), longest_wait=1, batch=50)
    check('keep: after both were stopped it all arrives', keep.wait(20), keep.state())
    n = k.ask("select count(*) as n, sum(value) as v from reading where sensor = 'keep'")['rows']
    check('… once each', n == [{'n': 200, 'v': 200}], n)
    check('… and those never taken are handed back, with why', [(x[1].get('value'), x[2]['code']) for x in told] == [(99, 'clash'), (1, 'malformed')], told)
    keep.keep('meter', [{'id': 1}])
    keep.keep('reading', [rd(300)])
    wait('keep: a kind nobody described waits, and holds up no other', lambda: keep.state()['waiting'] == 1 and 'meter' in keep.state()['why'])
    keep.close()
    small = kc.Keep(kc.Khajana(f'http://127.0.0.1:{port()}', 'x'), f'{prog.tmp}/small.sqlite', print, most_bytes=100_000)
    try:
        for n in range(100):
            small.keep('reading', [{'words': 'x' * 5000}])
        check('keep: a full file is told', False)
    except kc.Full:
        kept = small.state()['waiting']
        check('keep: a full file is told, and what it holds stays', 5 < kept < 30, kept)
    small.close()


# ── PostgreSQL: a writer, a copy, and what happens when they go ───────────────────────────────────────

class Cluster:
    def __init__(self, tmp):
        self.tmp, self.w, self.c = tmp, port(), port()
        self.run('initdb', '-D', f'{tmp}/writer', '-A', 'trust', '-U', 'boot', '--no-sync')
        self.start('writer', self.w)
        self.sql("CREATE ROLE khajana LOGIN NOSUPERUSER NOBYPASSRLS", 'postgres')
        self.sql('CREATE DATABASE khajana OWNER khajana', 'postgres')
        self.run('pg_basebackup', '-h', '127.0.0.1', '-p', str(self.w), '-U', 'boot', '-D', f'{tmp}/copy', '-R', '-X', 'stream', '-c', 'fast', '--no-sync')
        self.start('copy', self.c)

    def run(self, tool, *args):
        r = subprocess.run([f'{PG}/{tool}', *args], capture_output=True, text=True)
        if r.returncode:
            why = ''
            for log in glob.glob(f'{self.tmp}/*.log') if tool == 'pg_ctl' else ():     # its own words, for the folder goes
                with open(log, errors='replace') as f:
                    why += f'\n{os.path.basename(log)}: {f.read()[-600:]}'
            sys.exit(f'{tool}: {r.stderr or r.stdout}{why}')
        return r.stdout

    def start(self, which, p):
        # a server far from UTC, so nothing leans on its zone
        self.run('pg_ctl', '-D', f'{self.tmp}/{which}', '-l', f'{self.tmp}/{which}.log', '-w', '-o',
                 f"-p {p} -k {self.tmp} -c listen_addresses=127.0.0.1 -c max_connections=60 -c timezone=America/New_York", 'start')

    def stop(self, which):
        self.run('pg_ctl', '-D', f'{self.tmp}/{which}', '-m', 'immediate', '-w', 'stop')

    def sql(self, q, db='khajana', user='boot'):
        return self.run('psql', '-h', '127.0.0.1', '-p', str(self.w), '-U', user, '-d', db, '-At', '-v', 'ON_ERROR_STOP=1', '-c', q).strip()


class Program:
    def __init__(self, tmp, cluster):
        self.tmp, self.log = tmp, open(f'{tmp}/khajana.log', 'ab')
        with open(f'{tmp}/programs.json', 'w') as f:
            json.dump(PROGRAMS, f)
        self.env = {**os.environ, 'KHAJANA_DATABASE': f'postgresql://khajana@127.0.0.1:{cluster.w}/khajana',
                    'KHAJANA_COPY': f'postgresql://khajana@127.0.0.1:{cluster.c}/khajana', 'KHAJANA_PROGRAMS': f'{tmp}/programs.json',
                    'KHAJANA_HOLD': f'{tmp}/hold', 'KHAJANA_HELD_RED': '2', 'PYTHONPATH': ROOT}

    def act(self, what, **env):
        r = subprocess.run([sys.executable, '-m', 'khajana', what], env={**self.env, **env}, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def start(self):
        self.port = port()
        self.p = subprocess.Popen([sys.executable, '-m', 'khajana', 'serve'], env={**self.env, 'KHAJANA_BIND': f'127.0.0.1:{self.port}'},
                                  stdout=self.log, stderr=self.log)
        return up(Api(self.port), self.p)

    def kill(self, how=signal.SIGKILL):
        self.p.send_signal(how)
        self.p.wait(20)


def up(a, p=None):
    for _ in range(200):
        try:
            a.ask('GET', '/v1/health')
            return a
        except OSError:
            if p and p.poll() is not None:
                sys.exit('khajana did not start')
            time.sleep(.05)
    sys.exit('khajana did not answer')


def wait(what, test, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if (got := test()):
            return check(what, True)
        time.sleep(.1)
    check(what, False, got)


def fence(c):
    """In the database itself: one program's transaction does not see another's kind."""
    n = lambda program, kind: int(c.sql(f"BEGIN; SELECT set_config('khajana.program', '{program}', true); SELECT count(*) FROM thing_{kind}; COMMIT",      # noqa: E731
                                        user='khajana').splitlines()[2])
    check('the fence: a program sees its own kind', n('office', 'investor') > 0)
    check('the fence: another sees none of it', n('sensors', 'investor') == 0 and n('', 'investor') == 0)


def outage(c, prog, a):
    base = datetime(2026, 6, 1, tzinfo=timezone.utc)
    rd = lambda n, v: T('reading', sensor='out', at=iso(base + timedelta(minutes=n)), value=v)      # noqa: E731
    of = lambda **k: a.get('reading', where=[['sensor', '=', 'out']], order=['at'], **k)      # noqa: E731
    a.save(rd(0, 0), who='sensors')
    a.save(T('device', id='lamp2', name='Lamp two'))
    wait('the copy follows', lambda: of(age_ok=3600)[1].get('things'))
    check('a young enough answer may come from the copy, with its age', 'age_seconds' in of(age_ok=3600)[1])
    check('health is well', a.ask('GET', '/v1/health')[0] == 200, a.ask('GET', '/v1/health'))
    c.stop('writer')
    s, r = a.save(rd(1, 1), rd(2, 2), who='sensors')
    check('away: a write-once save is held', s == 200 and r['saved'] and r.get('held'), r)
    check('… and again', a.save(rd(1, 1), rd(2, 2), who='sensors')[0] == 200 and a.ask('GET', '/v1/health')[1]['held'] == 1, a.ask('GET', '/v1/health'))
    s, r = a.save(rd(1, 77), who='sensors')
    check('… with other content it is refused, though the database is away', s == 409, r)
    check('… and one that is malformed', a.save(T('reading', sensor='out', at=iso(base), value='x'), who='sensors')[0] == 422)
    s, r = a.save(T('device', id='lamp2', name='x'))
    check('away: a thing that changes is not saved', s == 503 and r['saved'] is False and r['again'], r)
    s, r = a.save(rd(3, 3), T('device', id='new', name='x'), who='sensors')
    check('away: a save of both is refused whole', s == 503 and a.ask('GET', '/v1/health')[1]['held'] == 1, r)
    a.save(rd(0, 55), who='sensors')                                           # the database has it with 0
    a.save(rd(4, 4), who='sensors')
    s, r = of()
    check('away: a get of what is newest is refused', s == 503, r)
    s, r = of(age_ok=3600)
    check('away: an old answer says its age and what waits', s == 200 and r['age_seconds'] >= 0 and r['waiting'] == 3 and len(r['things']) == 1, r)
    check('away: too old an answer is refused', of(age_ok=0)[0] == 503)
    s, r = of(if_away=3600)
    check('away: the newest, or this when it is away', s == 200 and r['age_seconds'] >= 0 and r['waiting'] == 3, r)
    s, r = a.ask('POST', '/v1/ask', {'sql': "select count(*) as n from reading where sensor = 'out'", 'if_away': 3600})
    check('away: a question too', s == 200 and r['rows'] == [{'n': 1}] and r['waiting'] == 3, r)
    check('away: a question of what is newest is refused', a.ask('POST', '/v1/ask', {'sql': 'select 1 as n from reading'})[0] == 503)
    time.sleep(2.2)
    s, h = a.ask('GET', '/v1/health')
    check('away: health is red, and says why', s == 503 and h['held'] == 3 and len(h['why']) == 2, h)
    prog.kill()
    a = prog.start()
    of = lambda **k: a.get('reading', where=[['sensor', '=', 'out']], order=['at'], **k)      # noqa: E731
    check('killed while holding: they are there after it starts', a.ask('GET', '/v1/health')[1]['held'] == 3, a.ask('GET', '/v1/health'))
    s, r = a.save(rd(5, 5), who='sensors')
    check('started while the database is away, it still takes a reading', s == 200 and r.get('held'), r)
    c.start('writer', c.w)
    s, r = 0, {}
    for _ in range(100):
        s, r = of()
        if s == 200:
            break
        time.sleep(.05)
    check('back: the first get that answers has every held one', [t['thing']['value'] for t in r.get('things', [])] == [0, 1, 2, 4, 5], r)
    h = a.get('reading', who='sensors', which={'sensor': 'out', 'at': iso(base + timedelta(minutes=1))}, history=True)[1]['history']
    check('… once each, late ones visible as late', len(h) == 1 and h[0]['reached'] > h[0]['accepted'], h)
    reached = [a.get('reading', who='sensors', which={'sensor': 'out', 'at': iso(base + timedelta(minutes=n))}, history=True)[1]['history'][0]['reached']
               for n in (1, 2, 4, 5)]
    check('… delivered in the order they were accepted', reached == sorted(reached) and reached[1] < reached[2] < reached[3], reached)
    s, h = a.ask('GET', '/v1/health')
    check('a held save that clashed: health is red', s == 503 and h['held'] == 0 and h['clashed'] == 1, h)
    check('… only its own program is told', a.ask('GET', '/v1/clashed')[1]['clashed'] == [])
    s, r = a.ask('GET', '/v1/clashed', who='sensors')
    check('… and gets it with the reason', r['clashed'][0]['save']['things'][0]['thing']['value'] == 55 and 'write-once' in r['clashed'][0]['why'][0]['reason'], r)
    check('… until it says it has seen it', a.ask('POST', f"/v1/clashed/{r['clashed'][0]['id']}/seen", who='sensors')[0] == 200
          and a.ask('GET', '/v1/health')[0] == 200, a.ask('GET', '/v1/health'))
    c.stop('copy')
    check('the copy gone: get answers from the writer', of(age_ok=3600)[0] == 200)
    check('… and health says so', a.ask('GET', '/v1/health')[1]['why'] == ['the copy is not reached'], a.ask('GET', '/v1/health'))
    c.start('copy', c.c)
    # connections the pool holds are dead now; nobody is told
    lost = []
    for n in range(8):                                      # often enough to meet khajana's own work, which asks the database too
        c.stop('writer')
        a.ask('GET', '/v1/health')                          # somebody who meets the database while it is away
        c.start('writer', c.w)
        lost += [n for _ in range(5) if not a.one('device', id='lamp2')[0]]
    check('a restart of the database costs nobody an answer', not lost, lost)
    return a


SECRET = {'identity': ['a', 'b'], 'fields': {'a': 'text', 'b': 'text', 'name': 'text'}, 'write_once': True}


def hard(c, prog, a):
    """What an independent reader broke in the first version."""
    at = lambda n: iso(datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(minutes=n))      # noqa: E731
    rd = lambda n, v: T('reading', sensor='hard', at=at(n), value=v)      # noqa: E731
    check('a kind logged and write-once', a.ask('PUT', '/v1/kinds/secret', SECRET, 'blind')[0] == 200)
    a.save(rd(0, 42), who='sensors')
    a.save(T('secret', a='s', b='s', name='Hidden Name'), who='blind')
    check('a first description that breaks off leaves nothing behind', broken_description(c, a))
    c.stop('writer')
    big = secrets.token_hex(230)
    check('what identifies a thing has a longest length', a.save(T('secret', a=big + 'x' * 30, b='z' * 501, name='n'), who='blind')[0] == 422)
    check('held: one that will clash whole', a.save(rd(1, 1), rd(0, 55), who='sensors')[1].get('held'))
    check('held: another program\'s that overlaps it', a.save(rd(1, 1), who='blind')[1].get('held'))
    check('held: a clash with what one may not see', a.save(T('secret', a='s', b='s', name='Guess'), who='blind')[1].get('held'))
    prog.kill()
    # a held save the database will refuse for a reason nobody foresaw: its row is made impossible while khajana is down
    c.start('writer', c.w)
    c.sql("ALTER TABLE thing_reading ADD CONSTRAINT unforeseen CHECK (change->>'value' <> '666')")
    c.stop('writer')
    a = prog.start()
    values = lambda: [t['thing']['value'] for t in a.get('reading', where=[['sensor', '=', 'hard']], order=['at'])[1].get('things', [])]      # noqa: E731
    a.save(rd(2, 666), who='sensors')
    a.save(rd(3, 3), who='sensors')
    # back, with many at the door at once: the first to come learns the descriptions while another delivers
    stop = threading.Event()
    hung = []

    def client(n):
        while not stop.is_set():
            t = time.monotonic()
            try:
                a.save(rd(10 + n, n), who='sensors') if n % 2 else a.ask('GET', '/v1/health')
            except OSError as e:
                hung.append(str(e))
            if time.monotonic() - t > 20:
                hung.append('slow')
    ts = [threading.Thread(target=client, args=(n,), daemon=True) for n in range(10)]
    [t.start() for t in ts]
    c.start('writer', c.w)
    wait('one save that cannot be kept does not stop the others', lambda: {42, 1, 3} <= set(values()) and 666 not in values())
    stop.set()
    [t.join(30) for t in ts]
    check('nobody hung', not hung and not any(t.is_alive() for t in ts), hung[:3])
    s, r = a.ask('GET', '/v1/clashed', who='sensors')
    check('each that failed is there with a reason', [x['save']['things'][0]['thing']['value'] for x in r['clashed']] == [1, 666], r)
    s, b = a.ask('GET', '/v1/clashed', who='blind')
    check('a clash shows nothing of what is kept', len(b['clashed']) == 1 and 'Hidden' not in json.dumps(b), b)
    for who, x in [('sensors', x) for x in r['clashed']] + [('blind', x) for x in b['clashed']]:
        a.ask('POST', f"/v1/clashed/{x['id']}/seen", who=who)
    # a database that answers and takes no writes, as after a failover
    c.sql('ALTER DATABASE khajana SET default_transaction_read_only = on')
    c.sql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'khajana'", 'postgres')
    s, r = a.save(rd(4, 4), who='sensors')
    check('a database that takes no writes is away: held', s == 200 and r.get('held'), r)
    check('… and health is red', a.ask('GET', '/v1/health')[0] == 503, a.ask('GET', '/v1/health'))
    c.sql('ALTER DATABASE khajana RESET default_transaction_read_only', 'postgres')
    c.sql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'khajana'", 'postgres')
    wait('… and it arrives when it takes them again', lambda: 4 in values())
    check('health is well again', a.ask('GET', '/v1/health')[0] == 200, a.ask('GET', '/v1/health'))
    check('health leaves nothing in the log of looks', c.sql("SELECT count(*) FROM khajana_looked WHERE kind = ''") == '0')
    return a


def broken_description(c, a):
    """The table cannot be made the first time; the second description names it otherwise."""
    c.sql('CREATE FUNCTION no() RETURNS event_trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION $m$no$m$; END $$; '
          'CREATE EVENT TRIGGER no ON ddl_command_end WHEN TAG IN ($t$CREATE TABLE$t$) EXECUTE FUNCTION no()'.replace('$t$', "'"))
    s1, _ = a.ask('PUT', '/v1/kinds/wide', {'identity': ['b'], 'fields': {'a': 'text', 'b': 'text'}}, 'blind')
    c.sql('DROP EVENT TRIGGER no; DROP FUNCTION no()')
    s2, _ = a.ask('PUT', '/v1/kinds/wide', {'identity': ['a'], 'fields': {'a': 'text', 'b': 'text'}}, 'blind')
    return (s1, s2, c.sql("SELECT count(*) FROM information_schema.columns WHERE table_name = 'thing_wide' AND column_name = 'i_a'")) == (500, 200, '1')


def killed(c, prog, a):
    """In the middle of a save of many: all or none."""
    for round_ in range(4):
        th = threading.Thread(target=lambda: _quiet(lambda: a.save(*[T('part', device=f'big{round_}', n=n, what='x' * 50) for n in range(4000)])))
        th.start()
        time.sleep(.12 + .12 * round_)
        prog.kill()
        th.join()
        a = prog.start()
        n = len(a.get('part', where=[['device', '=', f'big{round_}']])[1]['things'])
        check('killed in the middle of a save of many: all or none are there', n in (0, 4000), n)
    return a


def _quiet(act):
    try:
        act()
    except (OSError, http.client.HTTPException):
        pass


def clearing(c, prog, a):
    c.sql("UPDATE thing_device SET accepted = accepted - interval '100 days'; UPDATE thing_device SET accepted = now() WHERE seq = "
          "(SELECT max(seq) FROM thing_device d WHERE d.i_id = thing_device.i_id) AND i_id = 'lamp'")
    ids = [t['thing'] for t in a.get('device')[1]['things']]
    lamp = a.one('device', id='lamp')
    many = int(c.sql('SELECT count(*) FROM thing_device'))
    young = T('reading', sensor='young', at=iso(now()), value=1)
    a.save(young, who='sensors')
    rc, out = prog.act('clear', KHAJANA_KEEP='device=30,reading=30,looks=2000,saves=30')
    check('clear runs', rc == 0, out)
    check('old rows are gone', int(c.sql('SELECT count(*) FROM thing_device')) < many, out)
    check('each thing is as it was, and its mark too', [t['thing'] for t in a.get('device')[1]['things']] == ids and a.one('device', id='lamp') == lamp)
    s, r = a.get('device', which={'id': 'lamp'}, at=iso(now() - timedelta(days=60)))
    check('a time before the cut-off is refused, saying so', s == 422 and 'cleared' in r['why'][0]['reason'], r)
    check('old readings are gone whole, young ones stay', names(a.get('reading')[1], 'sensor') == ['young'], a.get('reading'))
    s, r = a.get('reading', which={'sensor': 't1', 'at': '2026-05-01T00:00:00Z'}, at=iso(now() - timedelta(days=60)))
    check('… also of a write-once kind', s == 422, r)
    check('an answer says from when a kind is kept', 'kept_from' in a.get('reading')[1])
    check('a kind once cleared cannot forget it', a.ask('PUT', '/v1/kinds/reading', {**READING, 'clear': False, 'clear_by': None}, 'sensors')[0] == 422)
    s, r = a.save(T('reading', sensor='t1', at='2026-05-01T00:00:00Z', value=20), who='sensors')
    check('a cleared reading sent again is refused', s == 409 and 'cleared' in r['why'][0]['reason'], r)
    check('a kind that did not ask is not cleared', prog.act('clear', KHAJANA_KEEP='investor=1')[0] != 0)


def on_stand_in():
    import uvicorn
    from khajana.app import application
    from khajana.service import Khajana, programs
    from stand_in import StandIn
    p = port()
    out = []
    k = Khajana(StandIn(), programs(json.dumps(PROGRAMS)), log_looks=True, log_keys=frozenset({'device'}), tell=out.append)
    srv = uvicorn.Server(uvicorn.Config(application(k), '127.0.0.1', p, log_level='critical'))
    threading.Thread(target=srv.run, daemon=True).start()
    a = up(Api(p))
    meaning(a)
    each(a)
    looks(a)
    lines_of(a, out)
    hard_lines(a, k, out)
    srv.should_exit = True
    behind()


def on_postgres(what, failures=0, **env):
    """A PostgreSQL and a copy of its own for each part, so the parts run beside each other."""
    tmp = tempfile.mkdtemp(prefix='khajana-')
    c = prog = None
    try:
        c = Cluster(tmp)
        prog = Program(tmp, c)
        prog.env |= env
        for _ in range(2):
            rc, out = prog.act('prepare')
            check('prepare can be repeated', rc == 0, out)
        a = prog.start()
        what(c, prog, a)
        rc, out = prog.act('prepare')
        check('prepare on a store in use', rc == 0, out)
        prog.kill(signal.SIGTERM)
        log = open(f'{tmp}/khajana.log').read()
        check('looks that are not logged have no line', 'KHAJANA_LOG' in prog.env or 'security who=' not in log)
        check('only failures made on purpose are in the log', log.count(' failed\n') + log.count('cannot be kept') == failures, log[-3000:])
    finally:
        if prog and getattr(prog, 'p', None) and prog.p.poll() is None:
            prog.kill()
        if c:
            for w in ('copy', 'writer'):
                subprocess.run([f'{PG}/pg_ctl', '-D', f'{tmp}/{w}', '-m', 'immediate', 'stop'], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


def _meaning(c, prog, a):
    meaning(a)
    each(a)
    looks(a)
    lines_of(a, open(f'{prog.tmp}/khajana.log').read().splitlines())
    fence(c)
    clearing(c, prog, a)


def _outage(c, prog, a):
    describe(a)
    killed(c, prog, outage(c, prog, a))


def _asking(c, prog, a):
    describe(a)
    asking(c, prog, a)


def _large(c, prog, a):
    describe(a)
    large(c, prog, a)


def _two(c, prog, a):
    describe(a)
    two(c, prog, a)


def _workers(c, prog, a):
    describe(a)
    workers(c, prog, a)


def _helper(c, prog, a):
    describe(a)
    held_each(c, prog, a)
    helper(c, prog, a)


def _hard(c, prog, a):
    describe(a)
    hard(c, prog, a)


COMMIT = '0123456789abcdef0123456789abcdef01234567'


def _server(c, prog, a):
    """What a server needs of it."""
    describe(a)
    prog.kill(signal.SIGTERM)
    sock = f'{prog.tmp}/s'
    prog.env |= {'KHAJANA_ENV': 'staging', 'KHAJANA_NAME': 'rooms', 'KHAJANA_COMMIT': COMMIT, 'KHAJANA_CHECK_KEY': KEYS['check']}
    rc, out = prog.act('prepare')
    check('a copy takes its database', rc == 0, out)
    rc, out = prog.act('prepare', KHAJANA_NAME='others')
    check('another copy pointed at it is refused', rc != 0 and "the copy 'rooms'" in out, out)
    a = prog.start()
    h = a.ask('GET', '/v1/health')[1]
    check('health says which copy, ground and commit', (h['name'], h['environment'], h['commit']) == ('rooms', 'staging', COMMIT) and h['since'], h)
    here = {'KHAJANA_BIND': f'127.0.0.1:{a.port}'}
    for n in ('first', 'second', 'third'):
        rc, out = prog.act('check', **here)
        check(f'the proof passes, the {n} time', rc == 0 and 'was not tried' in out, out)
    rc, out = prog.act('check', **here, KHAJANA_CHECK_KEY=KEYS['visitor'])
    check('the proof fails for a key that may not, naming the step', rc == 1 and 'describing' in out, out)
    rc, out = prog.act('check', **here, KHAJANA_ADDRESS=f'127.0.0.1:{port()}')
    check('works, and not at its name: 3', rc == 3 and 'does not at' in out, out)
    rc, out = prog.act('check', KHAJANA_BIND=f'127.0.0.1:{port()}')
    check('nobody answers: 1', rc == 1, out)
    rc, out = prog.act('health', **here)
    check('health can be asked from beside it', rc == 0 and json.loads(out)['commit'] == COMMIT, out)

    def info(who):
        k = http.client.HTTPConnection('127.0.0.1', a.port, timeout=20)
        k.request('GET', '/actuator/info', headers={'X-Client-Identity': who} if who else {})
        x = k.getresponse()
        return x.status, x.read().decode()
    s, text = info('monitoring@staging')
    check('the monitoring reads what it needs', s == 200 and json.loads(text)['commit'] == COMMIT
          and (not MANIFEST or {n['key']: n['ok'] for n in json.loads(text)['requirements']}['KHAJANA_DATABASE']), text)
    check('… and no value of a setting', not any(v in text for k, v in prog.env.items() if k.startswith('KHAJANA_') and k not in
          ('KHAJANA_ENV', 'KHAJANA_NAME', 'KHAJANA_COMMIT', 'KHAJANA_HELD_RED')), text)
    check('nobody else does', [info(w)[0] for w in ('', 'monitoring@production', 'office@staging')] == [403] * 3)

    many = [subprocess.Popen([sys.executable, '-m', 'khajana', 'check'], env={**prog.env, **here}, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True) for _ in range(6)]
    outs = [m.communicate()[0] for m in many]
    check('six proofs at one moment all pass', not any(m.returncode for m in many), outs)
    lost = subprocess.run([sys.executable, '-m', 'khajana', 'serve'], capture_output=True, text=True, timeout=30,
                          env={**prog.env, 'KHAJANA_BIND': f'127.0.0.1:{port()}', 'KHAJANA_NAME': 'others', 'KHAJANA_HOLD': f'{prog.tmp}/hold3'})
    check("another copy does not start on this one's database", lost.returncode == 1 and "the copy 'rooms'" in lost.stderr, lost.stderr)

    # a program added to the file sees its kinds after a restart alone; one taken away sees nothing
    a.save(T('part', device='x', n=1, what='seen'))
    check('a program is refused a kind it was not given', a.get('part', who='sensors')[0] == 403)
    PROGRAMS['programs']['sensors']['get'].append('part')
    with open(prog.env['KHAJANA_PROGRAMS'], 'w') as f:
        json.dump(PROGRAMS, f)
    prog.kill(signal.SIGTERM)
    a = prog.start()
    check('a program given a kind sees it after a restart', names(a.get('part', who='sensors')[1], 'what') == ['seen'], a.get('part', who='sensors'))
    PROGRAMS['programs']['sensors']['get'].remove('part')
    with open(prog.env['KHAJANA_PROGRAMS'], 'w') as f:
        json.dump(PROGRAMS, f)

    check('prepare ends well beside a copy that runs', prog.act('prepare')[0] == 0)
    check('… and takes nothing from it: it still knows the programs it started with', names(a.get('part', who='sensors')[1], 'what') == ['seen'])
    prog.kill(signal.SIGTERM)
    a = prog.start()
    see = lambda: c.sql("BEGIN; SELECT set_config('khajana.program', 'sensors', true); SELECT count(*) FROM thing_part; COMMIT",    # noqa: E731
                        user='khajana').splitlines()[2]
    check('… after a restart one taken from the file is refused, and by the fence too', a.get('part', who='sensors')[0] == 403 and see() == '0', see())

    # a restart beside a long read of a table whose programs changed
    PROGRAMS['programs']['sensors']['get'].append('part')
    with open(prog.env['KHAJANA_PROGRAMS'], 'w') as f:
        json.dump(PROGRAMS, f)
    prog.kill(signal.SIGTERM)
    get = subprocess.Popen([f'{PG}/psql', '-h', '127.0.0.1', '-p', str(c.w), '-U', 'boot', '-d', 'khajana', '-c',
                            'BEGIN; SELECT count(*) FROM thing_part; SELECT pg_sleep(9); COMMIT'], stdout=subprocess.DEVNULL)
    time.sleep(.5)
    t = time.monotonic()
    a = prog.start()
    check('it starts beside a long read', time.monotonic() - t < 6, time.monotonic() - t)
    t = time.monotonic()
    check('… answers at once for the other kinds', a.get('device')[0] == 200 and time.monotonic() - t < 1, time.monotonic() - t)
    s, r = a.get('part', who='sensors')
    check('… does not tell the added program that nothing is there', s == 503 and 'not open to sensors yet' in r['why'][0]['reason'], r)
    check('… says so in its health', 'part' in ' '.join(a.ask('GET', '/v1/health')[1]['why']), a.ask('GET', '/v1/health'))
    slow = 0.0
    while get.poll() is None:
        t = time.monotonic()
        s, r = a.save(T('part', device='busy', n=time.monotonic_ns(), what='x'))
        slow = max(slow, time.monotonic() - t if s == 200 else 99)
    check('… and takes the saves of those who passed before, none waiting long', slow < 3, slow)
    wait('… and opens the kind by itself once it can', lambda: a.get('part', who='sensors')[0] == 200 and a.ask('GET', '/v1/health')[0] == 200)
    PROGRAMS['programs']['sensors']['get'].remove('part')

    # a stop lets a save under way finish
    said = []
    lock = subprocess.Popen([f'{PG}/psql', '-h', '127.0.0.1', '-p', str(c.w), '-U', 'boot', '-d', 'khajana', '-c',
                             'BEGIN; LOCK TABLE thing_part IN EXCLUSIVE MODE; SELECT pg_sleep(2); COMMIT'], stdout=subprocess.DEVNULL)
    time.sleep(.4)
    th = threading.Thread(target=lambda: said.append(a.save(T('part', device='late', n=1, what='x'))))
    th.start()
    time.sleep(.4)
    prog.kill(signal.SIGTERM)
    th.join()
    lock.wait()
    check('a stop lets a save under way finish', said and said[0][0] == 200, said)

    # the socket
    prog.env['KHAJANA_BIND'] = f'unix:{sock}'

    def on_socket():
        p = subprocess.Popen([sys.executable, '-m', 'khajana', 'serve'], env=prog.env, stdout=prog.log, stderr=prog.log)
        for _ in range(100):
            if p.poll() is not None or prog.act('health')[0] == 0:
                break
        return p
    p = on_socket()
    check('it answers on a socket', prog.act('check')[0] == 0, prog.act('check'))
    second = subprocess.run([sys.executable, '-m', 'khajana', 'serve'], env={**prog.env, 'KHAJANA_HOLD': f'{prog.tmp}/hold2'}, capture_output=True, text=True)
    check('a socket somebody answers on is not taken', second.returncode != 0 and 'in use' in second.stderr and prog.act('check')[0] == 0, second.stderr)
    p.kill()
    p.wait()
    p = on_socket()
    check('a socket left by a kill does not stop a start', os.path.exists(sock) and prog.act('check')[0] == 0)
    p.terminate()
    p.wait(20)
    del prog.env['KHAJANA_BIND']
    prog.start()


def by_itself():
    """What the log says when what khajana does every few seconds meets, one after another, no database, a commit that was not
    answered, and a true failure."""
    import asyncio
    import logging
    from khajana.app import application
    from khajana.bottom import Away, Unsure
    told, meets, met = [], [Away(), Unsure(), RuntimeError('boom')], threading.Event()

    class Meets:
        def tend(self):
            if not meets:
                met.set()
                return 0
            raise meets.pop(0)

    class Told(logging.Handler):
        def emit(self, r):
            told.append(str(r.exc_info[1]) if r.exc_info else r.getMessage())

    async def live():
        app = application(Meets(), deliver_every=.01)
        async with app.router.lifespan_context(app):
            await asyncio.to_thread(met.wait, 20)
    log, h = logging.getLogger('khajana'), Told()
    log.addHandler(h)
    log.propagate = False
    try:
        asyncio.run(live())
    finally:
        log.removeHandler(h)
        log.propagate = True
    return told if met.is_set() else ['it stopped']


def on_paper():
    """What can be read without running anything."""
    code = {n: open(n).read() for n in glob.glob(f'{ROOT}/khajana/**/*.py', recursive=True)}
    read = set(re.findall(r"(?:need|said|environ\.get)\('(KHAJANA_[A-Z_]+)'", ' '.join(code.values())))
    if MANIFEST:
        with open(f'{ROOT}/service.json') as f:
            man = json.load(f)
        check('the manifest names every setting the code reads, and no other', read == {x['key'] for x in man['requires']},
              read ^ {x['key'] for x in man['requires']})
        from khajana.actuator import OPTIONAL
        spare = {x['key'] for x in man['requires'] if not x['required_by']}
        check('what the manifest needs of nobody is optional for the monitoring too', OPTIONAL == spare, OPTIONAL ^ spare)
        from khajana.app import application
        from khajana.service import Khajana, programs
        from stand_in import StandIn
        served = {(re.sub(':int', '', x.path), m) for x in application(Khajana(StandIn(), programs(json.dumps(PROGRAMS)))).routes for m in x.methods - {'HEAD'}}
        check('the manifest names every address, and no other', served == {(x['path'], m) for x in man['identity']['routes'] for m in x['methods']}, served)
    noise = by_itself()
    check('the database going away under what khajana does by itself is not told as a failure', noise == ['boom'], noise)
    help_ = code[f'{ROOT}/khajana/__main__.py'].split('"""')[1]
    check('the help names every setting', all(k in help_ for k in read), [k for k in read if k not in help_])
    from khajana.service import programs as read_programs
    said = lambda v: json.dumps({'programs': {'x': {'key_sha256': 'a' * 64, **v}}})                                # noqa: E731
    check('a program may ask in SQL unless it is said not to', read_programs(said({}))['x'].ask and not read_programs(said({'ask': False}))['x'].ask)
    try:
        read_programs(said({'ask': 'false'}))
        check('… and a word in place of false is refused', False)
    except SystemExit:
        check('… and a word in place of false is refused', True)
    good_one = "op.add_column('x', sa.Column('y', sa.Text))"
    bad_ones = ("op.drop_column('x', 'y')", "op.add_column('x', sa.Column('y', sa.Text, nullable=False))", "op.execute('ALTER TABLE x RENAME y TO z')")
    check('what takes from the version before is told from what adds', not takes(good_one) and all(map(takes, bad_ones)))
    found = [n for n, t in code.items() if '/versions/' in n and takes(t.split('def upgrade')[1].split('def downgrade')[0])]
    check('no revision takes anything from the version before', not found, found)


def takes(revision):
    """The version before runs on the tables again when a deploy goes back, so nothing it uses goes and nothing it does not
    know is demanded."""
    return bool(re.search(r'drop|rename|alter_column|delete|truncate|set not null', revision, re.I)
                or any('nullable=False' in x and 'server_default' not in x for x in revision.split('op.')
                       if x.startswith('add_column')))


PARTS = {'paper': on_paper, 'server': lambda: on_postgres(_server), 'stand-in': on_stand_in, 'meaning': lambda: on_postgres(_meaning, KHAJANA_LOG='on', KHAJANA_LOG_KEYS='device'), 'outage': lambda: on_postgres(_outage),
         'hard': lambda: on_postgres(_hard, 2), 'asking': lambda: on_postgres(_asking), 'large': lambda: on_postgres(_large), 'helper': lambda: on_postgres(_helper),
         'two': lambda: on_postgres(_two), 'workers': lambda: on_postgres(_workers)}


def main():
    if sys.argv[1:]:
        PARTS[sys.argv[1]]()
        print(f'{sys.argv[1]}: {good} ok, {bad} failed')
        return bool(bad)
    started = time.monotonic()
    runs = {n: subprocess.Popen([sys.executable, __file__, n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for n in PARTS}
    with concurrent.futures.ThreadPoolExecutor(len(runs)) as pool:
        outs = dict(zip(runs, pool.map(lambda r: r.communicate()[0], runs.values())))
    for n, out in outs.items():
        print('\n'.join(x for x in out.splitlines() if ' /v1/' not in x), flush=True)
    ok = not any(r.returncode for r in runs.values())
    print(f'in {time.monotonic() - started:.0f} s: khajana {"works" if ok else "DOES NOT WORK"}')
    return not ok


if __name__ == '__main__':
    sys.exit(main())
