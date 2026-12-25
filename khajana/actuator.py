"""What a monitoring program reads: the needs of the deployment's manifest, service.json, by name, each with yes or no, never a
value. Without a manifest beside it khajana names none."""
from __future__ import annotations

import json
import os

MANIFEST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'service.json')
OPTIONAL = {'KHAJANA_COPY', 'KHAJANA_HOLD', 'KHAJANA_KEEP', 'KHAJANA_ADDRESS', 'KHAJANA_HELD_RED', 'KHAJANA_MOST',
            'KHAJANA_LOG', 'KHAJANA_LOG_KEYS'}


def needs() -> list[dict]:
    if not os.path.exists(MANIFEST):
        return []
    with open(MANIFEST, encoding='utf-8') as f:
        said = json.load(f)
    out = []
    for r in said['requires']:
        if not (key := r.get('key')):
            continue
        there = bool(os.environ.get(key, '').strip())
        out.append({'key': key, 'validate': r['validate'], 'ok': there or key in OPTIONAL,
                    'detail': 'set' if there else 'not set, and optional' if key in OPTIONAL else 'not set'})
    return out
