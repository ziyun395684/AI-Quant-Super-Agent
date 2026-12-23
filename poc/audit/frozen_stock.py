"""Copy the local synthetic inputs under read locks, never migrate the source DBs."""

import sqlite3
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def frozen_inputs(reviews, *paths):
    output = Path(reviews._database)
    sources = [Path(p) for p in paths]
    for i, source in enumerate(sources):
        if not source.is_file():
            raise FileNotFoundError("frozen source unavailable")
        if any(source.samefile(other) for other in [output, reviews._research, *sources[:i]]):
            raise ValueError("existing separate audit and source databases required")

    with TemporaryDirectory(dir=output.parent) as tmp:
        copies = [Path(tmp) / f"input{i}.sqlite" for i in range(len(sources))]
        with ExitStack() as stack:
            readers = []
            for source in sources:
                db = stack.enter_context(
                    closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True))
                )
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
                db.execute("SELECT count(*) FROM sqlite_master").fetchone()
                readers.append(db)
            for reader, target in zip(readers, copies, strict=True):
                with closing(sqlite3.connect(target)) as clone:
                    reader.backup(clone)
        yield tuple(copies)
