"""The addresses. Every body and answer is JSON; a program sends its key in X-Khajana-Key, and the person behind it, if
there is one, in X-Khajana-Person.

    POST /v1/save            200 saved · 409 not saved, and why · 503 the database is away
    POST /v1/get             200 · 503
    POST /v1/ask             a question in SQL: 200 · 422, with the database's words · 503
    PUT  /v1/kinds/{kind}    describe a kind        GET /v1/kinds
    POST /v1/looked          who looked at what, between two times
    GET  /v1/clashed         held saves that clashed      POST /v1/clashed/{id}/seen
    GET  /v1/health          no key; 200 well, 503 not
    GET  /actuator/info      for the monitoring's certificate, as the proxy in front names it in X-Client-Identity
"""
from __future__ import annotations

import contextlib
import logging
import re
import threading
import uuid

from sqlalchemy.exc import TimeoutError as PoolFull
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .bottom import Away, Unsure
from .kinds import Wrong, dumps, read
from .rules import NotSaved
from .service import Khajana, Refused

log = logging.getLogger('khajana')


def application(k: Khajana, most_bytes: int = 32 * 2**20, deliver_every: float = 2, needs=lambda: []) -> Starlette:
    def door(act):
        async def answer(request: Request) -> Response:
            rid = request.headers.get('x-request-id', '')
            rid = rid if re.fullmatch(r'[A-Za-z0-9._-]{8,64}', rid) else uuid.uuid4().hex
            try:
                body = bytearray()
                async for part in request.stream():
                    body += part
                    if len(body) > most_bytes:
                        raise Refused(f'a body holds at most {most_bytes} bytes', 413, 'malformed')
                status, said = await run_in_threadpool(_act, act, request, bytes(body), rid)
            except Refused as e:
                status, said = e.status, {'refused': str(e), 'code': e.code}
            if status in (401, 403) or status >= 500:
                log.warning('%s %s %s %s', rid, request.method, request.url.path, status)
            return Response(dumps(said), status, {'X-Request-ID': rid}, 'application/json')
        return answer

    def _act(act, request: Request, body: bytes, rid: str):
        saving = request.url.path == '/v1/save'
        try:
            p = k.program(request.headers.get('x-khajana-key'))
            try:
                said = read(body.decode()) if body else None
            except UnicodeDecodeError:
                raise Wrong('the body is not JSON')
            return 200, act(p, request.headers.get('x-khajana-person') or None, said, rid, request)
        except Refused as e:
            return e.status, {'refused': str(e), 'code': e.code}
        except (Wrong, RecursionError) as e:
            return 422, ({'saved': False} if saving else {}) | {'why': e.why if isinstance(e, Wrong) else [{'reason': 'too deep', 'code': 'malformed'}]}
        except NotSaved as e:
            return 409, {'saved': False, 'why': e.why}
        except Away as e:
            return 503, ({'saved': False} if saving else {}) | {'why': [{'reason': 'the database is away' + (f': {e}' if str(e) else ''), 'code': 'away'}],
                                                               'again': True}
        except Unsure:
            return 503, {'saved': None, 'why': [{'reason': 'the database went while saving; send the same save again', 'code': 'unsure'}], 'again': True}
        except PoolFull:
            return 503, ({'saved': False} if saving else {}) | {'why': [{'reason': 'khajana is busy', 'code': 'busy'}], 'again': True}
        except Exception:
            log.exception('%s %s %s failed', rid, request.method, request.url.path)
            return 500, {'why': [{'reason': f'khajana failed; its log has {rid}', 'code': 'failed'}]}

    def seen(p, person, body, rid, request):
        if not (k.clash_seen(p, request.path_params['id'])):
            raise Refused('no such clash of yours', 404, 'not_there')
        return {'seen': True}

    async def health(request: Request) -> Response:
        h = await run_in_threadpool(k.health)
        return Response(dumps(h), 200 if h['well'] else 503, media_type='application/json')

    async def info(request: Request) -> Response:
        ground = k.about.get('environment')
        if not ground or request.headers.get('x-client-identity') != f'monitoring@{ground}':
            return Response(dumps({'refused': 'this is for the monitoring'}), 403, media_type='application/json')
        return Response(dumps({'application': 'khajana', **k.about, 'health': '/v1/health', 'requirements': needs()}),
                        media_type='application/json')

    @contextlib.asynccontextmanager
    async def life(app):
        stop = threading.Event()

        def work():
            while not stop.wait(deliver_every):
                try:
                    if n := k.tend():
                        log.warning('delivered %s held save(s)', n)
                except (Away, Unsure):                      # the next round does it again
                    pass
                except Exception:
                    log.exception('delivering failed')
        t = threading.Thread(target=work, daemon=True)
        t.start()
        yield
        stop.set()
        await run_in_threadpool(t.join, 10)

    return Starlette(lifespan=life, routes=[
        Route('/v1/save', door(lambda p, who, body, rid, r: k.save(p, who, body, rid)), methods=['POST']),
        Route('/v1/get', door(lambda p, who, body, rid, r: k.get(p, who, body, rid)), methods=['POST']),
        Route('/v1/ask', door(lambda p, who, body, rid, r: k.ask(p, who, body, rid)), methods=['POST']),
        Route('/v1/kinds', door(lambda p, who, body, rid, r: {'kinds': {
            n: d.said() for n, d in k.kinds().items() if n in p.save | p.get | p.describe}}), methods=['GET']),
        Route('/v1/kinds/{kind}', door(lambda p, who, body, rid, r: k.describe(p, r.path_params['kind'], body)), methods=['PUT']),
        Route('/v1/looked', door(lambda p, who, body, rid, r: k.looked(p, body)), methods=['POST']),
        Route('/v1/clashed', door(lambda p, who, body, rid, r: {'clashed': k.clashes(p)}), methods=['GET']),
        Route('/v1/clashed/{id:int}/seen', door(seen), methods=['POST']),
        Route('/v1/health', health, methods=['GET']),
        Route('/actuator/info', info, methods=['GET'])])
