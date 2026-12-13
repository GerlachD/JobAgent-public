from datetime import date
from types import SimpleNamespace

import pytest

from kariera import db, navrhy


class Posta:
    def __init__(self):
        self.odeslano = []

    def __call__(self, args, input=None, **kw):
        self.odeslano.append(input)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


def priprav():
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Firma')")
    conn.commit()
    return conn, navrhy.vytvor(conn, "1", "hr@firma.cz", "Předmět", "Text", kolo="k1")


def test_bez_testu_nejde_schvalit():
    conn, n = priprav()
    with pytest.raises(navrhy.Chyba):
        navrhy.schval(conn, n)


def test_neschvaleny_nejde_odeslat():
    conn, n = priprav()
    with pytest.raises(navrhy.Chyba):
        navrhy.odesli(conn, n, run=Posta(), cv=None)


def test_test_schvaleni_odeslani():
    conn, n = priprav()
    posta = Posta()
    navrhy.posli_test(conn, n, run=posta, cv=None)
    assert b"tester@example.com" in posta.odeslano[0]
    navrhy.schval(conn, n)
    o = navrhy.odesli(conn, n, run=posta, cv=None, dnes=date(2026, 11, 20))
    r = conn.execute("SELECT * FROM osloveni WHERE id = ?", (o,)).fetchone()
    assert r["stav"] == "odeslano" and r["follow_up"] == "2026-11-27" and r["message_id"]
    assert b"hr@firma.cz" in posta.odeslano[1]
    assert navrhy.nacti(conn, n)["stav"] == "odeslano"


def test_uprava_vraci_do_revize():
    conn, n = priprav()
    navrhy.posli_test(conn, n, run=Posta(), cv=None)
    navrhy.schval(conn, n)
    navrhy.uprav(conn, n, telo="Nový text")
    r = navrhy.nacti(conn, n)
    assert r["stav"] == "k_revizi" and r["telo"] == "Nový text"
