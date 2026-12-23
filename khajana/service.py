"""One khajana: who may ask what, the outage, the log of looks. app.py gives it an address."""
from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from . import __version__
from .bottom import Away, Bottom, Others, Raced, Unsure
from .hold import Hold
from .kinds import Kind, Wrong, describe, dumps, loads, time_of
from .rules import Get, NotSaved, Save, _object

log = logging.getLogger('khajana')


class Refused(Exception):
    """The caller is known, or not, and may not do this."""
    def __init__(self, words: str, status: int = 403):
        super().__init__(words)
        self.status = status


class Program:
    def __init__(self, name: str, said: dict):
        _object(said, f'program {name}', {'key_sha256', 'save', 'get', 'describe', 'looked'})
        self.name, self.key = name, said['key_sha256']
        self.save, self.get, self.describe = (set(said.get(k, [])) for k in ('save', 'get', 'describe'))
        self.looked = said.get('looked', False)


def programs(text: str) -> dict[str, Program]:
    said = _object(loads(text), 'the programs', {'programs'})['programs']
    out = {n: Program(n, p) for n, p in said.items()}
    for p in out.values():
        if not isinstance(p.key, str) or len(p.key) != 64 or p.name in ('', '*'):
            raise SystemExit(f'KHAJANA_PROGRAMS: {p.name!r} needs a name and key_sha256, the sha256 of its key in hex')
    if len({p.key for p in out.values()}) != len(out):
        raise SystemExit('KHAJANA_PROGRAMS: two programs have the same key')
    return out


def owners(progs: dict[str, Program]) -> dict[str, list[str]]:
    """For each kind, the programs that reach it; the one that describes it first."""
    out: dict[str, list[str]] = {}
    for how in ('describe', 'save', 'get'):
        for p in sorted(progs.values(), key=lambda p: p.name):
            for k in getattr(p, how):
                if p.name not in out.setdefault(k, []):
                    out[k].append(p.name)
    return out


def _utc() -> datetime:
    return datetime.now(timezone.utc)


class Khajana:
    def __init__(self, bottom: Bottom, progs: dict[str, Program], hold: Hold | None = None, most: int = 10_000,
                 held_red: float = 300, clock: Callable[[], datetime] = _utc, about: dict | None = None):
        self.b, self.programs, self.hold, self.most, self.held_red, self.clock = bottom, progs, hold, most, held_red, clock
        self.about = about or {}                            # which copy this is, said in its health
        self._kinds: dict[str, Kind] = {}
        self._known = False
        self._not_open: dict[str, set[str]] = {}            # kinds whose fence is not yet as the settings say, and who passes it
        self._try_at, self._try_after = 0.0, 1.0
        self._kinds_lock = threading.Lock()
        try:
            self.learn()
        except Others:
            raise
        except (Away, Unsure):
            if hold:
                self._kinds = {n: describe(n, s) for n, s in hold.remembered().items()}

    # ── who ───────────────────────────────────────────────────────────────────────────────────────────
    def program(self, key: str | None) -> Program:
        digest = hashlib.sha256((key or '').encode()).hexdigest()
        found = [p for p in self.programs.values() if hmac.compare_digest(p.key, digest)]
        if not found:
            raise Refused('no program has this key', 401)
        return found[0]

    # ── the descriptions ──────────────────────────────────────────────────────────────────────────────
    def learn(self) -> None:
        with self._kinds_lock:
            first = not self._known
            if first and self.about.get('name') and (whose := self.b.whose()) not in (None, self.about['name']):
                raise Others(f'it is that of the copy {whose!r}')
            with self.b.touch('') as tx:
                kinds = tx.kinds()
            if first:                                       # a program the settings name since the last start sees its kinds
                self._not_open = self.b.refence()
            self._kinds, self._known = kinds, True
        if self.hold:                                       # not under the lock above: deliver() holds the hold's
            self.hold.remember({n: k.said() for n, k in kinds.items()})

    def kinds(self, name: Any = None) -> dict[str, Kind]:
        if not self._known or (name is not None and name not in self._kinds):
            try:
                self.learn()
            except Others:
                raise
            except (Away, Unsure):
                if not self._kinds:
                    raise Away()
        return self._kinds

    def tend(self) -> int:
        """What khajana does by itself, every few seconds: the kinds read, what waits delivered, the fences put right."""
        self.kinds()
        try:
            return self.deliver()
        finally:
            if self._not_open and time.monotonic() >= self._try_at:
                self._not_open = self.b.refence()
                self._try_after = min(self._try_after * 2, 60)
                self._try_at = time.monotonic() + self._try_after

    def _open(self, program: str, names) -> None:
        """Behind a fence that is not open to it yet a program would see nothing, which is not true."""
        for n in names:
            if program not in self._not_open.get(n, {program}):
                raise Away(f'{n} is not open to {program} yet, for somebody reads it at length')

    def describe(self, p: Program, name: str, said: Any) -> dict:
        if name not in p.describe:
            raise Refused(f'{p.name} does not describe {name}')
        self.kinds()
        for _ in range(5):
            try:
                with self.b.touch(p.name, alone=(name,)) as tx:
                    before = tx.kinds().get(name)
                    k = describe(name, said, before)
                    if k != before:
                        tx.describe(k, p.name)
                break
            except Raced:
                continue
        self.learn()
        return {'kind': name, **k.said()}

    @staticmethod
    def _names(body: Any) -> set[str]:
        parts = [body.get(part) for part in ('things', 'all')] if isinstance(body, dict) else []
        return {t.get('kind') for part in parts if isinstance(part, list) for t in part
                if isinstance(t, dict) and isinstance(t.get('kind'), str)}

    # ── save ──────────────────────────────────────────────────────────────────────────────────────────
    def save(self, p: Program, person: str | None, body: Any, request: str | None = None) -> dict:
        names = self._names(body)
        for n in sorted(names):
            if n not in p.save:
                raise Refused(f'{p.name} does not save {n}')
        kinds = self.kinds()
        if names - set(kinds):
            kinds = self.kinds(sorted(names - set(kinds))[0])
        s = Save(body, kinds)
        self._open(p.name, names)
        accepted = self.clock()
        try:
            self.deliver()
            return self._keep(p.name, person, s, accepted)
        except NotSaved as e:
            raise NotSaved(self._may_see(p, person, e.why, kinds, request))
        except Away:
            if not s.write_once:
                raise
            return self._held(p, person, body, s, accepted)
        except Unsure:
            if s.write_once and self.hold:                 # saved or not, once more does no harm
                return self._held(p, person, body, s, accepted)
            raise

    def _keep(self, program: str, person: str | None, s: Save, accepted: datetime) -> dict:
        for _ in range(20):
            try:
                with self.b.touch(program, s.share, s.alone) as tx:
                    return s.keep(tx, program, person, accepted)
            except Raced:
                continue
        raise Unsure()

    def _held(self, p: Program, person, body, s: Save, accepted: datetime) -> dict:
        if self.hold is None:
            raise Away()
        which = self.hold.put(p.name, person, accepted, body, [(f'{k.name} {dumps(key)}', rest) for k, key, rest, _, _ in s.items])
        if which:
            name, _, key = which.partition(' ')
            raise NotSaved([{'kind': name, 'which': loads(key), 'reason': f'{name} is write-once, and this one is waiting to be '
                             'kept with other content', 'now': None, 'mark': None}])
        return {'saved': True, 'held': True, 'added': len(s.items),
                'things': [{'kind': k.name, 'which': key, 'mark': '1'} for k, key, _, _, _ in s.items]}

    def _may_see(self, p: Program, person, why: list[dict], kinds, request) -> list[dict]:
        """A refusal shows what is there now: a look like any other, for those who may look."""
        shown = {}
        for w in why:
            if w['now'] is not None:
                if w['kind'] not in p.get:
                    w['now'] = None
                elif kinds[w['kind']].log_gets:
                    shown.setdefault(w['kind'], []).append(w['which'])
        if shown:
            try:
                with self.b.touch(p.name) as tx:
                    for k, which in shown.items():
                        tx.looked(self._line(p, person, k, True, which, {'after': 'a save that was refused'}, request))
            except (Away, Unsure):
                for w in why:
                    if w['kind'] in shown:
                        w['now'] = None
        return why

    # ── the outage ────────────────────────────────────────────────────────────────────────────────────
    def deliver(self) -> int:
        """Everything that waits, in the order it was accepted. Away, when the database still is."""
        n = 0
        if self.hold is None or self.hold.first() is None:
            return n
        kinds = self.kinds()                                # before the hold's lock, never inside it
        with self.hold.lock:
            while held := self.hold.first():
                try:
                    self._open(held['program'], self._names(held['body']))
                    self._keep(held['program'], held['person'], Save(held['body'], kinds), held['accepted'])
                    self.hold.done(held)
                except NotSaved as e:
                    self.hold.done(held, [{n: w[n] for n in ('kind', 'which', 'reason')} for w in e.why])    # not what is there: that is a look
                except Wrong as e:
                    self.hold.done(held, [{'reason': str(e)}])
                except Unsure:
                    raise Away()
                except Away:
                    raise
                except Exception:                           # one save that cannot be kept does not stop the others
                    log.exception('a held save of %s cannot be kept', held['program'])
                    self.hold.done(held, [{'reason': 'the database refused it; the log of khajana says why'}])
                n += 1
        return n

    # ── get ───────────────────────────────────────────────────────────────────────────────────────────
    def _line(self, p, person, kind, given, which, asked, request) -> dict:
        return {'at': self.clock(), 'program': p.name, 'person': person, 'kind': kind, 'given': given, 'which': which,
                'asked': asked, 'request': request}

    def get(self, p: Program, person: str | None, body: Any, request: str | None = None) -> dict:
        name = body.get('kind') if isinstance(body, dict) else None
        kinds = self.kinds()
        if isinstance(name, str) and name not in kinds:
            kinds = self.kinds(name)
        k = kinds.get(name) if isinstance(name, str) else None
        if not isinstance(name, str) or name not in p.get:
            if k and k.log_gets:
                which = body.get('which')
                with self.b.touch(p.name) as tx:
                    tx.looked(self._line(p, person, name, False, [which] if isinstance(which, dict) else [], self._asked(body), request))
            raise Refused(f'{p.name} does not get {name}')
        g = Get(body, kinds, self.most)
        self._open(p.name, [name])
        for _ in range(5):
            try:
                self.deliver()
                if g.age_ok and not k.log_gets and not (self.hold and self.hold.first()):
                    try:                                    # a copy will do, if it is young enough
                        with self.b.look(p.name) as (tx, age):
                            if age <= g.age_ok:
                                return {**g.answer(tx)[0], 'age_seconds': round(age, 1)}
                    except (Away, Unsure):
                        pass
                with self.b.touch(p.name) as tx:
                    out, which = g.answer(tx)
                    if k.log_gets:                          # in the same act: what cannot be logged is not handed out
                        tx.looked(self._line(p, person, name, True, which, self._asked(body), request))
                return {**out, 'age_seconds': 0}
            except Raced:
                continue
            except (Away, Unsure):
                if k.log_gets:
                    raise Away('its looks are logged, and the log cannot be written')
                if g.age_ok is None:
                    raise Away()
                with self.b.look(p.name) as (tx, age):
                    if age > g.age_ok:
                        raise Away(f'the copy may be {age:.0f} seconds old')
                    out = {**g.answer(tx)[0], 'age_seconds': round(age, 1)}
                    if self.hold:
                        out['waiting'] = self.hold.state()['held']
                    return out
        raise Away()

    @staticmethod
    def _asked(body: dict) -> dict:
        """What was asked, without the values asked for: a name typed into a search is a name."""
        out = {n: body[n] for n in ('at', 'history', 'order', 'newest_for', 'limit') if body.get(n)}
        if isinstance(body.get('where'), list):
            out['where'] = [c[:2] for c in body['where'] if isinstance(c, list)]
        return loads(dumps(out))

    def looked(self, p: Program, body: Any) -> dict:
        if not p.looked:
            raise Refused(f'{p.name} does not read the log of looks')
        body = _object(body, 'a question of the log', {'from', 'to', 'kind'})
        if not isinstance(body.get('kind'), (str, type(None))):
            raise Wrong('kind is a name')
        start, end = (datetime.fromisoformat(time_of(body.get(n))) for n in ('from', 'to'))
        with self.b.touch(p.name) as tx:
            lines = tx.who_looked(start, end, body.get('kind'))
        return {'looks': [{'at': time_of(r['at']), **{n: r[n] for n in
                           ('program', 'person', 'kind', 'given', 'which', 'asked', 'request')}} for r in lines]}

    # ── old history, and health ───────────────────────────────────────────────────────────────────────
    def clear(self, kind: str, before: datetime) -> int:
        k = self.kinds(kind).get(kind)
        if not k or not k.clear:
            raise Wrong(f'{kind} is not a kind whose history is cleared')
        self.deliver()
        with self.b.touch('*', alone=(kind,)) as tx:
            return tx.clear(k, before)

    def clear_looked(self, before: datetime) -> int:
        with self.b.touch('*') as tx:
            return tx.clear_looked(before)

    def clear_saved(self, before: datetime) -> int:
        with self.b.touch('*') as tx:
            return tx.clear_saved(before)

    def health(self) -> dict:
        h = {'version': __version__, **self.b.health()}
        another = None
        if h['database'] == 'reached' and not self._known:
            try:
                self.kinds()
            except Others as e:
                another = f'the database is not this copy\'s: {e}'
            except Away:
                pass
        h |= self.hold.state() if self.hold else {'held': 0, 'oldest_seconds': 0, 'clashed': 0}
        why = [w for w, bad in (('the database is not reached', h['database'] != 'reached'),
                                (another, another),
                                (f'not open yet to every program: {", ".join(sorted(self._not_open))}', self._not_open),
                                ('a save has waited too long', h['oldest_seconds'] > self.held_red),
                                ('a held save clashed; its program has not seen it', h['clashed'] > 0),
                                ('the copy is not reached', h['copy'] is not None and not h['copy']['reached'])) if bad]
        return {'well': not why, 'why': why, **self.about, **h}
