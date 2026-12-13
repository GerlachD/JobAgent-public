from kariera import db, terminy, zadani

ICS = """BEGIN:VCALENDAR\r
METHOD:REQUEST\r
BEGIN:VEVENT\r
DTSTART;TZID=Europe/London:20261118T160000\r
DTEND;TZID=Europe/London:20261118T163000\r
SUMMARY:Jan / Tomáš Intro\r
DESCRIPTION:Join with Google Meet https://meet.google.com/abc-defg-hij\r
 ?hs=224\r
END:VEVENT\r
END:VCALENDAR\r
"""

MAIL = ("From: tomas@pixelfarm.example\r\nSubject: Invitation\r\nMIME-Version: 1.0\r\n"
        "Content-Type: multipart/mixed; boundary=X\r\n\r\n--X\r\nContent-Type: text/plain\r\n\r\nPozvanka\r\n"
        "--X\r\nContent-Type: text/calendar; method=REQUEST; charset=utf-8\r\n\r\n" + ICS + "--X--\r\n").encode()


def databaze():
    c = db.migrate(db.connect(":memory:"))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Pixelfarm')")
    c.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1', 'f@pixelfarm.example', 'PM', 't', 'jednani', 'k')")
    c.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, predmet, datum) VALUES (1, '1', 'in', '<m>', 'Zadani', '2026-10-29T12:00:00Z')")
    return c


def test_ics_prevede_cas_do_prahy_a_najde_odkaz():
    ev = terminy.udalosti_ics(ICS)[0]
    assert ev["zacatek"] == "2026-11-18T17:00" and ev["konec"] == "2026-11-18T17:30"
    assert ev["odkaz"] == "https://meet.google.com/abc-defg-hij?hs=224" and not ev["zruseno"]


def test_pozvanka_zalozi_termin_a_kolo_jen_jednou():
    c = databaze()
    assert terminy.uloz_pozvanky(c, 1, 1, MAIL) == 1
    assert terminy.uloz_pozvanky(c, 1, 1, MAIL) == 0
    assert c.execute("SELECT kolo_pohovoru FROM osloveni").fetchone()[0] == 1
    k = terminy.kalendar(c, "2026-11-01", "2026-11-30")
    assert [(r["typ"], r["firma"]) for r in k] == [("pohovor", "Pixelfarm")]


def test_zadani_ulozi_souhrn_navrh_a_termin(monkeypatch):
    c = databaze()
    c.execute("INSERT INTO zadani (osloveni_id, zprava_id, text) VALUES (1, 1, 'Vytvořte multiagentní aplikaci do 17:00.')")
    odpoved = '{"souhrn": "Chtějí aplikaci.", "pozadavky": ["README"], "termin": "2026-10-29T17:00", "navrh": ["Pipeline 3 agentů"], "otazky": []}'
    zadani.zpracuj(c, 1, chat=lambda prompt: odpoved)
    z = c.execute("SELECT * FROM zadani").fetchone()
    assert z["stav"] == "hotovo" and "README" in z["souhrn"] and z["navrh"] == "• Pipeline 3 agentů"
    assert c.execute("SELECT typ, zacatek FROM terminy").fetchone()[:] == ("ukol", "2026-10-29T17:00")


def test_zadani_chyba_modelu_se_ulozi():
    c = databaze()
    c.execute("INSERT INTO zadani (osloveni_id, zprava_id, text) VALUES (1, 1, 'x')")
    zadani.zpracuj(c, 1, chat=lambda prompt: "nevím")
    assert c.execute("SELECT stav FROM zadani").fetchone()[0] == "chyba"


def test_termin_zadani_bere_domluveny_pohovor():
    c = databaze()
    c.execute("INSERT INTO terminy (osloveni_id, typ, nazev, zacatek) VALUES (1, 'pohovor', 'Prezentace', '2026-11-05T15:00')")
    z = {"osloveni_id": 1, "datum": "2026-10-30T12:00:00Z"}
    assert zadani.over_termin(c, z, "Připravte prezentaci na schůzku ve čtvrtek.", "2026-10-31T14:00") == "2026-11-05T15:00"
    assert zadani.over_termin(c, z, "Odevzdejte ve čtvrtek.", "2026-10-31T14:00") == "2026-11-05T14:00"
