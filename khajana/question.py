"""An application's question in SQL, read word by word before PostgreSQL reads it.

The rows of all programs lie behind row policies that trust one setting, and a function could change that setting from inside
a SELECT. So what reaches PostgreSQL is built here again from the words read, and only from words known to do no more than ask:
a function by the list below, a cast by the list of types, no name of a schema, and every text as a value of the driver's.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from .kinds import Kind, Wrong

TYPES = set('''text varchar char character bpchar int integer int2 int4 int8 smallint bigint numeric decimal real float float4 float8
double boolean bool date time timetz timestamp timestamptz interval json jsonb uuid'''.split())

# Every form of each is looked up in PostgreSQL's own catalogue by tests/run.py: none volatile, none that runs a text as SQL,
# reads a setting, or names an object of the database.
FUNCTIONS = set('''
count sum avg min max stddev stddev_pop stddev_samp variance var_pop var_samp corr covar_pop covar_samp regr_avgx regr_avgy regr_count
regr_intercept regr_r2 regr_slope regr_sxx regr_sxy regr_syy bool_and bool_or every bit_and bit_or string_agg array_agg json_agg jsonb_agg
json_object_agg jsonb_object_agg percentile_cont percentile_disc mode grouping
row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value
coalesce nullif greatest least cast row array
abs ceil ceiling floor round trunc sign sqrt cbrt exp ln log log10 power mod div gcd lcm width_bucket pi degrees radians sin cos tan cot asin acos
atan atan2 sinh cosh tanh scale trim_scale min_scale factorial
length char_length character_length octet_length lower upper initcap substring substr left right trim ltrim rtrim btrim position strpos overlay
replace translate split_part reverse concat concat_ws starts_with ascii chr md5 format to_hex string_to_array regexp_replace regexp_match
regexp_matches regexp_count regexp_like regexp_substr regexp_instr regexp_split_to_array regexp_split_to_table string_to_table
now date_trunc date_part extract date_bin age make_date make_time make_timestamp make_timestamptz make_interval justify_days justify_hours
justify_interval isfinite to_char to_date to_timestamp to_number date timezone
unnest generate_series generate_subscripts array_length array_lower array_upper array_ndims array_position array_positions array_append
array_prepend array_cat array_remove array_replace array_to_string cardinality
to_json to_jsonb row_to_json json_build_object jsonb_build_object json_build_array jsonb_build_array json_array_length jsonb_array_length
json_array_elements jsonb_array_elements json_array_elements_text jsonb_array_elements_text json_each jsonb_each json_each_text jsonb_each_text
json_object_keys jsonb_object_keys json_extract_path jsonb_extract_path json_extract_path_text jsonb_extract_path_text json_typeof
jsonb_typeof json_strip_nulls jsonb_strip_nulls jsonb_set jsonb_insert jsonb_path_query jsonb_path_exists jsonb_path_match jsonb_path_query_array
jsonb_path_query_first'''.split())

# words of the language that a parenthesis may follow; none names a function
WORDS = set('''select from where and or not in exists any some all as on using over filter by when then else case join lateral union except
intersect distinct having limit offset between like ilike is with values group sets rollup cube materialized interval end to escape
similar symmetric recursive'''.split())
NEVER = set('''into uescape current_user session_user user current_role current_catalog current_schema system_user information_schema public'''.split())
OURS = ('pg_', 'thing_', 'khajana_')
MARK = 'khajana_mark'

_token = re.compile(r'''
    (?P<space>[ \t\r\n\f\v]+)
  | (?P<text>'(?:[^']|'')*')
  | (?P<quoted>"[^"]*")
  | (?P<number>(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?(?![A-Za-z0-9_]))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<cast>::)
  | (?P<value>:[a-z_][a-z0-9_]*)
  | (?P<op>[-+*/<>=~!@\#%^&|?]+)
  | (?P<mark>[()\[\],.:])
''', re.X)


def _no(words: str) -> Wrong:
    return Wrong(f'the question {words}', 'sql')


class Question:
    """sql and values are for the driver; plain is for the log, its texts and numbers left out; names is every name in it that
    could be a kind."""

    def __init__(self, sql: Any, given: Any, mine: set[str]):
        if not isinstance(sql, str) or not sql.strip():
            raise _no('is a text of SQL')
        given = {} if given is None else given
        if not isinstance(given, dict):
            raise _no('has its values in with: names, and the value of each')
        self.names: set[str] = set()
        self.values: dict[str, Any] = {}
        out, plain, used = [], [], set()
        open_: list[str] = []                                   # what each parenthesis belongs to
        before, last = '', ''                                   # the word before, and the name before a parenthesis
        i, wants_type = 0, False
        words = dots = 0
        while i < len(sql):
            if sql[i:i + 2] in ('--', '/*'):
                raise _no('has no comments')
            if re.match(r'[uU]&["\']', sql[i:i + 3]):
                raise _no('has no U& before a quote')
            m = _token.match(sql, i)
            if not m:
                raise _no(f'has {sql[i:i + 12]!r}, which is not taken')
            i, what, w = m.end(), m.lastgroup, m.group()
            if what == 'space':
                continue
            words += 1
            if words == 1 and w.lower() not in ('select', 'with', '('):
                raise _no('is one SELECT')
            if wants_type and (what != 'name' or w.lower() not in TYPES):
                raise _no(f'casts to {w}, which is not among the types it may cast to: {", ".join(sorted(TYPES))}')
            is_type, wants_type = wants_type, False
            follows = sql[i:].lstrip(' \t\r\n\f\v')[:1]
            if what == 'text':
                if re.match(r'[A-Za-z0-9_]', sql[m.start() - 1:m.start()]):
                    raise _no('has no letter before a quote')
                v = f't{len(self.values)}'
                self.values[v] = w[1:-1].replace("''", "'")
                out.append(f'%({v})s')
                plain.append('?')
            elif what == 'value':
                name = w[1:]
                if name not in given:
                    raise _no(f'names {w}, and with has none')
                used.add(name)
                self.values[f'v_{name}'] = _value(name, given[name])
                out.append(f'%(v_{name})s')
                plain.append(w)
            elif what in ('name', 'quoted'):
                name = w.lower()
                if what == 'quoted':
                    name = w[1:-1].lower()
                    if not re.fullmatch(r'[a-z_][a-z0-9_]*', name):
                        raise _no(f'has the name {w}; a name is letters, digits and _')
                if len(name) > 63:
                    raise _no('has a name longer than 63 letters')
                if (name in NEVER and (what == 'name' or name in ('public', 'information_schema'))) \
                        or name in REG:
                    raise _no(f'has {w}, which is not taken')
                if name.startswith(OURS) and name not in mine and name != MARK:
                    raise _no(f'names {w}; it asks of kinds, by their names')
                if follows == '(' and not is_type:
                    alias = before in ('as', 'with')
                    if before == '.':
                        raise _no(f'calls {w} after a dot')
                    if not alias and name not in FUNCTIONS and (what == 'quoted' or name not in WORDS):
                        raise _no(f'calls {w}, which is not among the functions it may call; a list of columns is written after AS')
                dots = dots + 1 if before == '.' else 0
                if dots > 1:
                    raise _no('has a name of three parts')
                if before not in ('.', 'as'):
                    self.names.add(name)
                out.append(w)
                plain.append(w)
                if name == 'as' and what == 'name' and open_ and open_[-1] == 'cast':
                    wants_type = True
                if name != 'recursive' or before != 'with':     # WITH RECURSIVE x (a, b) as WITH x (a, b)
                    before = name if what == 'name' else 'quoted'
                last = name if what == 'name' else ''
                continue
            else:
                if what == 'op' and ('--' in w or '/*' in w):
                    raise _no('has no comments')
                if w in '([':
                    open_.append(last if w == '(' and before == last else w)
                elif w in ')]' and what == 'mark':
                    if not open_:
                        raise _no('closes what it did not open')
                    open_.pop()
                elif what == 'cast':
                    wants_type = True
                out.append(w.replace('%', '%%'))
                plain.append('?' if what == 'number' else w)
            before, last = w, ''
        if open_:
            raise _no('does not close what it opens')
        if wants_type:
            raise _no('casts to nothing')
        if left := set(given) - used:
            raise _no(f'does not name {", ".join(sorted(left))}, which with holds')
        self.sql, self.plain = ' '.join(out), ' '.join(plain)


REG = {'regclass', 'regproc', 'regprocedure', 'regoper', 'regoperator', 'regtype', 'regrole', 'regnamespace', 'regconfig',
       'regdictionary', 'regcollation', 'regdatabase'}


def _value(name: str, v: Any) -> Any:
    if isinstance(v, list):
        return [_value(name, x) for x in v]
    if v is None or isinstance(v, (str, bool, int, Decimal)):
        return v
    raise _no(f'takes a text, a number, true, false, null or a list for {name}')


COLUMN = {'text': 'text', 'long': 'text', 'whole': 'numeric', 'number': 'numeric', 'flag': 'boolean', 'date': 'date',
          'time': 'timestamptz'}


def table_of(k: Kind, schema: str, at: bool) -> str:
    """A kind as a table of what is true now, or was at the moment %(khajana_at)s. The names in it are k's own, which a description
    lets be small letters, digits and _ only."""
    t = f'"{schema.replace(chr(34), chr(34) * 2).replace("%", "%%")}"'
    ids = ', '.join(f'i_{f}' for f in k.identity)
    when = ' WHERE accepted <= %(khajana_at)s' if at else ''
    state = 'change' if k.write_once else 'state'

    def field(f):
        kind = k.base(f)
        if f in k.identity and kind != 'long':
            return f'i_{f}::{COLUMN[kind]} AS "{f}"'
        if kind == 'json':
            return f"""nullif({state} -> '{f}', 'null'::jsonb) AS "{f}\""""
        return f"""({state} ->> '{f}')::{COLUMN[kind]} AS "{f}\""""
    fields = ', '.join(map(field, k.fields))
    if k.write_once:
        return f'"{k.name}" AS NOT MATERIALIZED (SELECT {fields}, seq::text AS {MARK} FROM {t}.thing_{k.name}{when})'
    return (f'"{k.name}" AS NOT MATERIALIZED (SELECT {fields}, seq::text AS {MARK} FROM (SELECT {ids}, max(seq) AS seq, '
            f'{t}.khajana_merge(change ORDER BY seq) AS state, (array_agg(removed ORDER BY seq DESC))[1] AS removed '
            f'FROM {t}.thing_{k.name}{when} GROUP BY {ids}) AS its WHERE NOT removed)')
