"""The proof that a copy works: what any program does, done by a program of its own on a kind of its own, khajana_check."""
from __future__ import annotations

import http.client
import json
import secrets
import socket
import ssl
import time
import urllib.parse

KIND = {'identity': ['id'], 'fields': {'id': 'text', 'word': 'text'}, 'clear': True}


class NotWorking(Exception):
    """The step that failed."""


class Door:
    """Where a khajana answers: unix:/path, host:port, or an https name."""

    def __init__(self, where: str, timeout: float = 75):     # a get waits for what is held to be delivered
        self.where, self.timeout = where, timeout

    def _connection(self) -> http.client.HTTPConnection:
        if self.where.startswith('unix:'):
            c = http.client.HTTPConnection('khajana', timeout=self.timeout)
            c.sock = socket.socket(socket.AF_UNIX)
            c.sock.settimeout(self.timeout)
            c.sock.connect(self.where[5:])
            return c
        if self.where.startswith('https://'):
            u = urllib.parse.urlsplit(self.where)
            return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=self.timeout, context=ssl.create_default_context())
        host, _, port = self.where.removeprefix('http://').rstrip('/').rpartition(':')
        return http.client.HTTPConnection(host, int(port), timeout=self.timeout)

    def ask(self, method: str, path: str, body=None, key: str = '') -> tuple[int, dict]:
        try:
            c = self._connection()
            try:
                c.request(method, path, None if body is None else json.dumps(body), {'X-Khajana-Key': key} if key else {})
                r = c.getresponse()
                return r.status, json.loads(r.read())
            finally:
                c.close()
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise NotWorking(f'{method} {path} at {self.where}: {type(e).__name__}: {e}')


class _Another(Exception):
    """Another proof is under way at the same moment."""


def check(door: Door, key: str) -> None:
    for again in range(9, -1, -1):
        try:
            return _check(door, key)
        except _Another as e:
            if not again:
                raise NotWorking(str(e))
            time.sleep(secrets.randbelow(300) / 1000)


def _check(door: Door, key: str) -> None:
    def step(what, method, path, body, status=200, other=NotWorking):
        got, said = door.ask(method, path, body, key)
        if got != status:
            raise (other if got == 409 else NotWorking)(f'{what}: {got} in place of {status}: {json.dumps(said)[:300]}')
        return said

    def thing(word, mark):
        return {'things': [{'kind': 'khajana_check', 'thing': {'id': 'proof', 'word': word}, 'mark': mark}]}
    step('describing', 'PUT', '/v1/kinds/khajana_check', KIND)
    one = {'kind': 'khajana_check', 'which': {'id': 'proof'}}
    there = step('getting', 'POST', '/v1/get', one)['things']
    mark, word = there[0]['mark'] if there else None, secrets.token_hex(8)
    new = step('saving', 'POST', '/v1/save', thing(word, mark), other=_Another)['things'][0]['mark']
    back = step('getting it back', 'POST', '/v1/get', one)['things']
    if not back or back[0]['thing']['word'] != word or back[0]['mark'] != new or new == mark:
        raise _Another(f'what was got back is not what was saved: {json.dumps(back)[:300]}')
    rows = step('asking in SQL', 'POST', '/v1/ask', {'sql': 'SELECT count(*) AS n FROM khajana_check WHERE id = :id', 'with': {'id': 'proof'}})['rows']
    if rows != [{'n': 1}]:
        raise NotWorking(f'a question in SQL answers {json.dumps(rows)[:300]}')
    step('refusing a save with an old mark', 'POST', '/v1/save', thing(secrets.token_hex(8), mark), 409)
