# khajana

*Khajana* (ख़ज़ाना) is Hindi for a treasury. An application says **save this** and **get that**, over HTTP. How it is kept is khajana's business: the
tables, the history, the retries, the locks, and what happens while the database is away.

By Umesh Mittal. Copyright Ploutos Services LLC, under the Apache License 2.0.

**This is an alpha, 0.1.0.** Every promise below has a test that runs on a real PostgreSQL. It has not yet carried a production
application, and the API may still change.

## What an application gets

- **One save and one get,** the same for every application, in any language that speaks HTTP and JSON. No tables to design, no migrations, no ORM.
- **Nothing is overwritten.** Every change is kept, with who saved it and when. Ask for a thing as it stood at any moment, or for its whole history.
- **Nobody writes over somebody else.** What you get comes with a mark. If it changed since, your save is refused and you are shown what is there.
- **Safe to send again.** Give a save an id; if the answer was lost, send it again, and the first answer comes back and nothing is added.
- **Together or not at all.** Many things in one save. Or a whole list: "these are all there are".
- **Readings survive an outage.** Things that never change, such as readings and events, are accepted while the database is away, kept on disk, and delivered in order.
- **Who looked.** Mark a kind, and every get of it is logged, refused ones too.
- **A fence in the database.** A program reaches the kinds you give it and no others; PostgreSQL enforces it, by [ghera](https://github.com/ploutos-services/ghera).

**What it does not do, in this version:** a get asks for one kind; there are no joins, sums or averages. There are no pages for people, only the API. Only PostgreSQL is
underneath. All saves go to one database.

## Try it

With Docker:

    git clone https://github.com/ploutos-services/khajana && cd khajana
    docker compose up -d --build --wait
    python3 demo/try.py                   describes, saves, gets, is refused an old mark, reads the history
    docker compose down -v                removes all of it

Or by hand, while it runs:

    curl -X PUT  localhost:8080/v1/kinds/lamp -H 'X-Khajana-Key: demo-key' \
         -d '{"identity": ["id"], "fields": {"id": "text", "room": "text", "watts": "number"}, "log_gets": true}'
    curl -X POST localhost:8080/v1/save -H 'X-Khajana-Key: demo-key' \
         -d '{"things": [{"kind": "lamp", "thing": {"id": "porch", "room": "porch", "watts": 9}}]}'
    curl -X POST localhost:8080/v1/get -H 'X-Khajana-Key: demo-key' -d '{"kind": "lamp", "which": {"id": "porch"}}'

## Describe a kind of thing, once

    PUT /v1/kinds/device
    {"identity": ["id"], "fields": {"id": "text", "name": "text", "room": "text", "watts": "number"}}

Types: `text`, `whole`, `number` (exact), `flag`, `date`, `time` (with its zone), `json`. A later description may add fields.

| Also | It means |
|---|---|
| `"write_once": true` | a thing never changes after it is saved: a reading, an event, a scan. Saves of it are accepted while the database is away |
| `"log_gets": true` | every get of it is logged: who, when, whose, given or refused |
| `"clear": true` | its old history may be cleared; a write-once kind names in `clear_by` the time that says how old a thing is |

## Save

    POST /v1/save
    {"things": [{"kind": "device", "thing": {"id": "lamp", "room": "porch"}, "mark": "3"}]}

- **200** `{"saved": true, …}`. **409** `{"saved": false, "why": [{"reason", "now", "mark"}]}`, with what is there now. **503**: the database
  is away; `"saved": false` means nothing was saved, `"saved": null` means it is not known. Send the same save again.
- **`"id": "any text of yours"`** beside `things` makes sending again safe whatever has happened since: the first answer comes back, word for word, and
  nothing is added. Without an id khajana recognizes a repeated save by its content, which cannot tell three cases from a new save: a first save of a
  thing somebody has since removed brings it back; a removal of a thing since saved again, and a whole list somebody has since changed, are answered
  "not saved". An id is remembered until `saves` in `KHAJANA_KEEP` clears it. A write-once thing needs none.
- **`mark`** comes with every thing you get. Send it back with the save. If somebody else changed the thing, you are told.
  Without a mark a save means "I expect nothing there".
- A field left out is unchanged. A field sent as `null` is empty now. `"remove": true` removes a thing; its history stays.
- Many things in one save are kept together or not at all.
- **"These are all there are":** `"all": [{"kind": "part", "where": {"device": "lamp"}, "mark": <the mark of the list you got>}]` removes what
  the save does not name. An empty list is refused unless it says `"empty_is_meant": true`.

## Get

    POST /v1/get
    {"kind": "device", "which": {"id": "lamp"}}                              one thing
    {"kind": "device", "where": [["room", "=", "porch"]], "order": ["-watts"], "limit": 10}
    {"kind": "reading", "newest_for": ["sensor"], "order": ["-at"]}          the newest for each sensor
    {"kind": "device", "which": {"id": "lamp"}, "at": "2026-01-01T00:00:00Z"}     as it stood then
    {"kind": "device", "which": {"id": "lamp"}, "history": true}

Conditions: `=` `!=` `<` `<=` `>` `>=` `in` `contains`. The answer is the newest there is. With `"age_ok": 60` a copy may answer if it is at most 60 seconds
old, and the answer says how old it is. A copy that nothing has been written to for a while counts as old.
`limit` is 1 or more, and `"more"` says there are others. `kept_from` says from when history is kept, where some was cleared.

## Who looked

    POST /v1/looked   {"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z", "kind": "patient"}

The log names a thing by what identifies it, so a kind that is logged is best identified by a number, never by a name.

## Run it yourself

It is tested on Python 3.13 with PostgreSQL 17 and 18, and needs a database of its own, owned by a login that is **no superuser**: PostgreSQL lets a superuser past the fence.
One khajana serves one application; for a second application, run a second one with a database of its own.

    python3 -m venv venv && venv/bin/pip install -r requirements.txt
    venv/bin/python -m khajana            lists the settings, and: prepare, serve, clear, check, health, about

1. Set `KHAJANA_DATABASE`, `KHAJANA_PROGRAMS` and `KHAJANA_BIND`. Set `KHAJANA_HOLD`, a folder that survives a restart, or nothing is accepted while the database is away.
2. `prepare` makes khajana's own tables. Run it before each new version starts.
3. `serve` runs it. Put a proxy with TLS in front: khajana speaks plain HTTP, on a port or on a socket.
4. `clear` removes old history, as `KHAJANA_KEEP` says. Without it everything is kept.

Each program that calls has a name and a key, in the file `KHAJANA_PROGRAMS`, which holds only the key's sha256:

    {"programs": {"office": {"key_sha256": "…", "save": ["device"], "get": ["device"], "describe": ["device"], "looked": false}}}

After a change to that file, restart khajana. `GET /v1/health` needs no key: the version, the database, the copy and how far behind it is, how many saves wait and how long.

`python -m khajana check` proves a running khajana through its own door: it needs a program `check` that may save, get and describe the kind `khajana_check`, and its key in `KHAJANA_CHECK_KEY`.

## The tests

    venv/bin/python tests/run.py

Every promise above, on a PostgreSQL of its own that is started, stopped and cut off on purpose. It needs PostgreSQL's server programs under
`/usr/lib/postgresql`, as Debian and Ubuntu place them, takes about half a minute, and touches nothing else.

## Inside

`rules.py` is what save and get mean, and knows no database. `bottom.py` is what it asks of whatever keeps the rows, `postgres.py` answers it with
SQLAlchemy, and `tests/stand_in.py` answers it with plain lists; the same tests pass on both. `hold.py` is where saves wait while the database is away.
