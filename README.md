# MiniDB · SQL Database Engine

A small relational database written in Python 3.10+. Follow a SQL statement from the first token to the rows printed in your terminal. The engine uses only the Python standard library. SQLite appears exclusively in the comparison tests.

## Try it in one minute

Run these commands in PowerShell or a terminal with Python on your path. On Windows, you can substitute `py` for `python`.

```sh
git clone https://github.com/Crisgl/SQL-Database-Engine.git
cd SQL-Database-Engine
python -m minidb -f examples/demo.sql
```

The [demo](examples/demo.sql) builds two tables in memory and answers a question: **Which customers placed the two largest paid orders?**

```sql
SELECT name, amount FROM orders JOIN customers ON orders.customer_id = customers.id WHERE status = 'paid' ORDER BY amount DESC LIMIT 2;
```

| name | amount |
| --- | ---: |
| Ana | 260 |
| Sofia | 120 |

The order worth 180 is pending. Filtering before sorting and limiting keeps it out of the result.

## Inspect the query plan

Prefix that query with `EXPLAIN` to see how MiniDB will run it.

| Operation | What happens |
| --- | --- |
| INDEX LOOKUP orders.status | Read the bucket for paid orders. |
| INDEX JOIN customers.id | Probe the customer primary key for each matching order. |
| FILTER | Check the full predicate. |
| SORT amount | Place the largest amounts first. |
| LIMIT 2 | Return up to two rows. |

Without the status index the first operation becomes a table scan. Without an index on the right join key, the engine builds a temporary hash table. An equality buried under `OR` cannot narrow the entire input safely, so the planner skips it.

## Open a persistent database

Use a fresh filename for the first command. On subsequent runs, use only the second command to reopen the saved data.

```sh
python -m minidb shop.json -f examples/demo.sql
python -m minidb shop.json
```

Enter one statement per line. Use `.tables` to list tables and `.quit` to exit. Try undoing a change:

```sql
BEGIN;
UPDATE orders SET status = 'paid' WHERE id = 102;
SELECT status FROM orders WHERE id = 102;
ROLLBACK;
SELECT status FROM orders WHERE id = 102;
```

The first query returns `paid`. The second returns `pending`. A transaction ends with `COMMIT` or `ROLLBACK`. Closing the shell discards uncommitted changes.

## Use the Python API

```python
from minidb import Database

db = Database()
db.execute("CREATE TABLE sensors (id INTEGER PRIMARY KEY, voltage REAL)")
db.execute("INSERT INTO sensors VALUES (1, 3.30), (2, 2.85)")
result = db.execute("SELECT id FROM sensors WHERE voltage < 3.0")
assert result.rows == [(2,)]
```

## Implementation

- [Parser](minidb/parser.py) recognizes identifiers, numbers, quoted strings, comments and operators. Recursive descent gives parentheses priority over `AND`, then `OR`.
- [Engine](minidb/engine.py) resolves column names, validates types and primary keys, and executes queries. A failed write discards the candidate snapshot. Successful commits flush a temporary file and replace the previous JSON file.
- [Shell](minidb/__main__.py) runs scripts and interactive statements, formatting results as tables.
- [Tests](tests/test_engine.py) cover failed writes, rollback, persistence, duplicate join keys, nulls, parsing and index maintenance. A seeded test compares 100 generated queries with SQLite.

```sh
python -m unittest -v
```

## Supported subset and tradeoffs

| Area | Scope |
| --- | --- |
| Schema | CREATE TABLE, INTEGER, REAL, TEXT, single-column PRIMARY KEY, CREATE INDEX |
| Writes | Multi-row INSERT in schema order, UPDATE, DELETE |
| Reads | SELECT, one inner equijoin, WHERE, IS NULL, IS NOT NULL, AND, OR, one ORDER BY column, LIMIT |
| Transactions | BEGIN, COMMIT, ROLLBACK, autocommit outside a transaction |

Designed for small datasets and one writer. Data lives in memory, writes copy the database and rebuild indexes, and each commit rewrites the snapshot. There is no concurrent writer coordination or crash recovery log. Use trusted files and explicit types. Aliases, aggregates, subqueries and implicit SQL type conversions are outside this dialect.
