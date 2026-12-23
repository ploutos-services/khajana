#!/usr/bin/env python3
"""The README's first steps, against the demo khajana, each answer checked:   python3 demo/try.py [http://127.0.0.1:8080]"""
import json
import secrets
import sys
import urllib.error
import urllib.request

WHERE = sys.argv[1] if sys.argv[1:] else 'http://127.0.0.1:8080'
lamp = f'porch-{secrets.token_hex(3)}'                          # a new one each run


def ask(method, path, body, status=200):
    r = urllib.request.Request(WHERE + path, json.dumps(body).encode(), {'X-Khajana-Key': 'demo-key'}, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as a:
            got, said = a.status, json.load(a)
    except urllib.error.HTTPError as e:
        got, said = e.code, json.load(e)
    print(f'{method} {path} {json.dumps(body)}\n  {got} {json.dumps(said)}\n')
    if got != status:
        sys.exit(f'expected {status}')
    return said


def save(mark=None, status=200, **thing):
    return ask('POST', '/v1/save', {'things': [{'kind': 'lamp', 'thing': {'id': lamp, **thing}, **({'mark': mark} if mark else {})}]}, status)


print('describe a kind of thing, once')
ask('PUT', '/v1/kinds/lamp', {'identity': ['id'], 'fields': {'id': 'text', 'room': 'text', 'watts': 'number'}})
print('save one, and get it back with its mark')
save(room='porch', watts=9)
one = {'kind': 'lamp', 'which': {'id': lamp}}
mark = ask('POST', '/v1/get', one)['things'][0]['mark']
print('change it: say which one you saw')
save(mark, room='hall')
print('somebody who saw the old one is told, and nothing is overwritten')
save(mark, status=409, room='attic')
print('it is in the hall now, and its history is all there')
assert ask('POST', '/v1/get', one)['things'][0]['thing']['room'] == 'hall'
ask('POST', '/v1/get', {**one, 'history': True})
print('how many watts are in each room, asked in SQL')
rows = ask('POST', '/v1/ask', {'sql': 'select room, sum(watts) as watts from lamp where id = :id group by room', 'with': {'id': lamp}})['rows']
assert rows == [{'room': 'hall', 'watts': 9}]
print('who looked at it')
ask('POST', '/v1/looked', {'from': '2020-01-01T00:00:00Z', 'to': '2100-01-01T00:00:00Z', 'kind': 'lamp'})
print('khajana works')
