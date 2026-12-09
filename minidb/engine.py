"""Single-writer snapshot storage and relational query execution."""

import json
import operator
import os
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

from .parser import Parser, SQLError

OPS = {
    "=": operator.eq,
    "<>": operator.ne,
    "!=": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
}


@dataclass
class Result:
    columns: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    message: str = "OK"


def resolve(name, columns):
    matches = [
        i for i, c in enumerate(columns) if c == name or c.split(".")[-1] == name
    ]
    if not matches:
        raise SQLError(f"Unknown column: {name}")
    if len(matches) > 1:
        raise SQLError(f"Ambiguous column: {name}")
    return matches[0]


def compile_filter(expr, columns):
    """Bind names once, even for empty inputs. Only TRUE rows survive WHERE."""
    if expr is None:
        return lambda row: True
    op, a, b = expr
    if op in ("and", "or"):
        left, right = compile_filter(a, columns), compile_filter(b, columns)
        if op == "and":
            return lambda row: left(row) and right(row)
        return lambda row: left(row) or right(row)
    i = resolve(a, columns)
    if op == "isnull":
        return lambda row: row[i] is None
    if op == "notnull":
        return lambda row: row[i] is not None

    def matches(row):
        if row[i] is None or b is None:
            return False
        try:
            return OPS[op](row[i], b)
        except TypeError:
            raise SQLError(f"Incompatible comparison on {a}") from None

    return matches


def equality(expr):
    # A branch under OR cannot safely narrow the entire input.
    if not expr:
        return
    op, a, b = expr
    if op == "and":
        yield from equality(a)
        yield from equality(b)
    elif op == "=" and b is not None:
        yield a, b


def buckets(rows, i):
    result = defaultdict(list)
    for row in rows:
        if row[i] is not None:
            result[row[i]].append(row)
    return result


def build_indexes(tables):
    indexes = {}
    for name, t in tables.items():
        for row in t["rows"]:
            if len(row) != len(t["columns"]):
                raise SQLError("Wrong number of values")
            for value, (col, kind, key) in zip(row, t["columns"]):
                if value is None:
                    if key:
                        raise SQLError("Primary key cannot be NULL")
                    continue
                allowed = {"integer": (int,), "real": (int, float), "text": (str,)}
                if type(value) not in allowed[kind]:
                    raise SQLError(f"{col} expects {kind}")
        for i, (col, kind, key) in enumerate(t["columns"]):
            if key or col in t["indexes"].values():
                index = buckets(t["rows"], i)
                if key and len(index) != len(t["rows"]):
                    raise SQLError("Duplicate primary key")
                indexes[name, i] = index
    return indexes


def save(path, tables):
    if path is None:
        return
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf8", delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(
                {"version": 1, "tables": tables},
                out,
                ensure_ascii=False,
                allow_nan=False,
            )
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


class Database:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.tables = {}
        if self.path and self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf8"))
            if data.get("version") != 1:
                raise SQLError("Unknown storage version")
            self.tables = data["tables"]
        self.indexes = build_indexes(self.tables)
        self.snapshot = None

    def execute(self, sql):
        op, *args = Parser(sql).parse()
        if op in ("select", "explain"):
            return self.query(args[0], op == "explain")
        if op == "begin":
            if self.snapshot is not None:
                raise SQLError("Transaction already active")
            self.snapshot = self.tables, self.indexes
            return Result()
        if op in ("rollback", "commit"):
            if self.snapshot is None:
                raise SQLError("No active transaction")
            if op == "rollback":
                self.tables, self.indexes = self.snapshot
            else:
                save(self.path, self.tables)
            self.snapshot = None
            return Result()
        # Publish the candidate only after all checks and any disk write succeed.
        candidate = deepcopy(self.tables)
        result = mutate(candidate, op, *args)
        indexes = build_indexes(candidate)
        if self.snapshot is None:
            save(self.path, candidate)
        self.tables, self.indexes = candidate, indexes
        return result

    def query(self, q, explain):
        names = [q.table]
        if q.join:
            names.append(q.join[0])
        if len(set(names)) != len(names):
            raise SQLError("Self joins require aliases and are unsupported")
        columns = []
        for name in names:
            if name not in self.tables:
                raise SQLError(f"Unknown table: {name}")
            columns.extend(name + "." + c[0] for c in self.tables[name]["columns"])
        n = len(self.tables[q.table]["columns"])
        test = compile_filter(q.where, columns)
        fields = columns if q.fields == ["*"] else q.fields
        projection = [resolve(c, columns) for c in fields]
        order = resolve(q.order, columns) if q.order else None
        rows = self.tables[q.table]["rows"]
        plan = ["SCAN " + q.table]
        for col, value in equality(q.where):
            i = resolve(col, columns)
            if (q.table, i) in self.indexes:
                rows = self.indexes[q.table, i].get(value, [])
                plan = ["INDEX LOOKUP " + columns[i]]
                break
        if q.join:
            other, a, b = q.join
            i, j = sorted([resolve(a, columns), resolve(b, columns)])
            if not i < n <= j:
                raise SQLError("JOIN must reference both tables")
            index = self.indexes.get((other, j - n))
            plan.append(
                ("INDEX JOIN " if index is not None else "HASH JOIN ") + columns[j]
            )
            if not explain:
                if index is None:
                    index = buckets(self.tables[other]["rows"], j - n)
                rows = (
                    left + right for left in rows for right in index.get(left[i], ())
                )
        if q.where:
            plan.append("FILTER")
        if q.order:
            plan.append("SORT " + q.order)
        if q.limit is not None:
            plan.append(f"LIMIT {q.limit}")
        if explain:
            return Result(["operation"], [(step,) for step in plan])
        matched = filter(test, rows)
        if order is not None:
            matched = sorted(
                matched,
                key=lambda r: (r[order] is not None, r[order]),
                reverse=q.descending,
            )
        from itertools import islice

        output = [tuple(row[i] for i in projection) for row in islice(matched, q.limit)]
        return Result(fields, output)


def mutate(tables, op, *args):
    if op == "table":
        name, defs = args
        if name in tables:
            raise SQLError("Table already exists")
        if len({c[0] for c in defs}) != len(defs):
            raise SQLError("Duplicate column")
        if sum(c[2] for c in defs) > 1:
            raise SQLError("Only one primary key supported")
        tables[name] = {"columns": defs, "rows": [], "indexes": {}}
        return Result()
    if op == "index":
        idx, name, col = args
        if name not in tables:
            raise SQLError(f"Unknown table: {name}")
        if any(idx in t["indexes"] for t in tables.values()):
            raise SQLError("Index already exists")
        resolve(col, [c[0] for c in tables[name]["columns"]])
        tables[name]["indexes"][idx] = col
        return Result()
    name, *rest = args
    if name not in tables:
        raise SQLError(f"Unknown table: {name}")
    t = tables[name]
    if op == "insert":
        t["rows"].extend(rest[0])
        count = len(rest[0])
    else:
        assignments, where = rest
        columns = [name + "." + c[0] for c in t["columns"]]
        test = compile_filter(where, columns)
        changes = [(resolve(col, columns), v) for col, v in assignments]
        kept = []
        count = 0
        for row in t["rows"]:
            if test(row):
                count += 1
                if op == "delete":
                    continue
                for i, v in changes:
                    row[i] = v
            kept.append(row)
        t["rows"] = kept
    return Result(message=f"{count} row(s) affected")
