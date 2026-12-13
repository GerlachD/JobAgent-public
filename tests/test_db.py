import sqlite3

import pytest

from kariera import db


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_init_creates_tables():
    conn = db.init(db.connect(":memory:"))
    assert {"firmy", "inzeraty", "hodnoceni", "osloveni", "udalosti"} <= tables(conn)


def test_init_is_idempotent(tmp_path):
    path = tmp_path / "k.db"
    conn = db.init(db.connect(path))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'A')")
    conn.commit()
    db.init(db.connect(path))
    assert db.connect(path).execute("SELECT count(*) FROM firmy").fetchone()[0] == 1


def test_stav_is_checked():
    conn = db.init(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'A')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1','a','b','c','spatne','k')")


def test_foreign_keys_on():
    conn = db.init(db.connect(":memory:"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, kolo) VALUES ('neni','a','b','c','k')")
