"""Line-oriented shell. One SQL statement per line."""

import argparse
import sys

from . import Database, SQLError
from .parser import tokenize


def display(result):
    if not result.columns:
        print(result.message)
        return
    lines = [result.columns] + [
        ["NULL" if v is None else str(v) for v in row] for row in result.rows
    ]
    widths = [max(map(len, col)) for col in zip(*lines)]
    for i, line in enumerate(lines):
        print(
            " | ".join(
                value.ljust(width) for value, width in zip(line, widths)
            ).rstrip()
        )
        if i == 0:
            print("-+-".join("-" * width for width in widths))
    print(f"{len(result.rows)} row(s)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", help="JSON file (default: in memory)")
    parser.add_argument("-f", "--file", type=argparse.FileType("r", encoding="utf8"))
    args = parser.parse_args()
    db = Database(args.database)
    stream = args.file or sys.stdin
    interactive = stream.isatty()
    if interactive:
        print("MiniDB | .tables lists tables | .quit exits")
    while True:
        if interactive:
            print("sql> ", end="", flush=True)
        line = stream.readline()
        if not line or line.strip() == ".quit":
            break
        if line.strip() == ".tables":
            print(" ".join(sorted(db.tables)))
            continue
        try:
            if next(tokenize(line), None) is not None:
                display(db.execute(line))
        except (SQLError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            if not interactive:
                return 1
    if db.snapshot is not None:
        print("Uncommitted changes discarded", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
