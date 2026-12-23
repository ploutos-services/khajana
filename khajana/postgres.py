"""The rows, in PostgreSQL, through SQLAlchemy. One table for each kind, all of one shape: a thing's rows are numbered
1, 2, 3 …, each holds only what changed, and none is ever altered. Two savers of one thing want the same number, and the
primary key lets one of them have it. What identifies a thing is a column for each field, i_<field>, of a type whose
comparisons PostgreSQL calls leakproof: only those may use an index under a fence. Kept as JSON, a key cost a reading of the
whole table, 250 ms at two million rows in place of 0.04.

What a thing is now is worked out here from its rows, by the aggregate khajana_merge. ghera fences each kind's table to
the programs the settings name for it.
"""
from __future__ import annotations

import hashlib
import random
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, time as clock
from decimal import Decimal

from ghera import Declaration, Ghera
import psycopg2.errors
from sqlalchemy import (BigInteger, Boolean, Column, DateTime, Identity, Integer, MetaData, PrimaryKeyConstraint, Table,
                        Text, and_, cast, column, create_engine, delete, func, insert, literal, literal_column, or_,
                        select, text, update)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, aggregate_order_by
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.pool import QueuePool
from sqlalchemy.types import DECIMAL

from . import question
from .bottom import Away, NotThere, Now, Question, Raced, Row, Unsure
from .kinds import Kind, Wrong, describe, dumps, loads, time_of

meta = MetaData()
KINDS = Table('khajana_kind', meta, Column('name', Text, primary_key=True), Column('said', JSONB, nullable=False),
              Column('program', Text, nullable=False), Column('described', DateTime(True), server_default=func.now(), nullable=False),
              Column('cleared', DateTime(True)))
LOOKED = Table('khajana_looked', meta, Column('id', BigInteger, Identity(always=True), primary_key=True),
               Column('at', DateTime(True), nullable=False, index=True), Column('program', Text, nullable=False),
               Column('person', Text), Column('kind', Text, nullable=False), Column('given', Boolean, nullable=False),
               Column('which', JSONB, nullable=False), Column('asked', JSONB, nullable=False), Column('request', Text))
SAVED = Table('khajana_saved', meta, Column('program', Text, primary_key=True), Column('id', Text, primary_key=True),
              Column('digest', Text, nullable=False), Column('answer', JSONB, nullable=False),
              Column('at', DateTime(True), server_default=func.now(), nullable=False, index=True))
CLASHED = Table('khajana_clashed', meta, Column('id', BigInteger, Identity(always=True), primary_key=True),
                Column('digest', Text, nullable=False, unique=True), Column('program', Text, nullable=False), Column('person', Text),
                Column('accepted', DateTime(True), nullable=False), Column('body', Text, nullable=False), Column('why', JSONB, nullable=False))
SELF = Table('khajana_self', meta, Column('name', Text, primary_key=True))
_tables: dict[tuple, Table] = {}
_tables_lock = threading.Lock()


KEY_TYPES = {'text': Text(collation='C'), 'long': Text(collation='C'), 'date': Text(collation='C'), 'time': Text(collation='C'), 'whole': BigInteger(),
             'flag': Boolean()}


def table(k: Kind) -> Table:
    with _tables_lock:
        shape = (k.name, tuple((f, k.fields[f]) for f in k.identity))
        if shape not in _tables:
            ids = [Column(f'i_{f}', KEY_TYPES[k.fields[f]], nullable=False) for f in k.identity]
            _tables[shape] = Table(
                f'thing_{k.name}', MetaData(), *ids, Column('seq', Integer, nullable=False, autoincrement=False),
                Column('change', JSONB, nullable=False), Column('removed', Boolean, nullable=False),
                Column('accepted', DateTime(True), nullable=False),
                Column('reached', DateTime(True), server_default=func.clock_timestamp(), nullable=False),
                Column('program', Text, nullable=False), Column('person', Text),
                PrimaryKeyConstraint(*[c.name for c in ids], 'seq'))
        return _tables[shape]


def _ids(k: Kind, of) -> list:
    return [of.c[f'i_{f}'] for f in k.identity]


def _key(k: Kind, r) -> dict:
    return {f: r._mapping[f'i_{f}'] for f in k.identity}


def _is(k: Kind, of, key: dict) -> list:
    return [of.c[f'i_{f}'] == v for f, v in key.items()]


def _in_key(k: Kind, f: str) -> bool:
    """Whether the column holds the value itself; of a long text it holds the sha256, and the text is in the state."""
    return f in k.identity and k.fields[f] != 'long'


def _by_key(k: Kind, f: str, op: str) -> bool:
    return _in_key(k, f) or f in k.identity and op in ('=', 'in')


def _value(k: Kind, f: str, of, state: str):
    """A field as SQL: its column where it identifies the thing, else out of the state; in its own type."""
    if _in_key(k, f):
        return of.c[f'i_{f}']
    if k.fields[f] == 'json':                               # a JSON null and a field never saved are both empty
        return func.nullif(of.c[state].op('->', return_type=JSONB)(literal_column(f"'{f}'", Text)), literal_column("'null'::jsonb"),
                           type_=JSONB)
    raw = of.c[state].op('->>')(literal_column(f"'{f}'", Text))
    t = k.base(f)
    if t in ('whole', 'number'):
        return cast(raw, DECIMAL)
    if t == 'flag':
        return cast(raw, Boolean)
    return raw.collate('C')


def _condition(k: Kind, f: str, op: str, v, of, state: str):
    if op == 'in':
        return or_(*[_condition(k, f, '=', x, of, state) for x in v]) if v else literal(False)
    if op == '=' and f in k.identity and not _in_key(k, f):
        return of.c[f'i_{f}'] == (hashlib.sha256(v.encode()).hexdigest() if v is not None else None)
    c = _value(k, f, of, state)
    if op in ('=', '!='):
        if v is None:
            return c.is_(None) if op == '=' else c.is_not(None)
        v = literal(v, JSONB) if k.fields[f] == 'json' else v
        return c == v if op == '=' else c.is_distinct_from(v)
    if op == 'contains':
        return func.strpos(func.lower(c), func.lower(v)) > 0
    return {'<': c < v, '<=': c <= v, '>': c > v, '>=': c >= v}[op]


def _order(k: Kind, q: Question, of, state: str) -> list:
    out = []
    for f, down in q.order:
        v = _value(k, f, of, state)
        v = v.desc() if down else v.asc()
        out.append(v if _in_key(k, f) else v.nulls_last())      # an identifying field is never empty, and has an index
    return out + _ids(k, of)


class _Tx:
    def __init__(self, conn, bottom: 'Postgres'):
        self.c, self.b = conn, bottom

    @staticmethod
    def _now(k: Kind, r) -> Now:
        return Now(_key(k, r), r.seq, r.state, r.removed, r.accepted)

    @staticmethod
    def _merged(k: Kind, t: Table, *conditions, of=None):
        def last(col):
            return func.array_agg(aggregate_order_by(col, t.c.seq.desc()), type_=ARRAY(col.type))[1]
        return (select(*_ids(k, t), func.max(t.c.seq).label('seq'),
                       func.khajana_merge(aggregate_order_by(t.c.change, t.c.seq), type_=JSONB).label('state'),
                       last(t.c.removed).label('removed'), last(t.c.accepted).label('accepted'))
                .select_from(of if of is not None else t).where(*conditions).group_by(*_ids(k, t)))

    def latest(self, kind: Kind, keys: list[dict]) -> dict[str, Now]:
        t = table(kind)
        columns = [column(f'i_{f}', KEY_TYPES[kind.fields[f]]) for f in kind.identity]
        asked = func.unnest(*[cast([x[f] for x in keys], ARRAY(KEY_TYPES[kind.fields[f]])) for f in kind.identity]) \
            .table_valued(*columns, name='asked').render_derived()
        q = self._merged(kind, t, of=t.join(asked, and_(*[a == b for a, b in zip(_ids(kind, t), _ids(kind, asked))])))
        return {dumps((n := self._now(kind, r)).key): n for r in self.c.execute(q)}

    def rows(self, kind: Kind, key: dict) -> list[Row]:
        t = table(kind)
        return [Row(key, r.seq, r.change, r.removed, r.accepted, r.program, r.person, r.reached)
                for r in self.c.execute(select(t).where(*_is(kind, t, key)).order_by(t.c.seq))]

    def add(self, kind: Kind, rows: list[Row]) -> None:
        if not rows:
            return
        try:
            self.c.execute(insert(table(kind)), [
                {**{f'i_{f}': v for f, v in r.key.items()}, 'seq': r.seq, 'change': r.change, 'removed': r.removed,
                 'accepted': r.accepted, 'program': r.program, 'person': r.person} for r in rows])
        except IntegrityError as e:
            if getattr(e.orig, 'pgcode', None) != '23505':       # only the same key twice is somebody else at the same moment
                raise
            raise Raced() from e

    def find(self, kind: Kind, q: Question) -> list[Now]:
        t = table(kind)
        at = [t.c.accepted <= q.at] if q.at else []
        if kind.write_once:                                 # one row is the whole thing
            s = select(*_ids(kind, t), t.c.seq, t.c.change.label('state'), t.c.removed, t.c.accepted).where(
                *at, *[_condition(kind, f, op, v, t, 'change') for f, op, v in q.where])
            of, state = t, 'change'
        else:
            of = self._merged(kind, t, *at, *[_condition(kind, f, op, v, t, '') for f, op, v in q.where
                                              if _by_key(kind, f, op)]).subquery()
            state = 'state'
            s = select(of).where(~of.c.removed, *[_condition(kind, f, op, v, of, state) for f, op, v in q.where
                                                  if not _by_key(kind, f, op)])
        if q.newest_for:
            each = [_value(kind, f, of, state) for f in q.newest_for]
            of = s.distinct(*each).order_by(*each, *_order(kind, q, of, state)).subquery()
            state = 'state'
            s = select(of)
        s = s.order_by(*_order(kind, q, of, state)).offset(q.skip or None).limit(q.limit)
        return [self._now(kind, r) for r in self.c.execute(s)]

    def ask(self, kinds: list[Kind], q: question.Question, at: datetime | None, limit: int) -> tuple[list[dict], bool]:
        """The answer to a question in SQL, and whether there is more. The kinds it names stand before it as tables of their own."""
        schema = self.c.scalar(text("SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                    "WHERE c.oid = to_regclass('khajana_kind')"))
        others = set(self.c.scalars(text('SELECT lower(nspname) FROM pg_namespace')))
        if bad := {n for n in q.names if n in others and n not in {k.name for k in kinds}}:
            raise Wrong(f'the question names {", ".join(sorted(bad))}, a schema of the database', 'sql')
        tables = ', '.join(question.table_of(k, schema, at is not None) for k in kinds)
        said = f'{"WITH " + tables if tables else ""} SELECT * FROM ({q.sql}) AS its LIMIT {limit + 1}'
        self.c.execute(text("SET LOCAL search_path TO ''"))
        try:
            r = self.c.exec_driver_sql(said, {**q.values, **({'khajana_at': at} if at else {})})
            names = [c[0] for c in r.cursor.description]
            if twice := sorted({n for n in names if names.count(n) > 1}):
                raise Wrong(f'the question answers two columns named {", ".join(twice)}; name them with AS', 'sql')
            rows = r.fetchall()
        except DBAPIError as e:
            code = getattr(e.orig, 'pgcode', None) or ''
            if e.connection_invalidated or not code or code[:2] in ('08', '53') or code in ('40001', '40P01') \
                    or code[:2] == '57' and code != '57014':
                raise
            if code == '57014':
                raise Wrong('the question ran for 60 seconds and was stopped', 'too_slow') from e
            words = getattr(e.orig.diag, 'message_primary', None) or 'the database refuses the question'
            raise (NotThere if code == '42P01' else Wrong)(words, 'sql') from e
        except (ValueError, OverflowError) as e:            # such as the time 'infinity', which Python does not have
            raise Wrong(f'the question answers what cannot be told: {e}', 'sql') from e
        self.c.execute(text('SET LOCAL search_path TO DEFAULT'))
        return [{n: _told(n, v) for n, v in zip(names, x)} for x in rows[:limit]], len(rows) > limit

    def cleared(self, kind: Kind) -> datetime | None:
        return self.c.execute(select(KINDS.c.cleared).where(KINDS.c.name == kind.name)).scalar()

    def clear(self, kind: Kind, before: datetime) -> int:
        """Caller holds the kind alone. A write-once thing goes whole; of a thing that changes, its state then stays, as one row."""
        t = table(kind)
        if kind.write_once:
            gone = self.c.execute(delete(t).where(t.c[f'i_{kind.clear_by}'] < time_of(before))).rowcount
        else:
            ids = _ids(kind, t)
            old = select(*ids, func.max(t.c.seq).label('upto')).where(t.c.accepted < before).group_by(*ids) \
                .having(func.count() > 1).subquery()
            same = and_(*[a == b for a, b in zip(ids, _ids(kind, old))], t.c.seq <= old.c.upto)
            kept = []
            for r in self.c.execute(self._merged(kind, t, of=t.join(old, same))).all():
                key = _key(kind, r)
                last = self.c.execute(select(t).where(*_is(kind, t, key), t.c.seq == r.seq)).one()
                kept.append({**{f'i_{f}': v for f, v in key.items()}, 'seq': r.seq, 'change': r.state, 'removed': r.removed,
                             'accepted': r.accepted, 'reached': last.reached, 'program': last.program, 'person': last.person})
            gone = 0
            if kept:
                gone = self.c.execute(delete(t).where(same)).rowcount - len(kept)
                self.c.execute(insert(t), kept)
        self.c.execute(update(KINDS).where(KINDS.c.name == kind.name)
                       .values(cleared=func.greatest(func.coalesce(KINDS.c.cleared, before), before)))
        return gone

    def kinds(self) -> dict[str, Kind]:
        return {r.name: describe(r.name, r.said, stored=True) for r in self.c.execute(select(KINDS))}

    def stamp(self) -> str:
        """Of every description, and of who passes each kind's fence."""
        return self.c.scalar(text(
            "SELECT coalesce(md5(string_agg(concat_ws(' ', k.name, extract(epoch FROM k.described), obj_description(p.oid, 'pg_policy')), ',' "
            "ORDER BY k.name)), '') FROM khajana_kind k LEFT JOIN pg_policy p ON p.polrelid = to_regclass('thing_' || k.name) AND p.polname = :p"),
            {'p': self.b.ghera.d.app_policy})

    def describe(self, kind: Kind, program: str) -> None:
        self.c.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('khajana describe', 0))"))
        q = pg_insert(KINDS).values(name=kind.name, said=kind.said(), program=program)
        self.c.execute(q.on_conflict_do_update(index_elements=['name'], set_={'said': q.excluded.said,
                       'program': q.excluded.program, 'described': func.now()}))
        t = table(kind)
        t.create(self.c, checkfirst=True)
        for f in kind.identity[1:]:                         # the first is served by the primary key
            if kind.fields[f] == 'time':
                self.c.execute(text(f'CREATE INDEX IF NOT EXISTS "{_index(kind.name, f)}" ON "{t.name}" (i_{f})'))
        self.b.fence(self.c, {kind.name})

    def saved(self, program: str, id: str) -> tuple[str, dict] | None:
        r = self.c.execute(select(SAVED.c.digest, SAVED.c.answer).where(SAVED.c.program == program, SAVED.c.id == id)).one_or_none()
        return r and (r.digest, r.answer)

    def remember(self, program: str, id: str, digest: str, answer: dict) -> None:
        try:
            self.c.execute(insert(SAVED).values(program=program, id=id, digest=digest, answer=answer))
        except IntegrityError as e:
            if getattr(e.orig, 'pgcode', None) != '23505':       # only the same key twice is somebody else at the same moment
                raise
            raise Raced() from e

    def clear_saved(self, before: datetime) -> int:
        return self.c.execute(delete(SAVED).where(SAVED.c.at < before)).rowcount

    def clash(self, digest: str, held: dict, body: dict, why: list[dict]) -> None:
        self.c.execute(pg_insert(CLASHED).values(digest=digest, program=held['program'], person=held['person'], accepted=held['accepted'],
                                                 body=dumps(body), why=why).on_conflict_do_nothing(index_elements=['digest']))

    def clashes(self, program: str) -> list[dict]:
        return [{'id': r.id, 'person': r.person, 'accepted': r.accepted.isoformat(), 'save': loads(r.body), 'why': r.why}
                for r in self.c.execute(select(CLASHED).where(CLASHED.c.program == program).order_by(CLASHED.c.id))]

    def clash_seen(self, program: str, id: int) -> bool:
        return id < 2**63 and self.c.execute(delete(CLASHED).where(CLASHED.c.program == program, CLASHED.c.id == id)).rowcount > 0

    def clashed(self) -> int:
        return self.c.scalar(select(func.count()).select_from(CLASHED))

    def looked(self, line: dict) -> None:
        self.c.execute(insert(LOOKED).values(**line))

    def who_looked(self, start, end, kind) -> list[dict]:
        q = select(LOOKED).where(LOOKED.c.at >= start, LOOKED.c.at < end).order_by(LOOKED.c.id)
        if kind:
            q = q.where(LOOKED.c.kind == kind)
        return [dict(r._mapping) for r in self.c.execute(q)]

    def clear_looked(self, before: datetime) -> int:
        return self.c.execute(delete(LOOKED).where(LOOKED.c.at < before)).rowcount


def _told(name: str, v):
    """A value of an answer as JSON has it. A float that is no number is told as PostgreSQL writes it."""
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, Decimal):
        return v if v.is_finite() else str(v)
    if isinstance(v, float):
        return v if v - v == 0 else str(v)
    if isinstance(v, datetime) and v.replace(tzinfo=None) in (datetime.max, datetime.min):
        raise Wrong(f'the question answers {name} as a time without end, which JSON does not have', 'sql')
    if isinstance(v, datetime):
        return time_of(v) if v.tzinfo else v.isoformat()
    if isinstance(v, (date, clock)):
        return v.isoformat()
    if isinstance(v, list):
        return [_told(name, x) for x in v]
    if isinstance(v, dict):
        return v
    raise Wrong(f'the question answers {name} as a {type(v).__name__}, which JSON does not have; cast it to text, or to a number', 'sql')


def _index(kind: str, f: str) -> str:
    return f'by_{hashlib.sha256(f"{kind} {f}".encode()).hexdigest()[:24]}'


# read-only, as after a failover; with class 53, no room or no connection left, and 57, stopped by hand or by time
NO_WRITES = ('25006', '55P03')


class _Read(Away):
    """Somebody is reading the table, for longer than this may wait."""


class _Undo(Exception):
    pass


class Postgres:
    def __init__(self, touch: str, look: str = '', owners=None, connections: int = 20, wait: int = 5):
        """owners() names, for each kind, its programs, the first of them the owner: ghera's declaration."""
        self.owners = owners or (lambda: {})
        self._touch = self._engine(touch, connections, wait, False)
        self._look = self._engine(look, connections, wait, True) if look else None
        self._ask = self._engine(touch, 4, wait, True)       # questions wait for each other, and no save for a question
        self._ask_look = self._engine(look, 4, wait, True) if look else None
        self._wait, self._silent_until = wait, 0.0
        self.ghera = Ghera(Declaration(
            tenant_setting='khajana.tenant', app_setting='khajana.program', tenant_column='khajana_tenant',
            owners=lambda: {f'thing_{k}': p[0] for k, p in self.owners().items() if p},
            open_to=lambda: {f'thing_{k}': tuple(p[1:]) for k, p in self.owners().items() if p},
            known=lambda: {'khajana_kind', 'khajana_looked', 'khajana_saved', 'khajana_self', 'khajana_clashed', 'khajana_revision'}))

    @staticmethod
    def _engine(dsn, connections, wait, readonly):
        # a day begins and a date is written the same whichever server answers
        options = '-c statement_timeout=60000 -c TimeZone=UTC -c DateStyle=ISO' + (' -c default_transaction_read_only=on' if readonly else '')
        return create_engine(dsn, poolclass=QueuePool, pool_size=connections, max_overflow=0, pool_pre_ping=True,
                             json_serializer=dumps, json_deserializer=loads,
                             connect_args={'connect_timeout': wait, 'options': options, 'keepalives_idle': 15,
                                           'tcp_user_timeout': 15000, 'application_name': 'khajana'})

    def fence(self, conn, only: set[str]) -> None:
        """The kinds' tables are open to the programs the settings name, and to no other. What was applied is written on the
        policy itself, so what is right already is found without a lock."""
        g = self.ghera
        one = Ghera(Declaration(**{**g.d.__dict__, 'owners': lambda: {t: o for t, o in g.d.owners().items()
                                                                      if t.removeprefix('thing_') in only}}))
        try:
            done = one.apply_apps(conn.connection.driver_connection)
        except psycopg2.errors.LockNotAvailable as e:       # ghera speaks to the driver itself, so nothing else maps this
            raise _Read() from e
        for t in done:
            conn.execute(text(f"COMMENT ON POLICY {g.d.app_policy} ON \"{t}\" IS '{self._reach(t)}'"))

    def _reach(self, t: str) -> str:
        said = self.ghera.app_policy_sql(t, self.ghera.d.owners()[t])
        return ','.join([self.ghera.d.owners()[t], *self.ghera.d.open_to()[t]]) + ' ' + hashlib.sha256(said.encode()).hexdigest()

    def refence(self) -> dict[str, set[str]]:
        """Each kind whose programs changed, one at a time. A save waits behind this one's wait for a table somebody reads, so
        that is short; and longer than a second, for only then does PostgreSQL call off its own vacuum."""
        have = self._written()
        wrong = [t for t in self.ghera.d.owners() if t in have and have[t] != self._reach(t)]
        random.shuffle(wrong)                               # so one that is always read does not keep the others waiting
        left, end = {}, time.monotonic() + 5
        for t in wrong:
            kind = t.removeprefix('thing_')
            try:
                if time.monotonic() > end:
                    raise _Read()
                with self.touch('*') as tx:
                    tx.c.execute(text("SET LOCAL lock_timeout = '1500ms'"))
                    self.fence(tx.c, {kind})
            except _Read:
                left[kind] = self._pass(have[t])
        return left

    def _written(self) -> dict[str, str | None]:
        with self.touch('*') as tx:
            return {r.kind: r.reach for r in tx.c.execute(text(
                "SELECT c.relname AS kind, CASE WHEN c.relrowsecurity AND c.relforcerowsecurity THEN obj_description(p.oid, 'pg_policy') END "
                "AS reach FROM khajana_kind k JOIN pg_class c ON c.oid = to_regclass('thing_' || k.name) "
                "LEFT JOIN pg_policy p ON p.polrelid = c.oid AND p.polname = :p"), {'p': self.ghera.d.app_policy})}

    @staticmethod
    def _pass(reach: str | None) -> set[str]:
        return set((reach or ' ').split(' ')[0].split(',')) - {''}

    def shut(self) -> dict[str, set[str]]:
        """Each kind whose fence another worker set by another programs file, and who passes it. Nothing is changed: the worker
        that started last is right, and two that each put it right would never end."""
        have, mine = self._written(), self.ghera.d.owners()
        return {t.removeprefix('thing_'): self._pass(r) for t, r in have.items() if t in mine and r != self._reach(t)}

    def whose(self) -> str | None:
        with self.touch('') as tx:
            return tx.c.scalar(select(SELF.c.name))

    @contextmanager
    def _with(self, engine, program: str, share=(), alone=()):
        if engine in (self._touch, self._ask) and time.monotonic() < self._silent_until:
            raise Away()
        began = time.monotonic()
        try:
            conn = engine.connect()
        except OperationalError as e:
            if engine is self._touch and time.monotonic() - began > .2:
                self._silent_until = time.monotonic() + 1      # the next callers do not each wait to learn the same; a quick no costs them nothing
            raise Away() from e
        try:
            trans = conn.begin()
            conn.execute(text("SELECT set_config('khajana.program', :p, true), set_config('khajana.tenant', :t, true)"),
                         {'p': '' if program == '*' else program, 't': 'ALL_TENANTS' if program == '*' else ''})
            for how, names in (('_shared', share), ('', alone)):
                for n in names:
                    conn.execute(text(f"SELECT pg_advisory_xact_lock{how}(hashtextextended(:n, 1))"), {'n': n})
            yield conn
        except DBAPIError as e:
            gone = e.connection_invalidated
            conn.close()
            code = getattr(e.orig, 'pgcode', None) or ''
            if gone or code in NO_WRITES or code[:2] in ('53', '57'):
                raise Away(str(e.orig).splitlines()[0] if code else '') from e
            if code in ('40P01', '40001'):
                raise Raced() from e
            raise
        except BaseException:
            conn.close()
            raise
        try:
            trans.commit()
        except DBAPIError as e:
            conn.invalidate()
            raise Unsure() from e
        finally:
            conn.close()

    @contextmanager
    def touch(self, program: str, share=(), alone=()):
        with self._with(self._touch, program, share, alone) as conn:
            yield _Tx(conn, self)

    def _age(self, conn) -> float:
        """A copy is as old as the last change it has taken in, or younger; the writer itself is 0."""
        r = conn.execute(text('SELECT pg_is_in_recovery(), extract(epoch FROM clock_timestamp() - '
                              'pg_last_xact_replay_timestamp())')).one()
        return 0.0 if not r[0] else float(r[1]) if r[1] is not None else float('inf')

    @contextmanager
    def look(self, program: str, engine=None):
        if self._look is None:
            raise Away()
        with self._with(engine or self._look, program) as conn:
            yield _Tx(conn, self), self._age(conn)

    @contextmanager
    def touch_ask(self, program: str):
        with self._with(self._ask, program) as conn:
            yield _Tx(conn, self)

    def look_ask(self, program: str):
        return self.look(program, self._ask_look)

    def health(self) -> dict:
        out: dict = {'database': 'reached', 'copy': None}
        try:
            with self.touch('') as tx:
                tx.c.execute(select(KINDS.c.name).limit(1))
                tx.looked({'at': func.now(), 'program': '', 'kind': '', 'given': False, 'which': [], 'asked': {}})
                raise _Undo                                 # a database that only reads is no writer; nothing stays of this
        except _Undo:
            pass
        except (Away, Unsure):
            out['database'] = 'not reached'
        if self._look is not None:
            try:
                with self.look('') as (_, age):
                    out['copy'] = {'reached': True, 'behind_seconds': None if age == float('inf') else round(age, 1)}
            except (Away, Unsure):
                out['copy'] = {'reached': False, 'behind_seconds': None}
        return out
