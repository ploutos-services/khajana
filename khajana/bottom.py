"""What khajana asks of whatever keeps its rows. khajana/postgres.py is the one in use; tests/stand_in.py is another, and
the same tests pass on both. Nothing above this line knows a database."""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from .kinds import Kind, Wrong


class Away(Exception):
    """The database cannot be reached, or takes no writes; nothing was saved."""


class Others(Away):
    """The database is another copy's."""


class Unsure(Exception):
    """The database went while saving: it may or may not have been saved. The same save can be sent again."""


class Raced(Exception):
    """Somebody else's save came first; look again."""


class NotThere(Wrong):
    """A question in SQL names a table that is not there."""


@dataclass
class Row:
    key: dict
    seq: int                     # 1, 2, 3 … of one thing; the mark of a thing is its newest
    change: dict                 # only what changed
    removed: bool
    accepted: datetime
    program: str
    person: str | None
    reached: datetime | None = None


@dataclass
class Now:
    key: dict
    seq: int
    state: dict                  # without the key
    removed: bool
    accepted: datetime

    @property
    def thing(self) -> dict:
        return {**self.key, **self.state}                    # the text of a long one is in the state, and stands for its sha256


@dataclass
class Question:
    where: list[tuple[str, str, Any]] = field(default_factory=list)     # field, one of OPS, value in its one form
    order: list[tuple[str, bool]] = field(default_factory=list)         # field, downwards
    newest_for: list[str] = field(default_factory=list)
    limit: int | None = None
    skip: int = 0
    at: datetime | None = None


OPS = ('=', '!=', '<', '<=', '>', '>=', 'in', 'contains')


class Tx(Protocol):
    def latest(self, kind: Kind, keys: list[dict]) -> dict[str, Now]: ...           # by dumps(key), removed ones too
    def rows(self, kind: Kind, key: dict) -> list[Row]: ...                         # oldest first
    def add(self, kind: Kind, rows: list[Row]) -> None: ...                         # Raced when a seq is taken
    def find(self, kind: Kind, q: Question) -> list[Now]: ...                       # removed ones left out
    def cleared(self, kind: Kind) -> datetime | None: ...
    def clear(self, kind: Kind, before: datetime) -> int: ...
    def kinds(self) -> dict[str, Kind]: ...
    def stamp(self) -> str: ...                                                     # another one once any description changed
    def describe(self, kind: Kind, program: str) -> None: ...
    def saved(self, program: str, id: str) -> tuple[str, dict] | None: ...          # the digest of the save, and its answer
    def remember(self, program: str, id: str, digest: str, answer: dict) -> None: ...   # Raced when it is there
    def clear_saved(self, before: datetime) -> int: ...
    def clash(self, digest: str, held: dict, body: dict, why: list[dict]) -> None: ...   # once for each digest
    def clashes(self, program: str) -> list[dict]: ...
    def clash_seen(self, program: str, id: int) -> bool: ...
    def clashed(self) -> int: ...
    def looked(self, line: dict) -> None: ...
    def who_looked(self, start: datetime, end: datetime, kind: str | None) -> list[dict]: ...
    def clear_looked(self, before: datetime) -> int: ...


class Bottom(Protocol):
    def touch(self, program: str, share: tuple = (), alone: tuple = ()) -> AbstractContextManager[Tx]: ...
    def look(self, program: str) -> AbstractContextManager[tuple[Tx, float]]: ...   # and how many seconds old it may be
    def refence(self) -> dict[str, set[str]]: ...       # opens each kind to the programs the settings name, and to no other. Those
                                                        # somebody is reading for long are left: each with the programs it is open to
    def whose(self) -> str | None: ...                  # the copy these rows belong to
    def health(self) -> dict: ...
