import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minidb import Database, SQLError

schema = "CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT, cost REAL)"
seed = "INSERT INTO items VALUES (1,'A',3.5),(2,'B',NULL),(3,'A',9)"


class Tests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.run_sql = self.db.execute
        self.run_sql(schema)
        self.run_sql(seed)

    def rows(self, sql):
        return self.run_sql(sql).rows

    def test_strings(self):
        self.run_sql("INSERT INTO items VALUES (4,'O''Brien; --!',-1.5); -- test")
        self.assertEqual(
            self.rows("SELECT label FROM items WHERE cost < 0"), [("O'Brien; --!",)]
        )

    def test_precedence(self):
        self.assertEqual(
            self.rows("select id from items where id=1 or id=2 and cost is not null"),
            [(1,)],
        )
        self.assertEqual(
            self.rows("select id from items where (id=1 or id=2) and cost is null"),
            [(2,)],
        )

    def test_bad_statements(self):
        for sql in [
            "select x from items where id=99",
            "delete from missing",
            "select @ from items",
            "insert into items values (4,5,6)",
            "insert into items values (null,'x',3)",
            "select * from items limit -1",
            "select * from items; delete from items",
            "create table x (id text,id integer)",
            "begin blah",
            "rollback",
            "commit",
            "select * from items where label = 'oops",
        ]:
            with self.subTest(sql=sql), self.assertRaises(SQLError):
                self.run_sql(sql)
        self.assertEqual(len(self.rows("select * from items")), 3)

    def test_statement_atomicity(self):
        with self.assertRaises(SQLError):
            self.run_sql("insert into items values (4,'x',0),(1,'x',1)")
        with self.assertRaises(SQLError):
            self.run_sql("update items set id=1")
        self.assertEqual(self.rows("select id from items"), [(1,), (2,), (3,)])

    def test_reindex(self):
        q = "select id from items where label='A'"
        self.assertEqual(self.rows("explain " + q)[0], ("SCAN items",))
        self.run_sql("create index names on items(label)")
        self.assertEqual(self.rows("explain " + q)[0], ("INDEX LOOKUP items.label",))
        self.run_sql("update items set label='B' where id=1")
        self.assertEqual(self.rows(q), [(3,)])
        self.run_sql("delete from items where id=3")
        self.assertEqual(self.rows(q), [])

    def test_rollback(self):
        self.run_sql("begin")
        self.run_sql("delete from items")
        self.run_sql("create table tmp (id integer)")
        with self.assertRaises(SQLError):
            self.run_sql("begin")
        self.run_sql("rollback")
        self.assertNotIn("tmp", self.db.tables)
        self.assertEqual(len(self.rows("select * from items")), 3)

    def test_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "demo.json"
            db = Database(p)
            db.execute(schema)
            db.execute("begin")
            db.execute(seed)
            self.assertEqual(Database(p).execute("select * from items").rows, [])
            db.execute("commit")
            self.assertEqual(
                Database(p).execute("select * from items").rows,
                self.rows("select * from items"),
            )
            with (
                patch("minidb.engine.os.replace", side_effect=OSError),
                self.assertRaises(OSError),
            ):
                db.execute("delete from items")
            self.assertEqual(len(db.execute("select * from items").rows), 3)
            self.assertEqual(list(Path(folder).iterdir()), [p])

    def test_join(self):
        self.run_sql("create table tags (id integer, tag text)")
        self.run_sql("insert into tags values (1,'x'),(1,'y'),(NULL,'z')")
        q = "select items.id,tag from items join tags on tags.id=items.id"
        self.assertEqual(self.rows(q), [(1, "x"), (1, "y")])
        self.run_sql("create index tag_id on tags(id)")
        self.assertEqual(self.rows(q), [(1, "x"), (1, "y")])
        with self.assertRaises(SQLError):
            self.rows("select id from items join tags on tags.id=items.id")

    def test_differential(self):
        # SQLite is used only as an independent reference in this test.
        ref = sqlite3.connect(":memory:")
        self.addCleanup(ref.close)
        ref.execute(schema)
        ref.execute(seed)
        rng = random.Random(117)
        values = ",".join(
            f"({i},'{rng.choice('ABC')}',{rng.choice(['NULL', 0, -1, 4.5, 12])})"
            for i in range(4, 104)
        )
        for sql in [
            "insert into items values " + values,
            "create index labels on items(label)",
        ]:
            self.run_sql(sql)
            ref.execute(sql)
        for _ in range(100):
            op = rng.choice(["=", "!=", "<", ">=", ">", "<="])
            logic = rng.choice(["and", "or"])
            q = f"select id,cost from items where label='{rng.choice('ABC')}' {logic} cost {op} {rng.randrange(-2, 15)} order by id desc limit {rng.randrange(45)}"
            with self.subTest(sql=q):
                self.assertEqual(self.rows(q), ref.execute(q).fetchall())
