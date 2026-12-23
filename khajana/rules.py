"""What save and get mean (the design's sections 2 and 3). No word of a database here."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime
from typing import Any

from .bottom import OPS, Now, Question, Row, Tx
from .kinds import Kind, Wrong, dumps, time_of


class NotSaved(Exception):
    def __init__(self, why: list[dict]):
        super().__init__('not saved')
        self.why = why


def _same(a: Any, b: Any) -> bool:
    return dumps(a) == dumps(b)                              # not ==, for which true and 1 are equal


def _object(v: Any, what: str, allowed: set[str]) -> dict:
    if not isinstance(v, dict):
        raise Wrong(f'{what} is an object')
    extra = set(v) - allowed
    if extra:
        raise Wrong(f'{what} has no {", ".join(sorted(map(str, extra)))}')
    return v


def _kind(kinds: dict[str, Kind], name: Any) -> Kind:
    if not isinstance(name, str) or name not in kinds:
        raise Wrong(f'no kind {name!r} is described')
    return kinds[name]


def _mark(v: Any) -> int | None:
    if v is None:
        return None
    if not isinstance(v, str) or not (v.isascii() and v.isdecimal()) or len(v) > 9:
        raise Wrong('a mark is sent back as it was got')
    return int(v)


def list_mark(things: list[Now]) -> str:
    h = hashlib.sha256()
    for line in sorted(f'{dumps(n.key)}:{n.seq}' for n in things):
        h.update(line.encode() + b'\n')
    return 'all-' + h.hexdigest()[:40]


# ── save ──────────────────────────────────────────────────────────────────────────────────────────────

class Save:
    """A save, read and checked against the descriptions; keep() then says it to a transaction."""

    def __init__(self, body: Any, kinds: dict[str, Kind]):
        body = _object(body, 'a save', {'things', 'all', 'id'})
        self.id = body.get('id')
        if self.id is not None and (not isinstance(self.id, str) or not 1 <= len(self.id) <= 200):
            raise Wrong("a save's id is a text of at most 200 letters")
        self.digest = hashlib.sha256(dumps(body).encode()).hexdigest()
        things, alls = body.get('things', []), body.get('all', [])
        if not isinstance(things, list) or not isinstance(alls, list) or not (things or alls):
            raise Wrong('a save holds things, or all, or both')
        self.items: list[tuple[Kind, dict, dict, int | None, bool]] = []
        seen = set()
        for t in things:
            t = _object(t, 'a thing in a save', {'kind', 'thing', 'mark', 'remove'})
            k, thing = _kind(kinds, t.get('kind')), t.get('thing')
            if not isinstance(thing, dict):
                raise Wrong(f'thing holds the fields of a {k.name}')
            key, rest, remove = k.key(thing), k.rest(thing), t.get('remove', False)
            if not isinstance(remove, bool):
                raise Wrong('remove is true or false')
            if remove and rest:
                raise Wrong('a removal holds only what identifies the thing')
            if remove and k.write_once:
                raise Wrong(f'{k.name} is write-once and is not removed')
            if (k.name, dumps(key)) in seen:
                raise Wrong(f'the same {k.name} is twice in one save')
            seen.add((k.name, dumps(key)))
            self.items.append((k, key, rest, _mark(t.get('mark')), remove))
        # one order for everybody, so two saves of many never wait for each other
        self.items.sort(key=lambda i: (i[0].name, dumps(i[1])))
        self.alls: dict[str, dict] = {}
        for a in alls:
            a = _object(a, 'all', {'kind', 'where', 'mark', 'empty_is_meant'})
            k, where = _kind(kinds, a.get('kind')), a.get('where', {})
            if k.write_once:
                raise Wrong(f'{k.name} is write-once; it has no "these are all there are"')
            if k.name in self.alls:
                raise Wrong(f'{k.name} is twice in all')
            if not isinstance(where, dict) or not isinstance(a.get('empty_is_meant', False), bool):
                raise Wrong('all.where holds fields and values, and empty_is_meant is true or false')
            if a.get('mark') is not None and not isinstance(a['mark'], str):
                raise Wrong('a mark is sent back as it was got')
            where = {f: k.value(f, v) for f, v in where.items()}
            for kk, key, rest, _, remove in self.items:
                if kk.name == k.name:
                    if remove:
                        raise Wrong(f'in a save of all of {k.name}, what is not named is removed')
                    if not all(_same({**rest, **key}.get(f), v) for f, v in where.items()):
                        raise Wrong(f'a {k.name} in the save is not one of those all.where names')
            self.alls[k.name] = {'kind': k, 'where': where, 'mark': a.get('mark'),
                                 'empty_is_meant': a.get('empty_is_meant', False)}
        self.share = tuple(sorted({i[0].name for i in self.items} - set(self.alls)))
        self.alone = tuple(sorted(self.alls))
        self.kinds = {i[0].name for i in self.items} | set(self.alls)
        self.write_once = bool(self.items) and not self.alls and all(i[0].write_once for i in self.items)

    def keep(self, tx: Tx, program: str, person: str | None, accepted: datetime) -> dict:
        if self.id and (before := tx.saved(program, self.id)):
            if before[0] != self.digest:
                raise Wrong('this id was used for another save')
            return before[1]                                 # word for word what was answered, whatever has happened since
        why, add, marks = [], defaultdict(list), {}
        by_kind = defaultdict(list)
        for i in self.items:
            by_kind[i[0].name].append(i)
        for a in self.alls.values():
            by_kind[a['kind'].name]                          # an empty "all" still has its turn
        for name in sorted(by_kind):
            items = by_kind[name]
            k = items[0][0] if items else self.alls[name]['kind']
            now = tx.latest(k, [i[1] for i in items]) if items else {}
            covered: set[str] = set()
            if name in self.alls:
                covered = self._all(tx, k, items, now, why, add, program, person, accepted)
            cleared = tx.cleared(k) if k.write_once and k.clear else None
            for _, key, rest, mark, remove in items:
                have = now.get(dumps(key))
                if dumps(key) in covered:
                    mark = have.seq if have and not have.removed else None
                if cleared and key[k.clear_by] < time_of(cleared):
                    why.append(self._no(k, key, 'cleared: things this old are no longer kept', None))
                    continue
                verdict = self._one(tx, k, key, rest, mark, remove, have, program, person, accepted)
                if isinstance(verdict, dict):
                    why.append(verdict)
                elif isinstance(verdict, Row):
                    add[name].append(verdict)
                    marks[(name, dumps(key))] = verdict.seq
                else:
                    marks[(name, dumps(key))] = verdict
        if why:
            raise NotSaved(why)
        kinds = {i[0].name: i[0] for i in self.items} | {a['kind'].name: a['kind'] for a in self.alls.values()}
        for name, rows in sorted(add.items()):
            tx.add(kinds[name], sorted(rows, key=lambda r: dumps(r.key)))
        answer = {'saved': True, 'added': sum(map(len, add.values())),
                  'things': [{'kind': k.name, 'which': key, 'mark': None if (m := marks[(k.name, dumps(key))]) is None else str(m)}
                             for k, key, _, _, remove in self.items if not remove]}
        if self.id:
            tx.remember(program, self.id, self.digest, answer)
        return answer

    @staticmethod
    def _no(k: Kind, key: dict | None, reason: str, have: Now | None) -> dict:
        there = have is not None and not have.removed
        return {'kind': k.name, 'which': key, 'reason': reason, 'now': k.whole(have.thing) if there else None,
                'mark': str(have.seq) if there else None}

    def _one(self, tx, k, key, rest, mark, remove, have, program, person, accepted) -> Row | dict | int | None:
        """A row to add, or why not, or, when there is nothing to add, the mark of what the caller knows: never a newer one,
        which would let its next save go over a change it has not seen."""
        there = have is not None and not have.removed
        if remove:
            if not there:
                return None
            if mark == have.seq:
                return Row(key, have.seq + 1, {}, True, max(accepted, have.accepted), program, person)
            return self._no(k, key, 'somebody else changed it since it was got' if mark else
                            'it is there, and the removal has no mark', have)
        change = {f: v for f, v in rest.items() if not _same(have.state.get(f) if have else None, v)}
        if there and not change:
            if mark is not None or k.write_once:
                return mark if mark is not None and mark < have.seq else have.seq
            if all(f in rest or v is None for f, v in have.state.items()):
                return have.seq
            return self._sent_before(tx, k, key, rest, mark, program, person)
        if k.write_once:
            if there:
                return self._no(k, key, f'{k.name} is write-once, and this one is kept with other content', have)
            return Row(key, 1, change, False, accepted, program, person)
        if not there and mark is None:
            return Row(key, have.seq + 1 if have else 1, change, False,
                       max(accepted, have.accepted) if have else accepted, program, person)
        if there and mark == have.seq:
            return Row(key, have.seq + 1, change, False, max(accepted, have.accepted), program, person)
        if have and (mine := self._sent_before(tx, k, key, rest, mark, program, person)):
            return mine
        if not there:
            return self._no(k, key, 'it was removed since it was got' if have else 'nothing is there', have)
        return self._no(k, key, 'somebody else changed it since it was got' if mark is not None else
                        'it is there already, and the save has no mark', have)

    @staticmethod
    def _sent_before(tx, k, key, rest, mark, program, person) -> int | None:
        """This very save was kept already and its answer was lost: the row after what the caller had got says just this. Its
        number. A first save of a thing since removed cannot be told from saving it anew; an id on the save can."""
        state, gone, prior, last = {}, True, None, None
        for r in tx.rows(k, key):
            wanted = (prior == mark) if mark is not None else gone
            if wanted and not r.removed:
                same = _same({f: v for f, v in rest.items() if not _same(state.get(f), v)}, r.change)
                last = r.seq if (same and (prior is not None or r.seq == 1) and (r.program, r.person) == (program, person)) else None
            state, gone, prior = {**state, **r.change}, r.removed, r.seq
        return last

    def _all(self, tx, k, items, now, why, add, program, person, accepted) -> set[str]:
        a = self.alls[k.name]
        there = tx.find(k, Question(where=[(f, '=', v) for f, v in a['where'].items()]))
        named = {dumps(i[1]) for i in items}
        gone = [n for n in there if dumps(n.key) not in named]
        if not items and there and not a['empty_is_meant']:
            why.append(self._no(k, None, f'the list is empty and would remove {len(there)}; say empty_is_meant', None))
            return named
        if a['mark'] != list_mark(there):
            same = not gone and all((h := now.get(dumps(key))) and not h.removed
                                    and all(_same(h.state.get(f), v) for f, v in rest.items()) for _, key, rest, _, _ in items)
            if not same and (there or a['mark'] is not None):
                why.append(self._no(k, None, 'the list changed since it was got' if a['mark'] else
                                    'the list is not empty, and the save has no mark of it', None))
                return named
        add[k.name] += [Row(n.key, n.seq + 1, {}, True, max(accepted, n.accepted), program, person) for n in gone]
        return {dumps(n.key) for n in there}


# ── get ───────────────────────────────────────────────────────────────────────────────────────────────

class Get:
    def __init__(self, body: Any, kinds: dict[str, Kind], most: int):
        body = _object(body, 'a get', {'kind', 'which', 'where', 'order', 'newest_for', 'limit', 'skip', 'at', 'history',
                                       'age_ok'})
        self.kind = k = _kind(kinds, body.get('kind'))
        self.most, self.key, self.history = most, None, body.get('history', False)
        self.at = datetime.fromisoformat(time_of(body['at'])) if body.get('at') is not None else None
        self.age_ok = body.get('age_ok')
        if self.age_ok is not None and (isinstance(self.age_ok, bool) or not isinstance(self.age_ok, int) or self.age_ok < 0):
            raise Wrong('age_ok is the age in seconds that will do')
        if body.get('which') is not None:
            w = body['which']
            if not isinstance(w, dict) or set(w) != set(k.identity):
                raise Wrong(f'which holds {", ".join(k.identity)}')
            if set(body) - {'kind', 'which', 'at', 'history', 'age_ok'}:
                raise Wrong('which names one thing; it goes with at, history and age_ok')
            self.key = k.key(w)
        if self.history not in (True, False) or (self.history and (self.key is None or self.at)):
            raise Wrong('history is of one thing, named by which, and has no at')
        self.q = Question(at=self.at)
        for c in self._list(body, 'where'):
            if not isinstance(c, list) or len(c) != 3 or c[1] not in OPS or not isinstance(c[0], str):
                raise Wrong(f'a condition is [field, one of {" ".join(OPS)}, value]')
            f, op, v = c
            t = k.fields.get(f)
            if op == 'in':
                if not isinstance(v, list):
                    raise Wrong('in takes a list')
                v = [k.value(f, x) for x in v]
                if None in v:
                    raise Wrong('in takes values, not an empty one')
            else:
                v = k.value(f, v)
            if op == 'contains' and (t != 'text' or v is None):
                raise Wrong('contains is of a text field')
            if op in ('<', '<=', '>', '>=') and (v is None or t in ('json', 'flag')):
                raise Wrong(f'{op} compares numbers, texts, dates and times')
            self.q.where.append((f, op, v))
        for o in self._list(body, 'order'):
            f, down = (o[1:], True) if isinstance(o, str) and o.startswith('-') else (o, False)
            if not isinstance(f, str) or k.fields.get(f, 'json') == 'json':
                raise Wrong(f'cannot order by {o!r}')
            self.q.order.append((f, down))
        for f in self._list(body, 'newest_for'):
            if not isinstance(f, str) or k.fields.get(f, 'json') == 'json':
                raise Wrong(f'cannot answer the newest for each {f!r}')
            self.q.newest_for.append(f)
        if self.q.newest_for and not self.q.order:
            raise Wrong('newest_for needs an order that says what newest is, such as ["-at"]')
        for n in ('limit', 'skip'):
            v = body.get(n)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not (n == 'limit') <= v <= 10**9):
                raise Wrong(f'{n} is a whole number')
        self.limit = min(body['limit'], most) if body.get('limit') is not None else most
        self.q.skip, self.q.limit = body.get('skip') or 0, self.limit + 1

    @staticmethod
    def _list(body: dict, name: str) -> list:
        v = body.get(name, [])
        if not isinstance(v, list):
            raise Wrong(f'{name} is a list')
        return v

    def answer(self, tx: Tx) -> tuple[dict, list[dict]]:
        """The answer, and which things it hands out."""
        k = self.kind
        if self.history:
            rows = tx.rows(k, self.key)
            c = tx.cleared(k)
            return ({**({'kept_from': time_of(c)} if c else {}), 'history': [{'change': r.change, 'removed': r.removed, 'accepted': time_of(r.accepted),
                                  'reached': time_of(r.reached), 'program': r.program, 'person': r.person,
                                  'mark': str(r.seq)} for r in rows]}, [self.key] if rows else [])
        if self.key is not None:
            found = tx.find(k, Question(where=[(f, '=', v) for f, v in self.key.items()], at=self.at))
            more, seen = False, found
        else:
            found = tx.find(k, self.q)
            more, seen, found = len(found) > self.limit, found, found[:self.limit]
        c = tx.cleared(k)                                   # read after the rows, so a clearing in between is seen
        if self.at and c and self.at < c:
            raise Wrong(f'{k.name} is kept from {time_of(c)} on; how it stood before that was cleared')
        out: dict = {**({'kept_from': time_of(c)} if c else {}), 'things': [{'thing': k.whole(n.thing), 'mark': str(n.seq)} for n in found], 'more': more}
        plain = self.key is None and not (self.at or more or self.q.skip or self.q.newest_for or k.write_once)
        if plain and all(op == '=' for _, op, _ in self.q.where):
            out['mark'] = list_mark(found)                  # of the whole list: "these are all there are" sends it back
        return out, [n.key for n in seen]                   # "more" tells of one thing more, so it is handed out too
