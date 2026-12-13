from types import SimpleNamespace

import pytest

from kariera import copywriter, db, llm, navrhy, profil

DLOUHY = " ".join(["slovo"] * 30)


class Model:
    """Fake model: returns the given answers in turn and keeps the prompts."""
    def __init__(self, *odpovedi):
        self.odpovedi, self.prompty = list(odpovedi), []

    def __call__(self, prompt, max_tokens=0):
        self.prompty.append(prompt)
        o = self.odpovedi.pop(0) if self.odpovedi else f"Předmět: Analytik\n\nDobrý den,\n\n{DLOUHY}"
        if isinstance(o, Exception):
            raise o
        return o


@pytest.fixture
def prostredi(tmp_path):
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev, emaily, fit) VALUES ('1', 'Firma', 'hr@firma.cz, jiny@firma.cz', 80)")
    conn.execute("INSERT INTO inzeraty (url, ico, firma_text, pozice) VALUES ('u1', '1', 'Firma', 'Business analytik')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, odeslano, kolo, message_id)"
                 " VALUES ('1', 'hr@firma.cz', 'Spolupráce', 'Dobrý den, první mail', 'odeslano', '2026-11-18', 'k', '<prvni@x>')")
    conn.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, od, predmet, datum, uryvek)"
                 " VALUES (1, '1', 'in', '<odp@x>', 'lenka@firma.cz', 'Re: Spolupráce', '2026-11-20', 'Máte čas ve čtvrtek?')")
    conn.commit()
    prof = tmp_path / "profil"
    profil.uloz("profil", "Senior analytik", prof)
    profil.uloz("cv", "Zkušenosti: banky", prof)
    return conn, prof, Model()


def test_zadej_jen_zaradi_a_synchronizace_napise(prostredi):
    conn, prof, model = prostredi
    uid = copywriter.zadej(conn, "osloveni", ico="1", pokyn="zmiň AI", slozka_profilu=prof)
    assert conn.execute("SELECT stav FROM copy_ukoly").fetchone()[0] == "ceka"
    assert copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof) == 1
    p = model.prompty[0]
    assert "Business analytik" in p and "zmiň AI" in p and "Zkušenosti: banky" in p and "Senior analytik" in p
    assert "Jana Novakova" in p and "česky" in p and "první oslovení" in p.lower()
    assert conn.execute("SELECT stav, navrh_id FROM copy_ukoly WHERE id = ?", (uid,)).fetchone()[:] == ("hotovo", 1)


def test_odpoved_bez_zpravy_a_bez_profilu(prostredi, tmp_path):
    conn, prof, _ = prostredi
    with pytest.raises(copywriter.Chyba):
        copywriter.zadej(conn, "follow_up", ico="1", slozka_profilu=prof)
    with pytest.raises(copywriter.Chyba):
        copywriter.zadej(conn, "osloveni", ico="1", slozka_profilu=tmp_path / "prazdny")


def test_hotovy_navrh_v_leadu(prostredi):
    conn, prof, _ = prostredi
    copywriter.zadej(conn, "odpoved", osloveni_id=1, slozka_profilu=prof)
    model = Model(f"Předmět: Termín\n\nDobrý den, čtvrtek mi vyhovuje. {DLOUHY}")
    assert copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof) == 1
    assert "Máte čas ve čtvrtek" in model.prompty[0]
    n = conn.execute("SELECT * FROM navrhy").fetchone()
    assert n["komu"] == "lenka@firma.cz" and n["predmet"] == "Re: Spolupráce"
    assert n["druh"] == "odpoved" and n["osloveni_id"] == 1 and n["in_reply_to"] == "<odp@x>"
    assert n["telo"].endswith(copywriter.podpis()) and n["autor"] == "agent"


def test_chybny_vystup_a_obsazeny_model(prostredi):
    conn, prof, _ = prostredi
    copywriter.zadej(conn, "osloveni", ico="1", slozka_profilu=prof)
    copywriter.synchronizuj(conn, chat=Model("bez hlavičky"), slozka_profilu=prof)
    assert conn.execute("SELECT stav, chyba FROM copy_ukoly").fetchone()[:] == ("chyba", "model nevrátil řádek Předmět:")
    copywriter.zadej(conn, "osloveni", ico="1", slozka_profilu=prof)
    copywriter.synchronizuj(conn, chat=Model(llm.Busy("zámek")), slozka_profilu=prof)
    assert conn.execute("SELECT stav, chyba FROM copy_ukoly WHERE id = 2").fetchone()[:] == ("ceka", None)  # zkusí se příště
    copywriter.synchronizuj(conn, chat=Model(llm.NeniNastaveno("chybí model pro copywriter")), slozka_profilu=prof)
    assert conn.execute("SELECT stav, chyba FROM copy_ukoly WHERE id = 2").fetchone()[:] == ("ceka", "chybí model pro copywriter")


def test_prvni_osloveni_bere_mail_firmy(prostredi):
    conn, prof, model = prostredi
    copywriter.zadej(conn, "osloveni", ico="1", slozka_profilu=prof)
    copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof)
    n = conn.execute("SELECT komu, predmet, druh, osloveni_id FROM navrhy").fetchone()
    assert tuple(n) == ("hr@firma.cz", "Analytik", "osloveni", None)


class Posta:
    def __init__(self):
        self.odeslano = []

    def __call__(self, args, input=None, **kw):
        self.odeslano.append(input)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


def test_follow_up_odejde_do_leadu_s_navaznosti(prostredi):
    conn, prof, _ = prostredi
    copywriter.zadej(conn, "follow_up", osloveni_id=1, slozka_profilu=prof)
    copywriter.synchronizuj(conn, chat=Model(f"Předmět: x\n\nPřipomínám se. {DLOUHY}"), slozka_profilu=prof)
    nid = conn.execute("SELECT id FROM navrhy").fetchone()[0]
    conn.execute("UPDATE navrhy SET stav = 'schvaleno' WHERE id = ?", (nid,))
    posta = Posta()
    assert navrhy.odesli(conn, nid, run=posta) == 1
    mail = posta.odeslano[0].decode()
    assert "In-Reply-To: <prvni@x>" in mail and "application/pdf" not in mail
    assert conn.execute("SELECT count(*) FROM osloveni").fetchone()[0] == 1
    assert conn.execute("SELECT smer FROM zpravy ORDER BY id DESC").fetchone()[0] == "out"
    assert conn.execute("SELECT typ FROM udalosti").fetchone()[0] == "follow_up"


def test_nahrani_cv(tmp_path):
    with pytest.raises(profil.Chyba):
        profil.nahraj_cv(b"neni pdf", "cv.pdf", tmp_path)
    from pypdf import PdfWriter
    import io
    w = PdfWriter()
    w.add_blank_page(100, 100)
    buf = io.BytesIO()
    w.write(buf)
    st = profil.nahraj_cv(buf.getvalue(), "../Můj CV.pdf", tmp_path)
    assert st["cv_soubor"] == "Můj CV.pdf" and profil.aktualni_cv(tmp_path).name == "Můj CV.pdf"


def test_web_profil_a_zadani(tmp_path):
    from fastapi.testclient import TestClient
    from kariera import web
    path = tmp_path / "k.db"
    c = db.migrate(db.connect(path))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Firma')")
    c.commit()
    k = TestClient(web.vytvor_app(path, token="t", profil_dir=tmp_path / "p"))
    H = {"Authorization": "Bearer t"}
    assert k.post("/api/copywriter", headers=H, json={"druh": "osloveni", "ico": "1"}).status_code == 400  # bez profilu
    assert k.put("/api/profil", headers=H, json={"profil": "Analytik"}).json()["profil"] == "Analytik\n"
    assert k.post("/api/profil/cv?jmeno=x.pdf", headers=H, content=b"nic").status_code == 400
    assert k.post("/api/copywriter", headers=H, json={"druh": "osloveni", "ico": "1"}).json()["ok"]
    assert k.get("/api/copywriter", headers=H).json()[0]["stav"] == "ceka"
    assert k.get("/api/navrhy", headers=H).status_code == 200


def test_vystup_modelu_a_uprava_textu():
    assert copywriter.precti_vystup(f"Tady je mail:\n\nPředmět: Analytik – banky\n\ns velkým zájmem {DLOUHY}") == (
        "Analytik, banky", f"Dobrý den,\n\nS velkým zájmem {DLOUHY}")
    assert copywriter.uprav_text("Analytik – banky", "s velkým zájmem píšu — opravdu.\n\nPočet slov: 131") == (
        "Analytik, banky", "Dobrý den,\n\nS velkým zájmem píšu, opravdu.")
    with pytest.raises(copywriter.Chyba, match="krátký"):
        copywriter.precti_vystup("Předmět: x\n\nDobrý den, krátce.")
    with pytest.raises(copywriter.Chyba, match=r"\[Jméno společnosti\]"):
        copywriter.precti_vystup(f"Předmět: x\n\nDobrý den, ve společnosti [Jméno společnosti] {DLOUHY}")


def test_pravidlo_tri_mailu(prostredi):
    conn, prof, model = prostredi
    conn.execute("UPDATE osloveni SET follow_up = '2026-11-25'")
    conn.execute("DELETE FROM zpravy")  # firma zatím neodpověděla
    conn.commit()
    assert copywriter.ke_sekvenci(conn, "2026-11-24") == []
    [uid] = copywriter.auto_navrhy(conn, "2026-11-25", slozka_profilu=prof)
    assert conn.execute("SELECT druh, auto FROM copy_ukoly WHERE id = ?", (uid,)).fetchone()[:] == ("follow_up", 1)
    assert copywriter.auto_navrhy(conn, "2026-11-25", slozka_profilu=prof) == []  # už zadáno
    copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof)
    nid = conn.execute("SELECT id FROM navrhy").fetchone()[0]
    conn.execute("UPDATE navrhy SET stav = 'schvaleno' WHERE id = ?", (nid,))
    from datetime import date
    navrhy.odesli(conn, nid, run=Posta(), dnes=date(2026, 11, 25))
    o = conn.execute("SELECT sekvence, follow_up, stav FROM osloveni").fetchone()
    assert tuple(o) == (2, "2026-12-02", "odeslano")
    [(_, druh)] = copywriter.ke_sekvenci(conn, "2026-12-02")
    assert druh == "rozlouceni"
    copywriter.auto_navrhy(conn, "2026-12-02", slozka_profilu=prof)
    copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof)
    nid = conn.execute("SELECT id FROM navrhy WHERE druh = 'rozlouceni'").fetchone()[0]
    conn.execute("UPDATE navrhy SET stav = 'schvaleno' WHERE id = ?", (nid,))
    navrhy.odesli(conn, nid, run=Posta(), dnes=date(2026, 12, 2))
    assert tuple(conn.execute("SELECT sekvence, follow_up, stav FROM osloveni").fetchone()) == (3, None, "bez_odpovedi")
    assert copywriter.ke_sekvenci(conn, "2026-12-31") == []


def test_rozestup_sekvence_z_nastaveni(prostredi):
    from datetime import date
    from kariera import nastaveni
    conn, prof, model = prostredi
    nastaveni.uloz({"osloveni": {"rozestup_dni": 10}})
    nid = navrhy.vytvor(conn, "1", "hr@firma.cz", "P", "Dobrý den")
    conn.execute("UPDATE navrhy SET stav = 'schvaleno' WHERE id = ?", (nid,))
    oid = navrhy.odesli(conn, nid, run=Posta(), dnes=date(2026, 11, 25))
    assert conn.execute("SELECT follow_up FROM osloveni WHERE id = ?", (oid,)).fetchone()[0] == "2026-12-05"


def test_odpoved_firmy_zastavi_sekvenci(prostredi):
    conn, prof, ws = prostredi
    conn.execute("UPDATE osloveni SET follow_up = '2026-11-25'")
    conn.commit()  # v prostředí už je odpověď „Máte čas ve čtvrtek?“ z 20. 11.
    assert copywriter.ke_sekvenci(conn, "2026-11-25") == []
    conn.execute("UPDATE zpravy SET predmet = 'Automatická odpověď: mimo kancelář'")
    conn.commit()
    assert len(copywriter.ke_sekvenci(conn, "2026-11-25")) == 1


def test_migrace_stare_tabulky_ukolu():
    conn = db.connect(":memory:")
    db.init(conn)
    conn.execute("CREATE TABLE copy_ukoly (id INTEGER PRIMARY KEY, druh TEXT NOT NULL CHECK (druh IN ('osloveni')),"
                 " ico TEXT, osloveni_id INTEGER, zprava_id INTEGER, pokyn TEXT, job_id TEXT, stav TEXT NOT NULL DEFAULT 'ceka',"
                 " chyba TEXT, navrh_id INTEGER, vytvoreno TEXT NOT NULL DEFAULT (datetime('now')))")
    conn.execute("INSERT INTO copy_ukoly (druh, stav) VALUES ('osloveni', 'hotovo')")
    db.migrate(conn)
    assert conn.execute("SELECT druh, stav, auto FROM copy_ukoly").fetchone()[:] == ("osloveni", "hotovo", 0)


def test_ukol_napise_jen_jedna_synchronizace(prostredi):
    conn, prof, model = prostredi
    copywriter.zadej(conn, "odpoved", osloveni_id=1, slozka_profilu=prof)
    conn.execute("UPDATE copy_ukoly SET stav = 'bezi', zacato = datetime('now')")  # píše ho jiný proces
    conn.commit()
    assert copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof) == 0 and model.prompty == []
    conn.execute("UPDATE copy_ukoly SET zacato = datetime('now', '-2 hours')")  # ten proces spadl
    conn.commit()
    assert copywriter.synchronizuj(conn, chat=model, slozka_profilu=prof) == 1
    assert conn.execute("SELECT count(*) FROM navrhy").fetchone()[0] == 1


def test_navrh_starsi_nez_profil(prostredi):
    conn, prof, ws = prostredi
    pred = profil.zmeneno(prof)
    profil.uloz("profil", "Senior analytik", prof)  # beze změny: čas se neposune
    assert profil.zmeneno(prof) == pred
    n = {"predmet": "x", "telo": "Dobrý den", "vytvoreno": "2000-01-01 00:00:00", "upraveno": None}
    assert navrhy.upozorneni(n, pred)[0]["uroven"] == "pozor"
    assert navrhy.upozorneni({**n, "vytvoreno": "2999-01-01 00:00:00"}, pred) == []


def test_podpis_z_nastaveni():
    from kariera import nastaveni
    assert copywriter.podpis() == "S pozdravem\n\nJana Novakova\njana@example.com"
    nastaveni.uloz({"ja": {"podpis": "Jana N."}})
    assert copywriter.podpis() == "Jana N."

