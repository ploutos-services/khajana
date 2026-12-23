"""What an application says about a kind of thing, and the one form each value is kept in.

    {"identity": ["number"], "fields": {"number": "text", "name": "text"},
     "write_once": false, "clear": false, "clear_by": null}

A value has ONE form, so that the same content is always equal: a number is exact and has no spare zeros, a time is
in UTC to the microsecond, which also makes times and dates sort as text.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from typing import Any

import simplejson

NAME = re.compile(r'^[a-z][a-z0-9_]{0,49}$')
TYPES = ('text', 'long', 'whole', 'number', 'number(0) to number(20)', 'flag', 'date', 'time', 'json')
ROUNDED = re.compile(r'^number\((\d|1\d|20)\)$')
OURS = ('pg_', 'thing_', 'khajana_')                         # names a question in SQL may not write


class Wrong(ValueError):
    """The caller's request is malformed; the words are for the caller. why, when there is more than one thing to say."""
    def __init__(self, words: str, code: str = 'malformed', why: list[dict] | None = None):
        super().__init__(words)
        self.code, self.why = code, why or [{'reason': words, 'code': code}]


def dumps(value: Any) -> str:
    return simplejson.dumps(value, use_decimal=True, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                            allow_nan=False)


def loads(text: Any) -> Any:
    return simplejson.loads(text, use_decimal=True, allow_nan=False)


def read(text: str) -> Any:
    """A caller's JSON. What no database can keep is refused here, wherever in it it stands."""
    try:
        said = loads(text)
        again = dumps(said)
        again.encode()
    except (ValueError, RecursionError):
        raise Wrong('the body is not JSON that can be kept')
    if '\\u0000' in again.replace('\\\\', ''):
        raise Wrong('the body holds a character that cannot be kept')
    return said


def _number(v: Any) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, Decimal, str)):
        raise Wrong('is not a number')
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise Wrong('is not a number')
    if not d.is_finite() or abs(d.adjusted()) > 1000 or len(d.as_tuple().digits) > 1000:
        raise Wrong('is not a number that can be kept')
    text = format(d, 'f')
    text = text.rstrip('0').rstrip('.') if '.' in text else text
    return Decimal('0') if text in ('', '-', '-0') else Decimal(text)


def _clean(v: Any) -> Any:
    """A json value, its numbers in their one form, refused where a database cannot keep it."""
    if isinstance(v, str):
        if '\x00' in v or any(0xD800 <= ord(c) <= 0xDFFF for c in v):
            raise Wrong('holds a character that cannot be kept')
        return v
    if isinstance(v, (int, Decimal)) and not isinstance(v, bool):
        return _number(v)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {_clean(k): _clean(x) for k, x in v.items()}
    return v


def time_of(v: Any) -> str:
    try:
        t = datetime.fromisoformat(v) if isinstance(v, str) else v
        if not isinstance(t, datetime):
            raise ValueError
    except ValueError:
        raise Wrong('is not a time')
    if t.tzinfo is None:
        raise Wrong('is a time without its zone')
    try:
        return t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ').rjust(27, '0')
    except OverflowError:
        raise Wrong('is not a time that can be kept')


def one_form(kind_of_value: str, v: Any, asked: bool = False) -> Any:
    """asked: a value asked for, which is not rounded."""
    if v is None:
        return None
    if kind_of_value in ('text', 'long'):
        if isinstance(v, int) and not isinstance(v, bool):
            v = str(_number(v))                             # a device's number, where a text is kept: its digits
        if not isinstance(v, str):
            raise Wrong('is not text')
        return _clean(v)
    if kind_of_value == 'whole':
        d = _number(v)
        if d != d.to_integral_value():
            raise Wrong('is not a whole number')
        return d
    if kind_of_value == 'number':
        return _number(v)
    if to := ROUNDED.match(kind_of_value):
        d = _number(v)
        return d if asked or -d.as_tuple().exponent <= (n := int(to[1])) else \
            _number(d.quantize(Decimal(1).scaleb(-n), ROUND_HALF_EVEN, Context(prec=2100)))
    if kind_of_value == 'flag':
        if not isinstance(v, bool):
            raise Wrong('is not true or false')
        return v
    if kind_of_value == 'date':
        try:
            return date.fromisoformat(v).isoformat()
        except (ValueError, TypeError):
            raise Wrong('is not a date')
    if kind_of_value == 'time':
        return time_of(v)
    return _clean(v)


@dataclass(frozen=True)
class Kind:
    name: str
    identity: tuple[str, ...]
    fields: dict[str, str]
    write_once: bool = False
    clear: bool = False
    clear_by: str | None = None      # write-once: the time field that says how old a thing is
    log_gets: bool = False           # what 0.1.0 wrote in a description: only the start still asks for it (service.py)

    def said(self) -> dict:
        return {'identity': list(self.identity), 'fields': dict(self.fields), 'write_once': self.write_once,
                'clear': self.clear, 'clear_by': self.clear_by}

    def base(self, field: str) -> str:
        return 'number' if ROUNDED.match(self.fields[field]) else self.fields[field]

    def value(self, field: str, v: Any, asked: bool = False) -> Any:
        if field not in self.fields:
            raise Wrong(f'{self.name} has no field {field!r}')
        try:
            return one_form(self.fields[field], v, asked)
        except Wrong as e:
            raise Wrong(f'{self.name}.{field} {e}', e.code)

    def which(self, thing: dict, asked: bool = False) -> dict:
        """What identifies a thing, as the caller knows it."""
        return {f: self.value(f, thing.get(f), asked) for f in self.identity}

    def key(self, thing: dict) -> dict:
        """What identifies it in the tables: of a long text its sha256, for which the text is among the rest."""
        out = {}
        for f in self.identity:
            v = self.value(f, thing.get(f))
            if v is None:
                raise Wrong(f'{self.name} is identified by {", ".join(self.identity)}, and {f} is missing or empty')
            if self.fields[f] == 'whole':
                if abs(v) >= 2**63:
                    raise Wrong(f'{self.name}.{f} is too large to identify a thing')
                v = int(v)
            if self.fields[f] == 'text' and len(v.encode()) > 500:
                raise Wrong(f'{self.name}.{f} is too long to identify a thing')
            out[f] = hashlib.sha256(v.encode()).hexdigest() if self.fields[f] == 'long' else v
        if len(dumps(out).encode()) > 2000:
            raise Wrong(f'what identifies this {self.name} is too long')
        return out

    def rest(self, thing: dict) -> dict:
        return {f: self.value(f, v) for f, v in thing.items()
                if f not in self.identity or self.fields[f] == 'long'}

    def whole(self, state: dict) -> dict:
        """Every field, a field never saved being empty."""
        return {f: state.get(f) for f in self.fields}


def describe(name: str, said: Any, before: Kind | None = None, stored: bool = False) -> Kind:
    """stored: read back from where it is kept, perhaps by an older khajana."""
    if not isinstance(name, str) or not NAME.match(name):
        raise Wrong('a kind is named in small letters, digits and _, at most 50')
    if not isinstance(said, dict):
        raise Wrong('a description is an object')
    logged = False
    if stored:
        logged = said.get('log_gets', False)
        said = {k: v for k, v in said.items() if k != 'log_gets'}
    elif 'log_gets' in said:
        raise Wrong('the log is not of one kind any more: the setting KHAJANA_LOG=on logs every look at the database')
    if not stored and not before and name.startswith(OURS) and name != 'khajana_check':
        raise Wrong(f'a kind is not named {name}: {", ".join(OURS)} begin names of the database\'s own')
    extra = set(said) - {'identity', 'fields', 'write_once', 'clear', 'clear_by'}
    if extra:
        raise Wrong(f'a description has no {", ".join(sorted(extra))}')
    fields, identity = said.get('fields'), said.get('identity')
    if not isinstance(fields, dict) or not fields:
        raise Wrong('a description names its fields')
    for f, t in fields.items():
        if not NAME.match(f):
            raise Wrong(f'the field {f!r} is not named in small letters, digits and _')
        if not stored and f.startswith(OURS) and not (before and f in before.fields):
            raise Wrong(f'the field {f} begins as names of the database\'s own do: {", ".join(OURS)}')
        if not isinstance(t, str) or t not in TYPES[:4] + TYPES[5:] and not ROUNDED.match(t):
            raise Wrong(f'{f} is of type {t!r}; the types are {", ".join(TYPES)}')
    if len(fields) > 500:
        raise Wrong('a kind has at most 500 fields')
    if not isinstance(identity, list) or not 1 <= len(identity) <= 16 or not all(isinstance(f, str) for f in identity) \
            or len(set(identity)) != len(identity):
        raise Wrong('a description names the fields that identify a thing, 1 to 16, each once')
    for f in identity:
        if f not in fields:
            raise Wrong(f'{f!r} identifies the thing and is not one of its fields')
        if fields[f] == 'json' or fields[f].startswith('number'):
            raise Wrong(f'{f} is {fields[f]} and cannot identify a thing; a whole number or a text can')
    for flag in ('write_once', 'clear'):
        if not isinstance(said.get(flag, False), bool):
            raise Wrong(f'{flag} is true or false')
    k = Kind(name, tuple(identity), dict(fields), said.get('write_once', False),
             said.get('clear', False), said.get('clear_by'), logged)
    if k.clear and k.write_once and (k.clear_by not in identity or fields.get(k.clear_by) != 'time'):
        raise Wrong('a write-once kind that is cleared names in clear_by the time that identifies it')
    if k.clear_by is not None and not (k.clear and k.write_once):
        raise Wrong('clear_by belongs to a write-once kind that is cleared')
    if before:
        if k.identity != before.identity:
            raise Wrong(f'{name} is identified by {", ".join(before.identity)}; that cannot change')
        if k.write_once != before.write_once:
            raise Wrong(f'{name} was described with write_once {str(before.write_once).lower()}; that cannot change')
        if before.write_once and before.clear and (not k.clear or k.clear_by != before.clear_by):
            raise Wrong(f'{name} is cleared by {before.clear_by}; that cannot change')
        for f, t in before.fields.items():
            if fields.get(f) != t:
                raise Wrong(f'{name}.{f} is {t}; a field once described stays as it is')
    return k
