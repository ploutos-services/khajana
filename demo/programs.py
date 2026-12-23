"""Prints the demo's KHAJANA_PROGRAMS: one program, home, whose key is the words demo-key. khajana is told only a key's sha256."""
import hashlib
import json

kinds = ['lamp', 'reading']
print(json.dumps({'programs': {'home': {'key_sha256': hashlib.sha256(b'demo-key').hexdigest(),
                                        'save': kinds, 'get': kinds, 'describe': kinds, 'looked': True}}}, indent=1))
