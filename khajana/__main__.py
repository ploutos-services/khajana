"""python -m khajana prepare | serve | clear | check | health | about

    prepare   the database's own tables and the fence, up to this version; repeatable, run by a deploy
    serve     the program
    clear     old history, as KHAJANA_KEEP says; run on a schedule
    check     the proof that this copy works, through its own door: 0, 1 naming the step, 3 when only KHAJANA_ADDRESS failed
    health    what the running copy says of itself; 0 when it answers
    about     which copy, ground and commit the settings make this

Settings, all from the environment:

    KHAJANA_DATABASE   where rows are written, postgresql://…            KHAJANA_COPY   a copy that may answer a get (optional)
    KHAJANA_PROGRAMS   the file that names the programs, their keys' sha256 and their kinds
    KHAJANA_HOLD       a folder that survives a restart, for saves accepted while the database is away (optional)
    KHAJANA_HELD_RED   health is red when a save has waited longer than these seconds (300)
    KHAJANA_KEEP       how many days history is kept, by kind, "looks" for the log, and
                       "saves" for the ids of saves: reading=400,looks=2000,saves=30
    KHAJANA_LOG        on: every look at this database is logged; off, or not set: none is
    KHAJANA_LOG_KEYS   the kinds whose keys say nothing about anyone, client,account: a look's line in the output
                       holds such a key as it is, and of any other kind a digest of it (optional)
    KHAJANA_BIND       host:port, or unix:/path                          KHAJANA_MOST   things in one answer (10000)
    KHAJANA_ENV        which ground this is                              KHAJANA_NAME   which application's copy this is
    KHAJANA_COMMIT     set by the image
    KHAJANA_CHECK_KEY  the key of the program `check`                    KHAJANA_ADDRESS   the copy's own https name, for check
The certificate behind KHAJANA_ADDRESS is verified by the system's store, or by the file Python's own SSL_CERT_FILE names.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import socket
import stat
import sys
import time
from datetime import datetime, timedelta, timezone

from .actuator import needs
from .app import application
from .bottom import Others
from .check import Door, NotWorking, check
from .hold import Hold
from .kinds import Wrong
from .postgres import Postgres
from .service import Khajana, Unsaid, owners, programs


def need(name: str) -> str:
    v = os.environ.get(name, '').strip()
    if not v:
        raise SystemExit(f'{name} is not set')
    return v


def said(name: str) -> str | None:
    return os.environ.get(name, '').strip() or None


def log_looks() -> bool | None:
    v = said('KHAJANA_LOG')
    if v not in (None, 'on', 'off'):
        raise SystemExit(f'KHAJANA_LOG is on or off, and not {v!r}')
    return v and v == 'on'


def log_keys() -> frozenset[str]:
    return frozenset(filter(None, (n.strip() for n in (said('KHAJANA_LOG_KEYS') or '').split(','))))


def about() -> dict:
    return {'name': said('KHAJANA_NAME'), 'environment': said('KHAJANA_ENV'), 'commit': said('KHAJANA_COMMIT')}


def bottom():
    progs = programs(open(need('KHAJANA_PROGRAMS'), encoding='utf-8').read())
    return Postgres(need('KHAJANA_DATABASE'), os.environ.get('KHAJANA_COPY', '').strip(), lambda: owners(progs)), progs


def prepare() -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError
    b, _ = bottom()
    c = Config()
    c.set_main_option('script_location', os.path.join(os.path.dirname(__file__), 'revisions'))
    for again in range(10, -1, -1):
        try:
            with b._touch.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout = '500ms'"))      # beside a running khajana: never in its way for long
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('khajana prepare', 0))"))   # one worker's at a time
                c.attributes['connection'] = conn
                command.upgrade(c, 'head')
                if name := said('KHAJANA_NAME'):
                    conn.execute(text('INSERT INTO khajana_self SELECT :n WHERE NOT EXISTS (SELECT 1 FROM khajana_self)'), {'n': name})
                    if (whose := conn.scalar(text('SELECT name FROM khajana_self'))) != name:
                        raise SystemExit(f'this database is the copy {whose!r}, and KHAJANA_NAME is {name!r}')
            break
        except OperationalError as e:
            if not again or getattr(e.orig, 'pgcode', None) != '55P03':
                raise SystemExit(f'not prepared: {str(e.orig).strip().splitlines()[0]}')
            time.sleep(.5)
    print('prepared')                                       # who passes the fence is put right by the start, not beside the one that runs


def _free(path: str) -> None:
    """A socket left by a khajana that was killed goes; one that answers is somebody's."""
    try:
        if not stat.S_ISSOCK(os.stat(path).st_mode):
            raise SystemExit(f'KHAJANA_BIND {path} is no socket')
    except FileNotFoundError:
        return
    with socket.socket(socket.AF_UNIX) as s:
        try:
            s.connect(path)
        except ConnectionRefusedError:
            return                                      # the start puts its own in its place
    raise SystemExit(f'KHAJANA_BIND {path} is in use by another khajana')


def serve() -> None:
    import uvicorn
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))       # the first program of a container ignores it otherwise, until uvicorn listens
    bind = need('KHAJANA_BIND')
    if bind.startswith('unix:'):
        _free(bind[5:])
    b, progs = bottom()
    folder = said('KHAJANA_HOLD')
    try:
        k = Khajana(b, progs, Hold(folder) if folder else None, int(os.environ.get('KHAJANA_MOST', '10000')),
                    float(os.environ.get('KHAJANA_HELD_RED', '300')),
                    about={**about(), 'since': datetime.now(timezone.utc).isoformat(timespec='seconds')}, log_looks=log_looks(),
                    log_keys=log_keys())
    except Unsaid as e:
        raise SystemExit(str(e))
    except Others as e:
        raise SystemExit(f'KHAJANA_NAME is {said("KHAJANA_NAME")!r}, and KHAJANA_DATABASE is another\'s: {e}')
    host, _, port = bind.rpartition(':')
    where = {'uds': bind[5:]} if bind.startswith('unix:') else {'host': host, 'port': int(port)}
    # a stop lets what is under way finish: a statement runs at most 60 seconds
    uvicorn.run(application(k, needs=needs), access_log=False, server_header=False, timeout_graceful_shutdown=60, **where)


def proof() -> None:
    key = need('KHAJANA_CHECK_KEY')
    try:
        check(Door(need('KHAJANA_BIND')), key)
    except NotWorking as e:
        raise SystemExit(f'khajana does not work: {e}')
    address = said('KHAJANA_ADDRESS')
    if address:
        try:
            check(Door(address), key)
        except NotWorking as e:
            print(f'khajana works, and does not at {address}: {e}', file=sys.stderr)
            sys.exit(3)
    print('khajana works' + (f', also at {address}' if address else '; KHAJANA_ADDRESS is not set, so its name was not tried'))


def health() -> None:
    try:
        _, h = Door(need('KHAJANA_BIND')).ask('GET', '/v1/health')
    except NotWorking as e:
        raise SystemExit(str(e))
    print(json.dumps(h))


def clear() -> None:
    b, progs = bottom()
    try:
        k = Khajana(b, progs, about=about(), log_looks=log_looks())
    except Unsaid as e:
        raise SystemExit(str(e))
    for part in filter(None, need('KHAJANA_KEEP').split(',')):
        name, _, days = part.strip().partition('=')
        if not days.isdigit() or int(days) < 1:
            raise SystemExit(f'KHAJANA_KEEP: {part!r} is not kind=days')
        before = datetime.now(timezone.utc) - timedelta(days=int(days))
        try:
            n = {'looks': k.clear_looked, 'saves': k.clear_saved}.get(name, lambda t: k.clear(name, t))(before)
        except Wrong as e:
            raise SystemExit(f'KHAJANA_KEEP: {e}')
        print(f'{name}: {n} row(s) older than {days} days cleared')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s %(message)s')
    acts = {'prepare': prepare, 'serve': serve, 'clear': clear, 'check': proof, 'health': health,
            'about': lambda: print(json.dumps(about()))}
    if len(sys.argv) != 2 or sys.argv[1] not in acts:
        sys.exit(__doc__)
    acts[sys.argv[1]]()
