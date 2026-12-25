"""One khajana: who may ask what, the outage, the log of looks. app.py gives it an address."""
from __future__ import annotations

import hashlib
import hmac
import logging
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import quote

from . import __version__
from .bottom import Away, Bottom, NotThere, Others, Raced, Unsure
from .hold import Hold
from .kinds import Kind, Wrong, describe, dumps, loads, time_of
from .question import Question
from .rules import Get, NotSaved, Save, _object, ages, bare

log = logging.getLogger('khajana')


PER_LINE, LINE_MOST = 100, 3500                             # keys, and characters, on one line of a look; more make further lines. journalctl's
                                                            # JSON leaves out a text of more than 4096 bytes, so a longer line would be lost
_out = threading.Lock()


def _print(line: str) -> None:
    with _out:                                              # whole, whatever the other threads say
        sys.stdout.write(line + '\n')
        sys.stdout.flush()


def _digest(text: str) -> str:
    return 'sha256:' + hashlib.sha256(text.encode()).hexdigest()[:32]


def _short(word: str) -> str:
    return word if len(word) <= 200 else _digest(word)


class Refused(Exception):
    """The caller is known, or not, and may not do this."""
    def __init__(self, words: str, status: int = 403, code: str = 'not_allowed'):
        super().__init__(words)
        self.status, self.code = status, code


class Unsaid(Others):
    """Whether looks are logged was said of a kind, by a khajana that kept it there, and is not said by the settings."""


class Stale(Exception):
    """Another khajana on this database described something since this one read the descriptions."""


class Program:
    def __init__(self, name: str, said: dict):
        _object(said, f'program {name}', {'key_sha256', 'save', 'get', 'describe', 'looked', 'ask'})
        self.name, self.key = name, said['key_sha256']
        self.save, self.get, self.describe = (set(said.get(k, [])) for k in ('save', 'get', 'describe'))
        self.looked = said.get('looked', False)
        self.ask = said.get('ask', True)                    # false: it gets, and asks nothing in SQL, whose look names no thing
        if not isinstance(self.ask, bool):
            raise SystemExit(f'KHAJANA_PROGRAMS: {name}: ask is true or false')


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
                 held_red: float = 300, clock: Callable[[], datetime] = _utc, about: dict | None = None,
                 log_looks: bool | None = None, log_keys: frozenset[str] = frozenset(), tell: Callable[[str], None] = _print):
        self.b, self.programs, self.hold, self.most, self.held_red, self.clock = bottom, progs, hold, most, held_red, clock
        self.said, self.log = log_looks, bool(log_looks)     # one switch for the database: every look at it is logged, or none
        self.log_keys, self.tell = log_keys, tell           # kinds whose keys say nothing about anyone; where the lines of looks go
        self.about = about or {}                            # which copy this is, said in its health
        self._kinds: dict[str, Kind] = {}
        self._known = False
        self._stamp: str | None = None                      # of the descriptions as they were read
        self._not_open: dict[str, set[str]] = {}            # kinds whose fence is not yet as the settings say, and who passes it
        self._shut: dict[str, set[str]] = {}                # kinds another worker fenced by another programs file, and who passes
        self._try_at, self._try_after = 0.0, 1.0
        self._kinds_lock = threading.Lock()
        try:
            self.learn()
        except Others:
            raise
        except (Away, Unsure):
            if hold:
                self._kinds = {n: describe(n, s, stored=True) for n, s in hold.remembered().items()}
                self._log_is_said(self._kinds)

    # ── who ───────────────────────────────────────────────────────────────────────────────────────────
    def program(self, key: str | None) -> Program:
        digest = hashlib.sha256((key or '').encode()).hexdigest()
        found = [p for p in self.programs.values() if hmac.compare_digest(p.key, digest)]
        if not found:
            raise Refused('no program has this key', 401)
        return found[0]

    def _log_is_said(self, kinds: dict[str, Kind]) -> None:
        """A database whose looks were logged does not go quiet by itself."""
        if self.said is None and (were := sorted(n for n, k in kinds.items() if k.log_gets)):
            raise Unsaid(f'the looks at {", ".join(were)} were logged; say whether they still are, with KHAJANA_LOG=on or KHAJANA_LOG=off')

    # ── the descriptions ──────────────────────────────────────────────────────────────────────────────
    def learn(self) -> None:
        with self._kinds_lock:
            first = not self._known
            if first and self.about.get('name') and (whose := self.b.whose()) not in (None, self.about['name']):
                raise Others(f'it is that of the copy {whose!r}')
            with self.b.touch('') as tx:
                stamp, kinds = tx.stamp(), tx.kinds()       # the stamp first: what is described in between makes it an old one
            self._log_is_said(kinds)
            if first:                                       # a program the settings name since the last start sees its kinds
                self._not_open = self.b.refence()
            else:
                self._shut = {n: who for n, who in self.b.shut().items() if n not in self._not_open}
            self._kinds, self._known, self._stamp = kinds, True, stamp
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

    def _fresh(self, tx) -> None:
        if tx.stamp() != self._stamp:
            raise Stale()

    def _again(self, act):
        """Done by the descriptions as they are now, whichever khajana on this database they were given to."""
        for _ in range(5):
            try:
                return act()
            except Stale:
                self.learn()
            except Wrong:                                   # perhaps only by what this one had read
                try:
                    with self.b.touch('') as tx:
                        self._fresh(tx)
                except Stale:
                    self.learn()
                    continue
                except (Away, Unsure, Raced):
                    pass
                raise
        raise Away('its kinds are being described')

    def tend(self) -> int:
        """What khajana does by itself, every few seconds: the kinds read, what waits delivered, the fences put right."""
        self.kinds()
        try:
            with self.b.touch('') as tx:
                self._fresh(tx)
        except Stale:
            self.learn()
        try:
            return self._again(self.deliver)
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
            if program not in self._shut.get(n, {program}):
                raise Away(f'{n} was closed to {program} by another worker, whose programs file is not this one\'s')

    def describe(self, p: Program, name: str, said: Any) -> dict:
        if name not in p.describe:
            raise Refused(f'{p.name} does not describe {name}')
        self.kinds()
        for _ in range(5):
            try:
                if name in self._shut:                      # or it would be fenced by this file again
                    raise Away(f'{name} was fenced by another worker, whose programs file is not this one\'s')
                with self.b.touch(p.name, alone=(name,)) as tx:
                    self._fresh(tx)
                    before = tx.kinds().get(name)
                    k = describe(name, said, before)
                    if k != before:
                        tx.describe(k, p.name)
                break
            except Raced:
                continue
            except Stale:
                self.learn()
        else:
            raise Away('its kinds are being described')
        self.learn()
        return {'kind': name, **k.said()}

    @staticmethod
    def _names(body: Any) -> set[str]:
        parts = [body.get(part) for part in ('things', 'all')] if isinstance(body, dict) else []
        return {t.get('kind') for part in parts if isinstance(part, list) for t in part
                if isinstance(t, dict) and isinstance(t.get('kind'), str)}

    # ── save ──────────────────────────────────────────────────────────────────────────────────────────
    def save(self, p: Program, person: str | None, body: Any, request: str | None = None) -> dict:
        return self._again(lambda: self._save(p, person, body, request))

    def _save(self, p: Program, person: str | None, body: Any, request: str | None) -> dict:
        names = self._names(body)
        each = isinstance(body, dict) and body.get('each') is True      # then a kind it may not save refuses that thing alone
        for n in sorted(names):
            if n not in p.save and not each:
                raise Refused(f'{p.name} does not save {n}')
        kinds = self.kinds()
        if names - set(kinds):
            kinds = self.kinds(sorted(names - set(kinds))[0])
        s = Save(body, kinds, p.save if each else None)
        self._open(p.name, s.kinds)
        accepted = self.clock()
        try:
            self.deliver()
            answer = self._keep(p.name, person, s, accepted)
            if answer.get('refused'):
                answer = {**answer, 'refused': self._may_see(p, person, answer['refused'], kinds, request)}
            return answer
        except NotSaved as e:
            raise NotSaved(self._may_see(p, person, e.why, kinds, request))
        except Away:
            if not s.write_once and not (s.each and any(i[0].write_once for i in s.items)):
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
                    self._fresh(tx)
                    return s.keep(tx, program, person, accepted)
            except Raced:
                continue
        raise Unsure()

    def _held(self, p: Program, person, body, s: Save, accepted: datetime) -> dict:
        if self.hold is None:
            raise Away()
        items = [i for i in s.items if i[0].write_once]

        def no(i, reason, code):
            at = (i[0].name, dumps(i[1]))
            return {'place': s.place[at], 'kind': i[0].name, 'which': s.which[at], 'reason': reason, 'code': code, 'now': None, 'mark': None}
        refused = s.wrong + [no(i, 'the database is away, and what can change is not kept meanwhile', 'away')
                             for i in s.items if not i[0].write_once]
        things = body.get('things', [])
        with self.hold.lock:
            while items:
                if s.each:                                  # what is held is what may still be kept, and is judged again one by one
                    body = {'things': [things[s.place[(i[0].name, dumps(i[1]))]] for i in items], 'each': True}
                other = self.hold.put(p.name, person, accepted, body, [(f'{i[0].name} {dumps(i[1])}', i[2]) for i in items])
                if not other:
                    break
                waits = [i for i in items if f'{i[0].name} {dumps(i[1])}' in other]
                refused += [no(i, f'{i[0].name} is write-once, and this one is waiting to be kept with other content', 'waiting') for i in waits]
                if not s.each:
                    raise NotSaved(refused)
                items = [i for i in items if i not in waits]
        return {'saved': not refused, 'held': bool(items), 'added': len(items),
                'things': [{'kind': i[0].name, 'which': s.which[(i[0].name, dumps(i[1]))], 'mark': '1'} for i in items],
                **({'refused': sorted(refused, key=lambda w: w['place'])} if s.each else {})}

    def _may_see(self, p: Program, person, why: list[dict], kinds, request) -> list[dict]:
        """A refusal shows what is there now: a look like any other, for those who may look."""
        shown = {}
        for w in why:
            if w.get('now') is not None:
                if w['kind'] not in p.get:
                    w['now'] = None
                elif self.log:
                    shown.setdefault(w['kind'], []).append(w['which'])
        if shown:
            try:
                lines = [self._line(p, person, k, True, which, {'after': 'a save that was refused'}, request) for k, which in shown.items()]
                with self.b.touch(p.name) as tx:
                    self._write(tx, lines)
                self._tell(lines)
            except (Away, Unsure):
                for w in why:
                    if w['kind'] in shown:
                        w['now'] = None
        return why

    # ── the outage ────────────────────────────────────────────────────────────────────────────────────
    def deliver(self) -> int:
        """Everything that waits, in the order it was accepted. Away, when the database still is."""
        n = 0
        if self.hold is None:
            return n
        if old := self.hold.old_clashes():
            for held, why in old:
                self._clash(held, held['body'], why)
            self.hold.old_clashes_moved()
        if self.hold.first() is None:
            return n
        kinds = self.kinds()                                # before the hold's lock, never inside it
        with self.hold.lock:
            while held := self.hold.first():
                try:
                    self._open(held['program'], self._names(held['body']))
                    answer = self._keep(held['program'], held['person'], Save(held['body'], kinds), held['accepted'])
                    if no := answer.get('refused'):
                        self._clash(held, {'things': [held['body']['things'][w['place']] for w in no], 'each': True}, bare(no))
                except NotSaved as e:
                    self._clash(held, held['body'], bare(e.why))    # not what is there: that is a look
                except Wrong as e:
                    self._clash(held, held['body'], e.why)
                except Unsure:
                    raise Away()
                except (Away, Stale):
                    raise
                except Exception:                           # one save that cannot be kept does not stop the others
                    log.exception('a held save of %s cannot be kept', held['program'])
                    self._clash(held, held['body'], [{'reason': 'the database refused it; the log of khajana says why', 'code': 'failed'}])
                self.hold.done(held)                        # last: a stop before this delivers it again, and adds nothing
                n += 1
        return n

    def _clash(self, held: dict, body: dict, why: list[dict]) -> None:
        """Told to its program by any worker, and once, though several held the same save."""
        digest = hashlib.sha256(dumps([held['program'], held['person'], body]).encode()).hexdigest()
        try:
            with self.b.touch('') as tx:
                tx.clash(digest, held, body, why)
        except (Unsure, Raced):
            raise Away()

    def clashes(self, p: Program) -> list[dict]:
        with self.b.touch('') as tx:
            return tx.clashes(p.name)

    def clash_seen(self, p: Program, id: int) -> bool:
        with self.b.touch('') as tx:
            return tx.clash_seen(p.name, id)

    # ── get ───────────────────────────────────────────────────────────────────────────────────────────
    def _line(self, p, person, kind, given, which, asked, request) -> dict:
        return {'at': self.clock(), 'program': p.name, 'person': person, 'kind': kind, 'given': given, 'which': which,
                'asked': asked, 'request': request}

    def get(self, p: Program, person: str | None, body: Any, request: str | None = None) -> dict:
        return self._again(lambda: self._get(p, person, body, request))

    def _get(self, p: Program, person: str | None, body: Any, request: str | None) -> dict:
        name = body.get('kind') if isinstance(body, dict) else None
        kinds = self.kinds()
        if isinstance(name, str) and name not in kinds:
            kinds = self.kinds(name)
        k = kinds.get(name) if isinstance(name, str) else None
        if not isinstance(name, str) or name not in p.get:
            if k and self.log:
                which = body.get('which')
                lines = [self._line(p, person, name, False, [which] if isinstance(which, dict) else [], self._asked(body), request)]
                with self.b.touch(p.name) as tx:
                    self._write(tx, lines)
                self._tell(lines)
            raise Refused(f'{p.name} does not get {name}')
        g = Get(body, kinds, self.most)
        return self._look(p, {name}, g.age_ok, g.if_away, self.b.touch, self.b.look, g.answer,
                          lambda which: [self._line(p, person, name, True, which, self._asked(body), request)])

    def _look(self, p: Program, names: set[str], age_ok, if_away, touch, look, answer, lines) -> dict:
        """What a get and a question have in common: what waits goes first, whose answer it may be, and the log."""
        self._open(p.name, sorted(names))
        for _ in range(5):
            try:
                self.deliver()
                if age_ok and not self.log and not (self.hold and self.hold.first()):
                    try:                                    # a copy will do, if it is young enough
                        with look(p.name) as (tx, age):
                            if age <= age_ok:
                                return {**answer(tx)[0], 'age_seconds': round(age, 1)}
                    except (Away, Unsure):
                        pass
                with touch(p.name) as tx:
                    self._fresh(tx)
                    out, which = answer(tx)
                    said = lines(which) if self.log else []
                    if said and touch == self.b.touch:      # in the same act: what cannot be logged is not handed out
                        self._write(tx, said)
                if said and touch != self.b.touch:          # a question only reads, so its log is an act of its own, before the answer
                    with self.b.touch(p.name) as tx:
                        self._write(tx, said)
                self._tell(said, len(out.get('rows', ())))
                return {**out, 'age_seconds': 0}
            except Raced:
                continue
            except (Away, Unsure):
                if self.log:
                    raise Away('looks are logged, and the log cannot be written')
                old = age_ok if age_ok is not None else if_away
                if old is None:
                    raise Away()
                with look(p.name) as (tx, age):
                    if age > old:
                        raise Away(f'the copy may be {age:.0f} seconds old')
                    out = {**answer(tx)[0], 'age_seconds': round(age, 1)}
                    if self.hold:
                        out['waiting'] = self.hold.state()['held']
                    return out
        raise Away()

    @staticmethod
    def _write(tx, lines: list[dict]) -> None:
        for line in lines:
            tx.looked(line)

    def _tell(self, lines: list[dict], rows: int = 0) -> None:
        """The same looks as lines of the output, out of the reach of the database's administrator. After the table has them, before the answer goes."""
        try:
            for x in lines:
                ids = [self._id(x, w) for w in x['which']]
                who, program, request = (_short(quote(v, safe='@+')) for v in (x['person'] or x['program'], x['program'], x['request'] or '-'))
                head = f"security who={who} act=open tenant=- kind={quote(x['kind'], safe='')} id="
                tail = f" answer={'given' if x['given'] else 'refused'} program={program} request={request}"
                room = LINE_MOST - len(head) - len(tail) - len(' whose=? rows=') - 20
                while True:
                    n = length = 0
                    while n < min(len(ids), PER_LINE) and length + len(ids[n]) < room:
                        length += len(ids[n]) + 1
                        n += 1
                    self.tell(f"{head}{','.join(ids[:n]) or '-'} whose=? rows={n or rows}{tail}")
                    ids = ids[n:]
                    if not ids:
                        break
        except (OSError, ValueError) as e:                  # ValueError: the output is closed
            log.error('the line of a look cannot be written: %s', type(e).__name__)
            raise Away('looks are logged, and the log cannot be written') from None

    def _id(self, line: dict, which: dict) -> str:
        """A key may be a name, and what a refused caller typed may be anything: those are a digest."""
        if line['given'] and line['kind'] in self.log_keys:
            key = '/'.join(quote(str(which[f]), safe=':') for f in sorted(which))
            if len(key) <= 100 and key not in ('', '-') and not key.startswith('sha256:'):      # each of those says something else on the line
                return key
        return _digest(dumps(which))

    # ── a question in SQL ─────────────────────────────────────────────────────────────────────────────
    def ask(self, p: Program, person: str | None, body: Any, request: str | None = None) -> dict:
        return self._again(lambda: self._answer(p, person, body, request))

    def _answer(self, p: Program, person: str | None, body: Any, request: str | None) -> dict:
        body = _object(body, 'a question', {'sql', 'with', 'at', 'age_ok', 'if_away', 'limit'})
        age_ok, if_away = ages(body)
        at = datetime.fromisoformat(time_of(body['at'])) if body.get('at') is not None else None
        limit = body.get('limit')
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise Wrong('limit is a whole number, 1 or more')
        limit = min(limit or self.most, self.most)
        kinds = self.kinds()
        q = Question(body.get('sql'), body.get('with'), p.get)
        named = [kinds[n] for n in sorted(q.names & p.get) if n in kinds]
        names = {k.name for k in named}

        def lines(which, of=names, given=True):
            return [self._line(p, person, n, given, [], {'sql': q.plain, **({'at': time_of(at)} if at else {})}, request) for n in sorted(of)]

        if not p.ask:
            if self.log and (said := lines([], q.names & set(kinds), False)):
                with self.b.touch(p.name) as tx:
                    self._write(tx, said)
                self._tell(said)
            raise Refused(f'{p.name} does not ask in SQL')

        def answer(tx):
            rows, more = tx.ask(named, q, at, limit)
            if at:
                for k in named:                             # read after the rows, so a clearing in between is seen
                    if (c := tx.cleared(k)) and at < c:
                        raise Wrong(f'{k.name} is kept from {time_of(c)} on; how it stood before that was cleared', 'cleared')
            return {'rows': rows, 'more': more}, []
        try:
            return self._look(p, names, age_ok, if_away, self.b.touch_ask, self.b.look_ask, answer, lines)
        except Wrong as e:
            if self.log and names and e.code != 'cleared':  # the database's words may hold a value: a look too
                said = lines([])
                with self.b.touch(p.name) as tx:
                    self._fresh(tx)                         # else it is asked again, and logged then
                    self._write(tx, said)
                self._tell(said)
            if not isinstance(e, NotThere):
                raise
            # no table of this name: it may be a kind this program does not get
            other = (q.names & set(kinds)) - p.get
            if not other:
                raise
            if self.log:
                said = lines([], other, False)
                with self.b.touch(p.name) as tx:
                    self._write(tx, said)
                self._tell(said)
            raise Refused(f'{p.name} does not get {", ".join(sorted(other))}')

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
        self._again(self.deliver)
        with self.b.touch('*', alone=(kind,)) as tx:
            return tx.clear(k, before)

    def clear_looked(self, before: datetime) -> int:
        with self.b.touch('*') as tx:
            return tx.clear_looked(before)

    def clear_saved(self, before: datetime) -> int:
        with self.b.touch('*') as tx:
            return tx.clear_saved(before)

    def health(self) -> dict:
        h = {'version': __version__, 'log': 'on' if self.log else 'off', **self.b.health()}
        another = None
        if h['database'] == 'reached' and not self._known:
            try:
                self.kinds()
            except Unsaid as e:
                another = str(e)
            except Others as e:
                another = f'the database is not this copy\'s: {e}'
            except Away:
                pass
        h |= self.hold.state() if self.hold else {'held': 0, 'oldest_seconds': 0}
        try:
            with self.b.touch('') as tx:
                h['clashed'] = tx.clashed()
        except (Away, Unsure):
            h['clashed'] = None                             # not known: they are in the database
        why = [w for w, bad in (('the database is not reached', h['database'] != 'reached'),
                                (another, another),
                                (f'not open yet to every program: {", ".join(sorted(self._not_open))}', self._not_open),
                                (f'another worker, with another programs file, set the fence of {", ".join(sorted(self._shut))}', self._shut),
                                ('a save has waited too long', h['oldest_seconds'] > self.held_red),
                                ('a held save clashed; its program has not seen it', h['clashed']),
                                ('the copy is not reached', h['copy'] is not None and not h['copy']['reached'])) if bad]
        return {'well': not why, 'why': why, **self.about, **h}
