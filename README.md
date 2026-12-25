# khajana

*Khajana* (ख़ज़ाना) is Hindi for a treasury. Good ideas about keeping data are well known, and every application builds them again. khajana builds them once.
A library such as SQLAlchemy hides the SQL; khajana wraps it, and makes the storage decisions too. The application says what is true, over HTTP, and is left with its own business.

By Umesh Mittal. Copyright Ploutos Services LLC, under the Apache License 2.0.

**This is an alpha, 0.3.0.** Every promise below has a test that runs on a real PostgreSQL. It has not yet carried a production
application, and the API may still change.

## What an application gets

- **One save and one get,** the same for every application, in any language that speaks HTTP and JSON. No tables to design, no migrations, no ORM.
- **Questions in SQL.** Each kind of thing is a table of what is true now. Totals, joins and the rest are PostgreSQL's own.
- **Immutable.** Nothing is overwritten. A change is added, and the old value stays, with who saved it and when. Ask for a thing as it stood at any moment, or for its whole history.
- **Nobody writes over somebody else.** What you get comes with a mark. If it changed since, your save is refused and you are shown what is there.
- **Idempotent.** A save with an id can be sent twice and counts once: the first answer comes back, and nothing is added. A thing that never changes needs no id.
- **Together or not at all.** Many things in one save. Or each on its own. Or a whole list: "these are all there are".
- **Readings survive an outage.** Things that never change, such as readings and events, are accepted while the database is away, kept on disk, and delivered in order.
- **Made for a global layout.** The application knows one address, khajana's. Behind it khajana has one database to write to and, if you like, a copy to read from.
  Where those are belongs to the infrastructure. It can change, and the application stays the same.
- **Workers.** Run the same khajana more than once before one database. When one stops, another answers.
- **Who looked.** Turn the log on, and every look at the database is logged, refused ones too.
- **Authentication and authorization, for programs.** Each proves itself with its key. One list says what it may save and get; PostgreSQL enforces it, by [ghera](https://github.com/ploutos-services/ghera).

**What stays with the application.** khajana serves programs only. Whom a program shows its data to is outside khajana.

**What it does not do, in this version:** there are no pages for people, only the API. Only PostgreSQL is underneath, and a question in SQL is PostgreSQL's SQL. All saves go to
one database.

## Try it

With Docker:

    git clone https://github.com/ploutos-services/khajana && cd khajana
    docker compose up -d --build --wait
    python3 demo/try.py                   describes, saves, gets, is refused an old mark, reads the history, asks in SQL
    docker compose down -v                removes all of it

Or by hand, while it runs:

    curl -X PUT  localhost:8080/v1/kinds/lamp -H 'X-Khajana-Key: demo-key' \
         -d '{"identity": ["id"], "fields": {"id": "text", "room": "text", "watts": "number"}}'
    curl -X POST localhost:8080/v1/save -H 'X-Khajana-Key: demo-key' \
         -d '{"things": [{"kind": "lamp", "thing": {"id": "porch", "room": "porch", "watts": 9}}]}'
    curl -X POST localhost:8080/v1/get -H 'X-Khajana-Key: demo-key' -d '{"kind": "lamp", "which": {"id": "porch"}}'
    curl -X POST localhost:8080/v1/ask -H 'X-Khajana-Key: demo-key' -d '{"sql": "select room, sum(watts) as watts from lamp group by room"}'

## Describe a kind of thing, once

    PUT /v1/kinds/device
    {"identity": ["id"], "fields": {"id": "text", "name": "text", "room": "text", "watts": "number"}}

Types: `text`, `whole`, `number` (exact), `number(2)` (rounded to 2 decimals, the even one on a tie), `flag`, `date`, `time` (with its zone), `json`, and
`long`, a text of any length that may also identify a thing. A whole number sent for a text is kept as its digits. A later description may add fields; it does not
change the type of one.

| Also | It means |
|---|---|
| `"write_once": true` | a thing never changes after it is saved: a reading, an event, a scan. Saves of it are accepted while the database is away |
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
- A field left out is unchanged. A field sent as `null` is empty now. `"whole": true` beside `thing` says these are all its fields: one left out is empty now.
  `"remove": true` removes a thing; its history stays.
- Many things in one save are kept together or not at all. **`"each": true`** beside `things` judges each on its own: the good ones are saved, and `refused` names every
  other by its `place` in the save, counted from 0, what identifies it, the `reason` and a `code`. `saved` is true only when nothing was refused.
- The same thing twice in one save counts once when both are alike.
- `"already": true` beside a thing in the answer: another save had made it so, one of yours before or somebody else's.
- **"These are all there are":** `"all": [{"kind": "part", "where": {"device": "lamp"}, "mark": <the mark of the list you got>}]` removes what
  the save does not name. An empty list is refused unless it says `"empty_is_meant": true`.

Every refusal has a `code`: `malformed`, `not_described`, `not_allowed`, `twice`, `clash`, `id_reused`, `cleared`, `waiting` (a held save says otherwise), `sql`,
`too_slow`, `busy`, `away`, or `unsure`, when it may have been saved.

## Get

    POST /v1/get
    {"kind": "device", "which": {"id": "lamp"}}                              one thing
    {"kind": "device", "where": [["room", "=", "porch"]], "order": ["-watts"], "limit": 10}
    {"kind": "reading", "newest_for": ["sensor"], "order": ["-at"]}          the newest for each sensor
    {"kind": "device", "which": {"id": "lamp"}, "at": "2026-01-01T00:00:00Z"}     as it stood then
    {"kind": "device", "which": {"id": "lamp"}, "history": true}

Conditions: `=` `!=` `<` `<=` `>` `>=` `in` `contains`. The answer is the newest there is. With `"age_ok": 60` a copy may answer if it is at most 60 seconds
old, and the answer says how old it is. A copy that nothing has been written to for a while counts as old.
With `"if_away": 3600` the answer is the newest, and only when the database is away a copy's, at most that old.
`limit` is 1 or more, and `"more"` says there are others. `kept_from` says from when history is kept, where some was cleared.

## Ask in SQL

    POST /v1/ask
    {"sql": "select room, sum(watts) as watts from device where watts > :least group by room", "with": {"least": 5}}

answers `{"rows": [{"room": "porch", "watts": 9}], "more": false}`. PostgreSQL does the work; khajana hands the question on.

- **Each kind is a table** of its name, with a row for each thing as it is now, a column for each field, and `khajana_mark`. With `"at"`, as it stood then.
- Values go in `with` and are written `:name` in the question. `limit`, `age_ok` and `if_away` are as in a get.
- **It is one SELECT, and it only reads.** Joins, groups, windows, `with`, and PostgreSQL's functions for numbers, texts, times, JSON and arrays are there. Comments are not,
  nor names of schemas, nor functions that change every time or reach outside the question. A list of columns is written after `as`: `generate_series(1, 9) as g(n)`.
- A field whose name is a word of SQL is written in quotes: `"on"`. An interval is cast to text.
- A day begins in UTC. For another zone say so: `(at at time zone 'America/New_York')::date`.
- A question runs at most 60 seconds, and saves never wait for one.

## Who looked

With the setting `KHAJANA_LOG=on` every look at the database is logged, refused ones too: who, when, what was asked, and for a get which things were handed out. An ask is logged with
its kinds and its words, without its texts and numbers. What cannot be logged is not handed out. Not set, nothing is logged; who saved a thing is always kept.

    POST /v1/looked   {"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z", "kind": "patient"}

Each look is also a line of khajana's output, for a log that the administrator of the database cannot change. If it cannot be written, nothing is handed out:

    security who=asha act=open tenant=- kind=investor id=sha256:… whose=? rows=1 answer=given program=office request=…

A key may be a name, so the line holds a digest of it. It hides the name from a reader, not from one who tries names against it. `KHAJANA_LOG_KEYS=investor,account` names the kinds whose
keys say nothing about anyone; those are written as they are. A question in SQL has `id=-` and the number of rows.

The log names a thing by what identifies it, so a kind that is logged is best identified by a number, never by a name.

## The helper, for Python

[client/khajana_client.py](client/khajana_client.py) is one file with no other library. Copy it into the application.

    k = Khajana('https://khajana.example', key)
    k.save(thing('device', {'id': 'lamp', 'room': 'porch'}))              has an id by itself, and is sent again when the answer was lost
    k.change('device', {'id': 'lamp'}, lambda d: {'watts': d['watts'] + 1})      asked again when somebody else was first
    readings = Keep(k, 'readings.sqlite', refused=print)
    readings.keep('reading', [{'sensor': 'hall', 'at': '2026-12-01T10:00:00Z', 'value': 20.5}])      kept on disk until khajana has it

`keep` is for what nobody decides on: a thing it still holds is in no answer of khajana's. What a rule reads back before it acts is saved with `save`.

An application then hears back in three cases: what it said makes no sense, somebody else changed the same thing, or it wants to change something while the database
is away. In another language, call the same addresses.

## Run it yourself

It is tested on Python 3.13 with PostgreSQL 17 and 18, and needs a database of its own, owned by a login that is **no superuser**: PostgreSQL lets a superuser past the fence.
One khajana serves one application; a second application has its own, with a database of its own.

    python3 -m venv venv && venv/bin/pip install -r requirements.txt
    venv/bin/python -m khajana            lists the settings, and: prepare, serve, clear, check, health, about

1. Set `KHAJANA_DATABASE`, `KHAJANA_PROGRAMS` and `KHAJANA_BIND`. Set `KHAJANA_HOLD`, a folder that survives a restart, or nothing is accepted while the database is away.
2. `prepare` makes khajana's own tables. Run it before each new version starts.
3. `serve` runs it. Put a proxy with TLS in front: khajana speaks plain HTTP, on a port or on a socket.
4. `clear` removes old history, as `KHAJANA_KEEP` says. Without it everything is kept.

Each program that calls has a name and a key, in the file `KHAJANA_PROGRAMS`, which holds only the key's sha256:

    {"programs": {"office": {"key_sha256": "…", "save": ["device"], "get": ["device"], "describe": ["device"], "looked": false}}}

A program with `"ask": false` gets things and may not ask in SQL. Use it where each look must name the things it saw: the log of a question in SQL cannot.

After a change to that file, restart khajana.

**Workers.** One khajana may run as several: the same program, the same version, the same settings, in one place or several. Any of them answers any request, and when one
stops the others go on. They share the database; there is no first among them. Give each a `KHAJANA_HOLD` of its own, and all the same programs file and `KHAJANA_LOG`.

- The helper takes a list of addresses and uses the next when one does not answer. A proxy can do the same; it goes by the answers, not by `/v1/health`, which is for people.
- Workers do not make the database fault tolerant. While it is away each holds, in its folder, the things that never change which it accepted. Another worker does not see those until they
  are delivered, seconds after the database is back. If two workers accepted one reading with different contents, the first delivered is kept and the other is a clash.

`GET /v1/health` needs no key: the version, the database, the copy and how far behind it is, how many saves wait and how long.

`python -m khajana check` proves a running khajana through its own door: it needs a program `check` that may save, get and describe the kind `khajana_check`, and its key in `KHAJANA_CHECK_KEY`.

## The tests

    venv/bin/python tests/run.py

Every promise above, on a PostgreSQL of its own that is started, stopped and cut off on purpose. It needs PostgreSQL's server programs under
`/usr/lib/postgresql`, as Debian and Ubuntu place them, takes about half a minute, and touches nothing else.

## Inside

`rules.py` is what save and get mean, and knows no database. `bottom.py` is what it asks of whatever keeps the rows, `postgres.py` answers it with
SQLAlchemy, and `tests/stand_in.py` answers it with plain lists; the same tests pass on both. `hold.py` is where saves wait while the database is away.
`question.py` reads a question in SQL word by word, and builds what PostgreSQL is given from the words it knows.
