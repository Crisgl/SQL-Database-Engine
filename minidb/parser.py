"""Tokenizer and recursive-descent parser for a small SQL dialect."""

import re
from dataclasses import dataclass

TOKEN = re.compile(
    r"""(?P<skip>\s+|--[^\n]*)|(?P<string>'(?:''|[^'])*')|(?P<number>-?\d+(?:\.\d+)?)|(?P<word>[a-zA-Z_]\w*)|(?P<symbol><=|>=|<>|!=|[(),;.*=<>])"""
)


class SQLError(ValueError):
    pass


def tokenize(sql):
    pos = 0
    while pos < len(sql):
        match = TOKEN.match(sql, pos)
        if not match:
            raise SQLError(f"Unexpected character at position {pos}: {sql[pos]!r}")
        pos = match.end()
        if match.lastgroup != "skip":
            yield match.group().lower() if match.lastgroup == "word" else match.group()


@dataclass(frozen=True)
class Select:
    table: str
    fields: list[str]
    join: tuple | None
    where: tuple | None
    order: str | None
    descending: bool
    limit: int | None


class Parser:
    def __init__(self, sql):
        self.tokens = list(tokenize(sql))
        self.i = 0

    @property
    def current(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else ""

    def take(self):
        value = self.current
        if not value:
            raise SQLError("Unexpected end of statement")
        self.i += 1
        return value

    def accept(self, value):
        if self.current != value:
            return False
        self.i += 1
        return True

    def expect(self, value):
        if not self.accept(value):
            raise SQLError(
                f"Expected {value}, found {self.current or 'end of statement'}"
            )

    def name(self):
        word = self.take()
        if not re.fullmatch(r"[a-z_]\w*", word):
            raise SQLError(f"Expected identifier, found {word}")
        return word

    def column(self):
        name = self.name()
        return name + "." + self.name() if self.accept(".") else name

    def literal(self):
        value = self.take()
        if value == "null":
            return None
        if value.startswith("'"):
            return value[1:-1].replace("''", "'")
        if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
            if "." in value:
                number = float(value)
                if abs(number) == float("inf"):
                    raise SQLError("Number out of range")
                return number
            try:
                return int(value)
            except ValueError:
                raise SQLError("Integer out of range") from None
        raise SQLError(f"Expected a literal, found {value}")

    def sequence(self, parse):
        items = [parse()]
        while self.accept(","):
            items.append(parse())
        return items

    def predicate(self):
        if self.accept("("):
            expr = self.expression()
            self.expect(")")
            return expr
        col = self.column()
        if self.accept("is"):
            op = "notnull" if self.accept("not") else "isnull"
            self.expect("null")
            return op, col, None
        op = self.take()
        if op not in ("=", "!=", "<>", "<", ">", "<=", ">="):
            raise SQLError("Expected comparison")
        return op, col, self.literal()

    def conjunction(self):
        expr = self.predicate()
        while self.accept("and"):
            expr = ("and", expr, self.predicate())
        return expr

    def expression(self):
        expr = self.conjunction()
        while self.accept("or"):
            expr = ("or", expr, self.conjunction())
        return expr

    def select(self):
        fields = ["*"] if self.accept("*") else self.sequence(self.column)
        self.expect("from")
        table = self.name()
        join = None
        if self.current in ("inner", "join"):
            self.accept("inner")
            self.expect("join")
            other = self.name()
            self.expect("on")
            left = self.column()
            self.expect("=")
            join = other, left, self.column()
        where = self.expression() if self.accept("where") else None
        order = None
        desc = False
        if self.accept("order"):
            self.expect("by")
            order = self.column()
            desc = self.accept("desc")
            if not desc:
                self.accept("asc")
        limit = None
        if self.accept("limit"):
            limit = self.literal()
            if type(limit) != int or limit < 0:
                raise SQLError("LIMIT requires a nonnegative integer")
        return Select(table, fields, join, where, order, desc, limit)

    def definition(self):
        name, kind = self.name(), self.name()
        if kind not in ("integer", "real", "text"):
            raise SQLError(f"Unsupported type: {kind}")
        key = self.accept("primary")
        if key:
            self.expect("key")
        return name, kind, key

    def values(self):
        self.expect("(")
        row = self.sequence(self.literal)
        self.expect(")")
        return row

    def assignment(self):
        col = self.name()
        self.expect("=")
        return col, self.literal()

    def statement(self):
        op = self.take()
        if op in ("begin", "rollback", "commit"):
            return (op,)
        if op == "create":
            if self.accept("index"):
                idx = self.name()
                self.expect("on")
                table = self.name()
                self.expect("(")
                col = self.name()
                self.expect(")")
                return "index", idx, table, col
            self.expect("table")
            table = self.name()
            self.expect("(")
            defs = self.sequence(self.definition)
            self.expect(")")
            return "table", table, defs
        if op == "insert":
            self.expect("into")
            table = self.name()
            self.expect("values")
            return op, table, self.sequence(self.values)
        if op in ("update", "delete"):
            if op == "delete":
                self.expect("from")
            table = self.name()
            changes = []
            if op == "update":
                self.expect("set")
                changes = self.sequence(self.assignment)
            return (
                op,
                table,
                changes,
                self.expression() if self.accept("where") else None,
            )
        if op == "explain":
            self.expect("select")
            return op, self.select()
        if op == "select":
            return op, self.select()
        raise SQLError(f"Unknown command: {op}")

    def parse(self):
        result = self.statement()
        self.accept(";")
        if self.current:
            raise SQLError(f"Unexpected token: {self.current}")
        return result
