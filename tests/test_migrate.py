import sqlite3

import pytest

from kariera import db


def sloupce(conn, tabulka):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({tabulka})")}


def test_migrate_pridava_sloupce_a_tabulky():
    conn = db.migrate(db.connect(":memory:"))
    assert {"fit", "vyber", "kontakt_osoba", "formular_url"} <= sloupce(conn, "firmy")
    assert {"kanal", "message_id"} <= sloupce(conn, "osloveni")
    assert {"smer", "navrh_stavu", "potvrzeno"} <= sloupce(conn, "zpravy")
    assert {"autor", "stav"} <= sloupce(conn, "navrhy")


def test_migrate_dvakrat_a_nad_starou_db(tmp_path):
    path = tmp_path / "k.db"
    conn = db.init(db.connect(path))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'A')")
    conn.commit()
    db.migrate(db.connect(path))
    conn = db.migrate(db.connect(path))
    assert conn.execute("SELECT count(*) FROM firmy").fetchone()[0] == 1


def test_stav_navrhu_je_hlidany():
    conn = db.migrate(db.connect(":memory:"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO navrhy (komu, predmet, telo, stav) VALUES ('a', 'b', 'c', 'poslano')")
