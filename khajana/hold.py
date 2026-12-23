"""Where a save of write-once things waits while the database is away, in the order it was accepted. It survives a restart
of the program and of its machine: SQLite, each save on the disk before it is answered. The place is the setting
KHAJANA_HOLD; without one, nothing is held. What waits here is on its way, and is nobody's second record."""
from __future__ import annotations

import fcntl
import os
import sqlite3
import threading
from datetime import datetime, timezone

from .kinds import dumps, loads


class Hold:
    def __init__(self, folder: str):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        self._only = open(os.path.join(folder, 'in-use'), 'w')
        try:
            fcntl.flock(self._only, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f'KHAJANA_HOLD {folder} is in use by another khajana')
        self.lock = threading.RLock()                       # one at a time: accepting, delivering
        self.db = sqlite3.connect(os.path.join(folder, 'held.sqlite'), check_same_thread=False, isolation_level=None)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS held (n INTEGER PRIMARY KEY AUTOINCREMENT, program TEXT NOT NULL, person TEXT,
                                             accepted TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS thing (which TEXT NOT NULL, n INTEGER NOT NULL, content TEXT NOT NULL,
                                              PRIMARY KEY (which, n));
            CREATE TABLE IF NOT EXISTS clash (n INTEGER PRIMARY KEY, program TEXT NOT NULL, person TEXT, accepted TEXT NOT NULL,
                                              body TEXT NOT NULL, why TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS kind (name TEXT PRIMARY KEY, said TEXT NOT NULL);''')

    def put(self, program: str, person: str | None, accepted: datetime, body: dict, things: list[tuple[str, dict]]) -> set[str]:
        """Held, or the names of the things that are already held with other content, and then nothing is."""
        with self.lock:
            other = {which for which, content in things
                     for have in self.db.execute('SELECT content FROM thing WHERE which = ?', (which,)).fetchall()
                     if any(dumps(loads(have[0]).get(f)) != dumps(v) for f, v in content.items())}
            if other:
                return other
            # The very same save again, by the same program, waits already. One that only overlaps is a save of its own: the other
            # may clash and take its things with it.
            if self.db.execute('SELECT 1 FROM held WHERE program = ? AND person IS ? AND body = ?', (program, person, dumps(body))).fetchone():
                return set()
            self.db.execute('BEGIN IMMEDIATE')
            try:
                n = self.db.execute('INSERT INTO held (program, person, accepted, body) VALUES (?,?,?,?)',
                                    (program, person, accepted.isoformat(), dumps(body))).lastrowid
                self.db.executemany('INSERT INTO thing VALUES (?,?,?)', [(which, n, dumps(content)) for which, content in things])
                self.db.execute('COMMIT')
            except BaseException:
                self.db.execute('ROLLBACK')
                raise
            return set()

    def first(self) -> dict | None:
        with self.lock:
            r = self.db.execute('SELECT n, program, person, accepted, body FROM held ORDER BY n LIMIT 1').fetchone()
        return r and {'n': r[0], 'program': r[1], 'person': r[2], 'accepted': datetime.fromisoformat(r[3]), 'body': loads(r[4])}

    def done(self, held: dict, why: list | None = None, body: dict | None = None) -> None:
        """body: of the save, only what was refused."""
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            if why is not None:
                self.db.execute('INSERT OR REPLACE INTO clash VALUES (?,?,?,?,?,?)', (
                    held['n'], held['program'], held['person'], held['accepted'].isoformat(), dumps(body or held['body']), dumps(why)))
            self.db.execute('DELETE FROM thing WHERE n = ?', (held['n'],))
            self.db.execute('DELETE FROM held WHERE n = ?', (held['n'],))
            self.db.execute('COMMIT')

    def state(self) -> dict:
        with self.lock:
            n, oldest = self.db.execute('SELECT count(*), min(accepted) FROM held').fetchone()
            clashed = self.db.execute('SELECT count(*) FROM clash').fetchone()[0]
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(oldest)).total_seconds() if oldest else 0
        return {'held': n, 'oldest_seconds': round(max(age, 0), 1), 'clashed': clashed}

    def clashes(self, program: str) -> list[dict]:
        with self.lock:
            return [{'id': r[0], 'person': r[1], 'accepted': r[2], 'save': loads(r[3]), 'why': loads(r[4])} for r in self.db.execute(
                'SELECT n, person, accepted, body, why FROM clash WHERE program = ? ORDER BY n', (program,))]

    def clash_seen(self, program: str, n: int) -> bool:
        if n >= 2**63:
            return False
        with self.lock:
            return self.db.execute('DELETE FROM clash WHERE program = ? AND n = ?', (program, n)).rowcount > 0

    def remember(self, kinds: dict[str, dict]) -> None:
        """The descriptions, so that a khajana started while the database is away can still check a save."""
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            self.db.execute('DELETE FROM kind')
            self.db.executemany('INSERT INTO kind VALUES (?,?)', [(k, dumps(v)) for k, v in kinds.items()])
            self.db.execute('COMMIT')

    def remembered(self) -> dict[str, dict]:
        with self.lock:
            return {k: loads(v) for k, v in self.db.execute('SELECT name, said FROM kind')}
