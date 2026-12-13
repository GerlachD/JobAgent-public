import json

import pytest

from kariera import copywriter, davka, db, llm, nastaveni, navrhy, notifikace, profil, ulohy


def kandidat(ico, firma, pozice, url):
    return {"firma": firma, "ico": ico, "obchodni_jmeno": firma, "nace": "62", "velikost": "250+", "software": True,
            "pozice": pozice, "url_nabidek": [url]}


@pytest.fixture
def svet(tmp_path):
    conn = db.migrate(db.connect(":memory:"))
    # Už oslovená firma a firma ohodnocená v minulé vlně se do dávky nedostanou.
    conn.execute("INSERT INTO firmy (ico, nazev, fit) VALUES ('9', 'Stará', 80), ('8', 'Oslovená', NULL)")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('8', 'a@b.cz', 'p', 't', 'odeslano', 'k')")
    sber = tmp_path / "sber"
    sber.mkdir()
    k = [kandidat("1", "Banka a.s.", ["IT analytik"], "https://www.jobs.cz/rpd/1"), kandidat("2", "Pekárna s.r.o.", ["Pekař"], "https://www.jobs.cz/rpd/2"),
         kandidat("3", "Obzor Media, a.s.", ["Product manager"], "https://www.jobs.cz/rpd/3"), kandidat("4", "Pojišťovna", ["Projektový manažer"], "https://www.jobs.cz/rpd/4"),
         kandidat("9", "Stará", ["IT"], "https://www.jobs.cz/rpd/9"), kandidat("8", "Oslovená", ["IT"], "https://www.jobs.cz/rpd/8")]
    (sber / "kandidati_v3.jsonl").write_text("\n".join(json.dumps(x) for x in k))
    (sber / "inzeraty.jsonl").write_text("\n".join(json.dumps({"url": x["url_nabidek"][0], "firma": x["firma"],
                                                                "pozice": x["pozice"][0]}) for x in k))
    prof = tmp_path / "profil"
    profil.uloz("profil", "Senior IT analytik a projektový manažer", prof)
    nastaveni.uloz({"hledani": {"vyloucene_firmy": ["asseco", "obzor"]}})
    return conn, sber, prof, tmp_path


def test_cela_davka_od_sberu_po_zpravu(svet, monkeypatch):
    conn, sber, prof, tmp = svet
    zpravy = []
    monkeypatch.setattr(notifikace, "posli", zpravy.append)
    did, uid = davka.spust_sber(conn, prah=75)
    slozka = davka.slozka_davky({"id": did})
    assert json.loads((slozka / "hledani.json").read_text())["vyloucene_firmy"] == ["asseco", "obzor"]
    prikazy = json.loads(conn.execute("SELECT prikazy FROM ulohy WHERE id = ?", (uid,)).fetchone()[0])
    assert [p[1].rsplit("/", 1)[1] for p in prikazy] == ["portaly.py", "firmy.py"] and prikazy[0][2] == str(slozka)
    for soubor in ("kandidati_v3.jsonl", "inzeraty.jsonl"):  # výsledek sběru
        (slozka / soubor).write_text((sber / soubor).read_text())
    prompty = []
    def chat(prompt, max_tokens=0):
        prompty.append(prompt)
        return "IČO 1: 88\n4: 60"
    kw = dict(chat=chat, slozka_profilu=prof)
    assert davka.postup(conn, **kw) == {did: "sber"}

    conn.execute("UPDATE ulohy SET stav = 'hotovo' WHERE id = ?", (uid,))
    assert davka.postup(conn, **kw) == {did: "kontakty"}
    v_davce = {r[0] for r in conn.execute("SELECT ico FROM davka_firmy")}
    assert v_davce == {"1", "4"}  # Obzor vyloučen, stará a oslovená firma rozhodnuté, pekař vypadl při čištění
    assert not conn.execute("SELECT 1 FROM firmy WHERE ico = '2'").fetchone()
    fit = dict(conn.execute("SELECT ico, fit FROM firmy WHERE ico IN ('1', '4')").fetchall())
    assert fit == {"1": 88, "4": 60}
    assert len(prompty) == 1 and "Pekárna" not in prompty[0]

    # Úloha kontakty dohledá e-mail jen pro firmu nad prahem.
    kj = conn.execute("SELECT kontakty_job FROM davky").fetchone()[0]
    assert json.loads(conn.execute("SELECT prikazy FROM ulohy WHERE id = ?", (kj,)).fetchone()[0])[0][1].endswith("kontakty.py")
    vybrane = json.loads((slozka / "vybrane.json").read_text())
    assert [f["ico"] for f in vybrane] == ["1"]
    (slozka / "kontakty.json").write_text(json.dumps([{"ico": "1", "inzeraty": [
        {"emaily": ["info@banka.cz", "kariera@banka.cz", "x@jobs.cz"], "kontakt": "Jana Nováková", "odkaz_reakce": ""}]}]))
    conn.execute("UPDATE ulohy SET stav = 'hotovo' WHERE id = ?", (kj,))
    assert davka.postup(conn, **kw) == {did: "navrhy"}
    assert conn.execute("SELECT emaily, kontakt_osoba FROM firmy WHERE ico = '1'").fetchone()[:] == ("kariera@banka.cz", "Jana Nováková")
    u = conn.execute("SELECT * FROM copy_ukoly").fetchall()
    assert [(x["ico"], x["druh"], x["davka_id"]) for x in u] == [("1", "osloveni", did)]
    assert "88 %" in u[0]["pokyn"]

    # Copywriter návrh napíše a přijde upozornění.
    copywriter.synchronizuj(conn, chat=lambda p, max_tokens=0: "Předmět: Analytik pro banku\n\nDobrý den,\n" + "slovo " * 40,
                            slozka_profilu=prof)
    assert davka.postup(conn, **kw) == {did: "hotovo"}
    assert len(zpravy) == 1 and "připravil 1 návrhů" in zpravy[0]
    assert davka.postup(conn, **kw) == {}  # hotová dávka se už nehýbe


def test_neuspesny_sber_ukonci_davku(svet):
    conn, sber, prof, tmp = svet
    did, uid = davka.spust_sber(conn)
    assert conn.execute("SELECT prah FROM davky").fetchone()[0] == 75  # práh z Nastavení
    ulohy.zrus(conn, uid)
    assert davka.postup(conn) == {did: "chyba"}
    assert "zruseno" in conn.execute("SELECT poznamka FROM davky").fetchone()[0]


def test_vlastni_pozice_a_vyloucene_firmy(svet):
    conn, sber, prof, tmp = svet
    nastaveni.uloz({"hledani": {"pozice_ano": ["pekař"], "vyloucene_firmy": []}})
    C = davka.cisteni()
    assert C.RELEVANTNI.search("Pekař") and not C.RELEVANTNI.search("IT analytik")
    assert davka.obor().search("pekař") and not davka.vyloucena("Obzor Media, a.s.")


def test_busy_model_nechá_hodnoceni_na_příště(svet):
    conn, sber, prof, tmp = svet
    d = {"id": davka.zaloz(conn, "s", 75), "prah": 75}
    davka.importuj(conn, d, sber)
    def busy(prompt, max_tokens=0):
        raise llm.Busy("zámek")
    davka.ohodnot(conn, d, chat=busy, slozka_profilu=prof)
    assert conn.execute("SELECT fit FROM firmy WHERE ico = '1'").fetchone()[0] is None


def test_vyber_emailu():
    assert davka.vyber_email(["info@a.cz", "petr@a.cz"]) == "petr@a.cz"
    assert davka.vyber_email(["petr@a.cz", "hr@a.cz"]) == "hr@a.cz"
    assert davka.vyber_email(["x@teamio.com"]) is None


class Posta:
    def __init__(self):
        self.n = 0

    def __call__(self, cmd, input=None, capture_output=True, timeout=0):
        self.n += 1
        return type("R", (), {"returncode": 0, "stderr": b""})()


def test_hromadne_odeslani(tmp_path):
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'A'), ('2', 'B')")
    a = navrhy.vytvor(conn, "1", "hr@a.cz", "P", "Dobrý den")
    b = navrhy.vytvor(conn, "2", "", "P", "Dobrý den")
    posta = Posta()
    # Bez testu v kole se neodešle nic.
    r = navrhy.hromadne(conn, [a], "odeslat", run=posta, cv=None, pauza=0)
    assert not r[0]["ok"] and posta.n == 0
    r = navrhy.hromadne(conn, [a, b], "test", run=posta, cv=None, pauza=0)
    assert all(x["ok"] for x in r) and posta.n == 2
    r = navrhy.hromadne(conn, [a, b, a], "odeslat", run=posta, cv=None, pauza=0)
    assert [x["ok"] for x in r] == [True, False] and "adresát" in r[1]["chyba"]
    assert conn.execute("SELECT stav FROM navrhy WHERE id = ?", (a,)).fetchone()[0] == "odeslano"
    assert conn.execute("SELECT count(*) FROM osloveni").fetchone()[0] == 1


def test_novy_sber_ze_vsech_portalu(tmp_path):
    conn = db.migrate(db.connect(":memory:"))
    sber = tmp_path / "sber"
    sber.mkdir()
    k = [{"firma": "Deepforma", "ico": "", "zdroje": ["startupjobs"], "pozice": ["Senior Business a IT Consultant"],
          "url_nabidek": ["https://www.startupjobs.cz/nabidka/1/x"], "web": "https://deepforma.example", "email": "kariera@deepforma.example"},
         {"firma": "Softwarovka a.s.", "ico": "123", "obchodni_jmeno": "Softwarovka a.s.", "nace": "6210", "velikost": "250+",
          "software": True, "zdroje": ["ARES obor"], "pozice": [], "url_nabidek": []}]
    (sber / "kandidati.jsonl").write_text("\n".join(json.dumps(x) for x in k))
    (sber / "inzeraty.jsonl").write_text(json.dumps({"portal": "startupjobs", "firma": "Deepforma", "url": "https://www.startupjobs.cz/nabidka/1/x",
                                                     "pozice": "Senior Business a IT Consultant", "klicove_slovo": None}))
    d = {"id": davka.zaloz(conn, "s", 75, slozka=sber), "prah": 75}
    assert davka.importuj(conn, d, sber) == 2
    f = conn.execute("SELECT * FROM firmy WHERE ico = 'portal:deepforma'").fetchone()
    assert f["emaily"] == "kariera@deepforma.example" and f["web"] == "https://deepforma.example" and "startupjobs" in f["zdroj"]
    assert conn.execute("SELECT portal, ico FROM inzeraty").fetchone()[:] == ("startupjobs", "portal:deepforma")
    prompty = []
    def chat(prompt, max_tokens=0):
        prompty.append(prompt)
        return "portal:deepforma: 85\n123: 80"
    prof = tmp_path / "profil"
    profil.uloz("profil", "Analytik", prof)
    davka.ohodnot(conn, d, chat=chat, slozka_profilu=prof)
    assert "teď nic neinzeruje" in prompty[0]  # firma z rejstříku jde k modelu i bez inzerátu
    assert dict(conn.execute("SELECT ico, fit FROM firmy").fetchall()) == {"portal:deepforma": 85, "123": 80}
    davka.zadej_navrhy(conn, d, slozka_profilu=prof)
    pokyny = dict(conn.execute("SELECT ico, pokyn FROM copy_ukoly").fetchall())
    assert "spontánní" in pokyny["123"] and "inzerát" in pokyny["portal:deepforma"]


def test_dve_davky_nezdvoji_navrh(svet):
    conn, sber, prof, tmp = svet
    d1 = {"id": davka.zaloz(conn, "a", 75), "prah": 75}
    d2 = {"id": davka.zaloz(conn, "b", 75), "prah": 75}
    assert davka.importuj(conn, d1, sber) == 2  # pekař vypadl při čištění
    assert davka.importuj(conn, d2, sber) == 0  # firmy už jsou v rozběhnuté dávce 1
    conn.execute("INSERT INTO davka_firmy (davka_id, ico) VALUES (?, '1')", (d2["id"],))
    conn.execute("UPDATE firmy SET fit = 90 WHERE ico = '1'")
    davka.zadej_navrhy(conn, d1, slozka_profilu=prof)
    davka.zadej_navrhy(conn, d2, slozka_profilu=prof)
    assert conn.execute("SELECT count(*) FROM copy_ukoly WHERE ico = '1'").fetchone()[0] == 1


def test_vyber_emailu_podle_firmy():
    assert davka.vyber_email(["dpo@bankaxpoj.example", "podatelna@vzp.cz"]) is None  # GDPR a podatelna ne
    assert davka.domena_sedi("https://www.pojistix.example/", "POJISTIX, a. s.")
    assert davka.domena_sedi("orbi.cz", "Orbita pojišťovna, a.s., Nordic Insurance Group")
    assert davka.domena_sedi("vzp.cz", "VŠEOBECNÁ ZDRAVOTNÍ POJIŠŤOVNA ČESKÉ REPUBLIKY")
    assert not davka.domena_sedi("https://firmindex.cz/", "Polivka, Procházka & Partner s.r.o.")
    assert davka.vyber_email(["info@firmindex.cz"], "Polivka, Procházka & Partner s.r.o.", "https://firmindex.cz/") is None
    assert davka.vyber_email(["novotna@bankax.example", "hr@energox.example"], "Moderní odbory v Bankax", "https://odborovyweb.example/") == "novotna@bankax.example"
    assert davka.vyber_email(["petr.dvorak@pojistix.example", "info@pojistix.example"], "POJISTIX, a. s.", "https://www.pojistix.example/") == "petr.dvorak@pojistix.example"


def test_nacti_kontakty_z_webu_a_doplneni_navrhu(tmp_path):
    conn = db.migrate(db.connect(tmp_path / "k.db"))
    conn.execute("INSERT INTO firmy (ico, nazev, fit) VALUES ('9', 'POJISTIX, a. s.', 90)")
    conn.execute("INSERT INTO navrhy (ico, komu, predmet, telo) VALUES ('9', '', 'P', 'T')")
    d = {"id": davka.zaloz(conn, "s", 75), "prah": 75}
    (tmp_path / f"davka-{d['id']}").mkdir()
    (tmp_path / f"davka-{d['id']}" / "kontakty.json").write_text(json.dumps([{"ico": "9", "nazev": "POJISTIX, a. s.",
        "web": "https://www.pojistix.example/", "web_emaily": ["dpo@pojistix.example", "kariera@pojistix.example"],
        "inzeraty": [{"emaily": ["jan.novak@jobs.cz"], "kontakt": "", "odkaz_reakce": ""}]}]))
    assert davka.nacti_kontakty(conn, d, tmp_path / f"davka-{d['id']}") == 1
    assert conn.execute("SELECT emaily, web FROM firmy").fetchone()[:] == ("kariera@pojistix.example", "https://www.pojistix.example/")
    assert davka.dopln_adresy(conn) == 1
    assert conn.execute("SELECT komu FROM navrhy").fetchone()[0] == "kariera@pojistix.example"


def test_domena_neprijme_podobnou():
    assert davka.vyber_email(["info@pvzp.cz"], "VŠEOBECNÁ ZDRAVOTNÍ POJIŠŤOVNA", "https://www.vzp.cz/") is None
    assert not davka.domena_sedi("https://www.integracentrum.cz/", "IntegrIQ s.r.o.")


def test_hromadne_zahozeni(tmp_path):
    conn = db.migrate(db.connect(tmp_path / "k.db"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'A')")
    conn.executemany("INSERT INTO navrhy (ico, komu, predmet, telo) VALUES ('1', '', 'P', 'T')", [()] * 2)
    v = navrhy.hromadne(conn, [1, 2, 2], "zahodit")
    assert [x["ok"] for x in v] == [True, True]
    assert {r[0] for r in conn.execute("SELECT stav FROM navrhy")} == {"zahozeno"}


def test_pregenerovani_nahradi_starou_verzi(tmp_path):
    conn = db.migrate(db.connect(tmp_path / "k.db"))
    prof = tmp_path / "prof"
    prof.mkdir()
    profil.uloz("profil", "Analytik", prof)
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Banka')")
    stary = navrhy.vytvor(conn, "1", "hr@banka.cz", "Stará", "text", autor="agent")
    copywriter.zadej(conn, "osloveni", "1", pokyn="znovu", slozka_profilu=prof, nahrazuje=stary)
    copywriter.synchronizuj(conn, chat=lambda p, max_tokens=0: "Předmět: Nová\n\nDobrý den,\n" + "slovo " * 40, slozka_profilu=prof)
    r = {x["predmet"]: x for x in conn.execute("SELECT * FROM navrhy")}
    assert r["Stará"]["stav"] == "zahozeno" and r["Nová"]["stav"] == "k_revizi" and r["Nová"]["komu"] == "hr@banka.cz"
