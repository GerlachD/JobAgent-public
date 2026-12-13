"""Pohovory z textu mailu (bez .ics), forma osobně/online a export do kalendáře."""
from datetime import date

from kariera import db, terminy

DELTA = ("Vážený pane Nováku, velmi ráda bych Vám potvrdila termín pohovoru na pozici: Business analytik "
        "Pohovor se bude konat ve čtvrtek, 10. 12. 2026 ve 13:00 hod na adrese Květná 12/3, Praha 8. "
        "Na recepci budovy Motýl hlaste návštěvu do společnosti DELTA NULA. Mobile: +420 600 000 000")


def test_osobni_pohovor_z_textu():
    ev = terminy.z_textu("Pozvánka na pohovor s manažerem", DELTA, dnes=date(2026, 12, 7))
    assert ev["zacatek"] == "2026-12-10T13:00" and ev["konec"] == "2026-12-10T14:00"
    assert ev["misto"] == "Květná 12/3, Praha 8" and ev["forma"] == "osobne" and ev["odkaz"] is None


def test_online_pohovor_z_textu_a_minule_datum():
    ev = terminy.z_textu("Pohovor", "Sejdeme se 9. 12. v 10:30 přes https://teams.microsoft.com/l/meetup/abc",
                         dnes=date(2026, 12, 7))
    assert ev["zacatek"] == "2026-12-09T10:30" and ev["forma"] == "online"
    assert terminy.z_textu("Pohovor", "Děkujeme za pohovor 1. 12. 2026 v 10:00.", dnes=date(2026, 12, 7)) is None


def test_forma_z_pozvanky():
    assert terminy.forma("Google Meet (instructions in description)") == "online"
    assert terminy.forma("Květná 12/3, Praha 8") == "osobne"
    assert terminy.forma(None) is None


def test_ulozeni_a_export_ics():
    c = db.migrate(db.connect(":memory:"))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Delta')")
    c.execute("INSERT INTO osloveni (id, ico, komu, predmet, telo, kolo) VALUES (1, '1', 'a@deltanula.example', 'p', 't', 'k')")
    terminy.z_textu.__defaults__ = (date(2026, 12, 7),)
    try:
        assert terminy.uloz_z_textu(c, None, 1, "Pozvánka na pohovor", DELTA) == 1
        assert terminy.uloz_z_textu(c, None, 1, "Pozvánka na pohovor", DELTA) == 0  # podruhé nic
    finally:
        terminy.z_textu.__defaults__ = (None,)
    t = dict(c.execute("SELECT * FROM terminy").fetchone())
    assert t["forma"] == "osobne" and t["misto"] == "Květná 12/3, Praha 8"
    s = terminy.ics(t, "Delta")
    assert "DTSTART;TZID=Europe/Prague:20261210T130000" in s and "DTEND;TZID=Europe/Prague:20261210T140000" in s
    assert "LOCATION:Květná 12/3\\, Praha 8" in s and "SUMMARY:Delta: Pozvánka na pohovor" in s
    assert "Osobní pohovor" in s and s.endswith("END:VCALENDAR\r\n")


Vltava = ("Vážený pane Nováku, na základě našeho telefonátu Vám s radostí potvrzuji termín konání 2.kola pohovorů na pozici "
       "IT Business Analyst. Setkání proběhne na centrále společnosti v budově Riverside Park na níže uvedené adrese, recepce "
       "se nachází v 7. patře. Kdy: Pondělí, 14. prosince 2026 Čas: 14:00, délka 1 hodina 30 minut "
       "Kde: Lipová 1234/5 180 00, Prague Jak se k nám dostanete: https://track.teamio.com/f/a/x")


def test_pohovor_s_mesicem_slovy_delkou_a_mistem():
    ev = terminy.z_textu("Výběrové řízení na pozici IT Business Analyst", Vltava, dnes=date(2026, 12, 12))
    assert ev["zacatek"] == "2026-12-14T14:00" and ev["konec"] == "2026-12-14T15:30"
    assert ev["misto"] == "Lipová 1234/5 180 00, Prague" and ev["forma"] == "osobne"
    online = terminy.z_textu("Pozvánka", "Kdy: Pátek, 18. prosince 2026 Čas: 11:00, délka 1 hodina Kde: MS Teams Jak se",
                             dnes=date(2026, 12, 12))
    assert online["konec"] == "2026-12-18T12:00" and online["misto"] is None and online["forma"] == "online"


def test_potvrzeni_terminu_bez_pohovoru_v_predmetu_zalozi_termin():
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Vltava Life Insurance')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1', 'a@vltavalife.example', 'BA', 't', 'pohovor', 'k')")
    conn.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, predmet) VALUES (1, '1', 'in', '<b@x>', 'x')")
    o = conn.execute("SELECT * FROM osloveni").fetchone()
    text = Vltava.replace("2026", "2099")
    terminy.z_nove_zpravy(conn, 1, o, "Výběrové řízení na pozici IT Business Analyst", text, "Inbox", "1", run=None)
    assert [tuple(r) for r in conn.execute("SELECT zacatek, forma FROM terminy")] == [("2099-12-14T14:00", "osobne")]
    # Odmítnutí, které zmíní pohovor, termín nezakládá.
    terminy.z_nove_zpravy(conn, 1, o, "Výběrové řízení", "Bohužel jsme se rozhodli pozvat na pohovor 15. 12. 2099 v 10:00 jiné.",
                          "Inbox", "1", run=None)
    assert conn.execute("SELECT count(*) FROM terminy").fetchone()[0] == 1
