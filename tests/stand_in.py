"""Another bottom: rows in lists, no database, no SQL. The tests of save and get pass on it as on PostgreSQL, which shows
that nothing above khajana/bottom.py depends on what keeps the rows."""
import copy
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal

from khajana.bottom import Now, Raced
from khajana.kinds import dumps, time_of


class StandIn:
    def __init__(self):
        self.d = {'kinds': {}, 'rows': {}, 'looked': [], 'cleared': {}, 'saved': {}, 'clashed': {}}
        self.lock = threading.RLock()

    @contextmanager
    def touch(self, program, share=(), alone=()):
        with self.lock:
            before = copy.deepcopy(self.d)
            try:
                yield Tx(self.d)
            except BaseException:
                self.d = before
                raise

    @contextmanager
    def look(self, program):
        with self.lock:
            yield Tx(self.d), 0.0

    def refence(self):
        return {}

    def shut(self):
        return {}

    def whose(self):
        return None

    def health(self):
        return {'database': 'reached', 'copy': None}


class Tx:
    def __init__(self, d):
        self.d = d

    def _of(self, k):
        return self.d['rows'].setdefault(k.name, {})

    @staticmethod
    def _now(rows):
        state = {}
        for r in rows:
            state |= r.change
        return Now(rows[0].key, rows[-1].seq, state, rows[-1].removed, rows[-1].accepted)

    def latest(self, k, keys):
        return {dumps(x): self._now(self._of(k)[dumps(x)]) for x in keys if dumps(x) in self._of(k)}

    def rows(self, k, key):
        return self._of(k).get(dumps(key), [])

    def add(self, k, rows):
        for r in rows:
            have = self._of(k).setdefault(dumps(r.key), [])
            if any(h.seq == r.seq for h in have):
                raise Raced()
            r.reached = datetime.now(timezone.utc)
            have.append(r)

    def find(self, k, q):
        out = []
        for rows in self._of(k).values():
            rows = [r for r in rows if not q.at or r.accepted <= q.at]
            if rows and not (n := self._now(rows)).removed and all(self._is(n.thing.get(f), op, v) for f, op, v in q.where):
                out.append(n)
        out.sort(key=lambda n: dumps(n.key))
        for f, down in reversed(q.order):
            full = [n for n in out if n.thing.get(f) is not None]
            full.sort(key=lambda n: n.thing[f], reverse=down)
            out = full + [n for n in out if n.thing.get(f) is None]
        if q.newest_for:
            each = {}
            for n in out:
                each.setdefault(dumps([n.thing.get(f) for f in q.newest_for]), n)
            out = [n for n in out if any(n is e for e in each.values())]
        return out[q.skip:][:q.limit]

    @staticmethod
    def _is(have, op, v):
        if op == 'in':
            return any(dumps(have) == dumps(x) for x in v)
        if op in ('=', '!='):
            return (dumps(have) == dumps(v)) == (op == '=')
        if have is None:
            return False
        if op == 'contains':
            return v.lower() in have.lower()
        have, v = (Decimal(have), Decimal(v)) if isinstance(v, (int, Decimal)) else (have, v)
        return {'<': have < v, '<=': have <= v, '>': have > v, '>=': have >= v}[op]

    def cleared(self, k):
        return self.d['cleared'].get(k.name)

    def clear(self, k, before):
        gone = 0
        for x, rows in list(self._of(k).items()):
            if k.write_once:
                if rows[0].key[k.clear_by] < time_of(before):
                    del self._of(k)[x]
                    gone += 1
                continue
            old = [r for r in rows if r.accepted < before]
            if len(old) > 1:
                last = copy.copy(old[-1])
                last.change = self._now(old).state
                self._of(k)[x] = [last] + rows[len(old):]
                gone += len(old) - 1
        self.d['cleared'][k.name] = max(before, self.d['cleared'].get(k.name) or before)
        return gone

    def kinds(self):
        return dict(self.d['kinds'])

    def stamp(self):
        return dumps({n: k.said() for n, k in self.d['kinds'].items()})

    def describe(self, k, program):
        self.d['kinds'][k.name] = k

    def saved(self, program, id):
        return self.d['saved'].get((program, id))

    def remember(self, program, id, digest, answer):
        self.d['saved'][(program, id)] = (digest, answer)

    def clear_saved(self, before):
        self.d['saved'].clear()
        return 0

    def clash(self, digest, held, body, why):
        if all(c['digest'] != digest for c in self.d['clashed'].values()):
            self.d['clashed'][max(self.d['clashed'], default=0) + 1] = {'digest': digest, **held, 'body': body, 'why': why}

    def clashes(self, program):
        return [{'id': n, 'person': c['person'], 'accepted': c['accepted'].isoformat(), 'save': c['body'], 'why': c['why']}
                for n, c in self.d['clashed'].items() if c['program'] == program]

    def clash_seen(self, program, id):
        return bool(self.d['clashed'].get(id, {}).get('program') == program and self.d['clashed'].pop(id))

    def clashed(self):
        return len(self.d['clashed'])

    def looked(self, line):
        self.d['looked'].append(line)

    def who_looked(self, start, end, kind):
        return [x for x in self.d['looked'] if start <= x['at'] < end and kind in (None, x['kind'])]

    def clear_looked(self, before):
        n = len(self.d['looked'])
        self.d['looked'][:] = [x for x in self.d['looked'] if x['at'] >= before]
        return n - len(self.d['looked'])
