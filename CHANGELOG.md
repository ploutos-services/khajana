# Changelog

## Not yet released

- With `KHAJANA_LOG=on` each look is also a line of the output, so a log kept elsewhere has it too. `KHAJANA_LOG_KEYS` names the kinds whose keys are written as they are.
- A program with `"ask": false` may not ask in SQL. Left out, it may, as before.
- A database that goes away just as khajana does its own regular work is no longer written to the log as a failure.
- ghera 0.2.1.

## 0.3.0

- Workers: any number of the same khajana before one database, any of which may fail. A held save that clashed is in the database, so every worker tells it.
- The helper takes a list of addresses, and goes on to the next worker by itself.
- A worker whose programs file is not the one the fence was set by says so, in place of answering that nothing is there.
- A database that restarts costs no caller an answer once it is back.

## 0.2.1

- Several khajanas may stand before one database, one in each place. What is described to one, the others know at once.

## 0.2.0

- Ask in SQL: `POST /v1/ask`. Each kind is a table of what is true now, or was at a time.
- The log of who looked is one switch for the database, `KHAJANA_LOG=on`. `log_gets` on a kind is gone; a database that used it does not start until the switch is said.
- A save may judge each thing on its own (`each`), say these are all a thing's fields (`whole`), and hold a thing twice if both are alike.
- `number(2)` rounds; `long` is a text of any length that may identify a thing; a whole number for a text is kept as its digits.
- `if_away`: the newest, and a copy only when the database is away.
- Every refusal has a code, and every bad thing is named at once. `already` says that another save had made it so.
- A helper for Python: `client/khajana_client.py`.

## 0.1.0

The first published version, an alpha: save and get, kinds, marks, save ids, history, whole lists, the log of who looked, saves
held while the database is away, answers from a read copy, clearing, and the check. The API may still change.
