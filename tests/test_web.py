from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from kariera import db, navrhy, web

H = {"Authorization": "Bearer t"}


class Posta:
    def __init__(self):
        self.odeslano = []

    def __call__(self, args, input=None, **kw):
        self.odeslano.append(input)
        return SimpleNamespace(returncode=0, stdout='{"envelopes": []}', stderr=b"")


@pytest.fixture
def klient(tmp_path):
    path = tmp_path / "k.db"
    c = db.migrate(db.connect(path))
    c.execute("INSERT INTO firmy (ico, nazev, fit) VALUES ('1', 'Firma', 80)")
    c.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, odeslano, follow_up, kolo)"
              " VALUES ('1', 'hr@firma.cz', 'P', 'T', 'odeslano', '2026-11-18', '2026-11-19', 'k')")
    c.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, predmet, navrh_stavu) VALUES (1, '1', 'in', '<m>', 'Re: P', 'pohovor')")
    c.commit()
    posta = Posta()
    app = web.vytvor_app(path, token="t", run=posta)
    return TestClient(app), posta


def test_bez_tokenu_401(klient):
    assert klient[0].get("/api/prehled").status_code == 401


def test_prehled(klient):
    d = klient[0].get("/api/prehled", headers=H).json()
    assert d["firmy"] == 1 and d["stavy"] == {"odeslano": 1} and len(d["follow_up"]) == 1 and len(d["nove_odpovedi"]) == 1


def test_potvrzeni_odpovedi_meni_stav(klient):
    k = klient[0]
    assert k.post("/api/zpravy/1/potvrdit", json={"prijmout": True}, headers=H).status_code == 200
    d = k.get("/api/osloveni/1", headers=H).json()
    assert d["osloveni"]["stav"] == "pohovor" and d["udalosti"][-1]["typ"] == "pohovor"


def test_vyber_firmy(klient):
    k = klient[0]
    k.post("/api/firmy/1/vyber", json={"vyber": "kontakt"}, headers=H)
    assert k.get("/api/firmy", headers=H).json()[0]["vyber"] == "kontakt"
    assert k.post("/api/firmy/1/vyber", json={"vyber": "spatne"}, headers=H).status_code == 400


def test_navrh_az_po_testu_a_schvaleni(klient, tmp_path):
    k, posta = klient
    nid = navrhy.vytvor(db.migrate(db.connect(tmp_path / "k.db")), "1", "hr@firma.cz", "P2", "T2", kolo="k2")
    assert k.post(f"/api/navrhy/{nid}/odeslat", headers=H).status_code == 400
    assert k.post(f"/api/navrhy/{nid}/schvalit", headers=H).status_code == 400
    assert k.post(f"/api/navrhy/{nid}/test", headers=H).status_code == 200
    assert k.post(f"/api/navrhy/{nid}/schvalit", headers=H).status_code == 200
    assert k.post(f"/api/navrhy/{nid}/odeslat", headers=H).json()["osloveni_id"] == 2
    assert len(posta.odeslano) == 2 and k.get("/api/navrhy", headers=H).json() == []


def test_sber_a_ulohy(klient):
    k = klient[0]
    r = k.post("/api/sber", headers=H, json={"prah": 70}).json()
    assert r == {"davka": 1, "uloha": 1}
    assert k.post("/api/sber", headers=H).status_code == 400  # sběr už čeká ve frontě
    d = k.get("/api/sber", headers=H).json()
    assert d["ulohy"][0]["stav"] == "ceka" and d["davka"]["prah"] == 70
    assert {s["jmeno"] for s in d["skillsety"]} >= {"copywriter", "shoda-s-profilem", "trideni-posty"}
    assert k.post("/api/ulohy/1/zrusit", headers=H).json() == {"ok": True}
    assert k.post("/api/sber", headers=H, json={"prah": 101}).status_code == 400


def test_vyrazeny_lead_zmizi_z_prehledu(tmp_path):
    import sqlite3
    from fastapi.testclient import TestClient
    from kariera import db, web
    p = tmp_path / "k.db"
    c = db.migrate(db.connect(p))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Ampworx')")
    c.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1', 'a@ampworx.example', 'x', 'x', 'jednani', 'k')")
    c.commit()
    cl = TestClient(web.vytvor_app(p, "t", run=None))
    h = {"Authorization": "Bearer t"}
    assert len(cl.get("/api/osloveni", headers=h).json()) == 1
    assert cl.post("/api/osloveni/1/vyradit", json={"text": ""}, headers=h).status_code == 200
    assert cl.get("/api/osloveni", headers=h).json() == []
    assert len(cl.get("/api/osloveni?vyrazene=true", headers=h).json()) == 1
    assert cl.get("/api/prehled", headers=h).json()["stavy"] == {}
    from kariera import posta
    assert posta.najdi_osloveni(sqlite3.connect(p), ["a@ampworx.example"], []) is None
    cl.post("/api/osloveni/1/obnovit", headers=h)
    assert len(cl.get("/api/osloveni", headers=h).json()) == 1


def test_detail_firmy_a_poznamka(klient):
    k = klient[0]
    d = k.get("/api/firmy/1", headers=H).json()
    assert d["firma"]["nazev"] == "Firma" and len(d["leady"]) == 1
    assert any(h["druh"] == "zprava" for h in d["historie"])
    assert k.post("/api/firmy/1/poznamka", json={"poznamka": "volat po 10."}, headers=H).json()["ok"]
    assert k.get("/api/firmy/1", headers=H).json()["firma"]["poznamka"] == "volat po 10."
    assert k.get("/api/firmy/neni", headers=H).status_code == 404


def test_navrh_ma_odkazy_na_zdroj(klient, tmp_path):
    from kariera import db as kdb
    k = klient[0]
    c = kdb.connect(tmp_path / "k.db")
    c.execute("UPDATE firmy SET web = 'https://firma.cz/', url_kariera = 'https://firma.cz/kariera'")
    c.execute("INSERT INTO inzeraty (url, ico, firma_text, pozice, portal) VALUES ('https://jobs.cz/rpd/1', '1', 'Firma', 'Analytik', 'jobs.cz')")
    c.execute("INSERT INTO navrhy (ico, komu, predmet, telo) VALUES ('1', 'hr@firma.cz', 'P', 'T')")
    c.commit()
    n = k.get("/api/navrhy", headers=H).json()[-1]
    assert (n["web"], n["url_kariera"], n["inzerat"], n["pozice"]) == ("https://firma.cz/", "https://firma.cz/kariera", "https://jobs.cz/rpd/1", "Analytik")


def test_notifikace(klient, tmp_path):
    k = klient[0]
    from kariera import db as kdb
    c = kdb.connect(tmp_path / "k.db")
    c.execute("UPDATE zpravy SET datum = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')")
    c.commit()
    d = k.get("/api/notifikace", headers=H).json()
    assert d["neprectene"] >= 1 and d["polozky"][0]["typ"] == "odpoved"  # odpověď firmy z fixture
    assert k.post("/api/notifikace/hromadne", json={"akce": "odeslat", "ok": 2, "celkem": 3, "chyby": ["#5 chybí adresát"]},
                  headers=H).json()["ok"]
    d = k.get("/api/notifikace", headers=H).json()
    assert any(p["typ"] == "chyba" and "2 z 3" in p["text"] for p in d["polozky"])
    k.post("/api/notifikace/precteno", headers=H)
    assert k.get("/api/notifikace", headers=H).json()["neprectene"] == 0


def test_firmy_karty_a_zaznamy(klient):
    k = klient[0]
    f = k.get("/api/firmy", headers=H).json()[0]
    assert f["leady"][0]["stav"] == "odeslano" and f["leady"][0]["pozice"] == "P" and f["navrh"] is None
    z = k.get("/api/firmy/1", headers=H).json()["zaznamy"]
    assert any(x["druh"] == "lead" and x["osloveni_id"] == 1 for x in z)


def test_zruseni_follow_upu_zahodi_rozepsane_navrhy(tmp_path):
    from fastapi.testclient import TestClient
    from kariera import db, web
    cesta = tmp_path / "k.db"
    c = db.migrate(db.connect(str(cesta)))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Banka')")
    c.execute("INSERT INTO osloveni (id, ico, komu, predmet, telo, stav, follow_up, kolo) VALUES (1, '1', 'a@b.cz', 'p', 't', 'odeslano', '2026-12-01', 'k')")
    c.execute("INSERT INTO navrhy (ico, komu, predmet, telo, druh, osloveni_id) VALUES ('1', 'a@b.cz', 'p', 't', 'follow_up', 1)")
    c.commit()
    k = TestClient(web.vytvor_app(str(cesta), token="t"))
    h = {"Authorization": "Bearer t"}
    assert [f["id"] for f in k.get("/api/prehled", headers=h).json()["follow_upy"]] == [1]
    r = k.post("/api/osloveni/1/follow-up", json={"datum": None}, headers=h).json()
    assert r["zahozeno_navrhu"] == 1
    assert k.get("/api/prehled", headers=h).json()["follow_upy"] == []
    assert c.execute("SELECT stav FROM navrhy").fetchone()[0] == "zahozeno"


def test_prehled_follow_upu_ukazuje_stav_navrhu(tmp_path):
    from fastapi.testclient import TestClient
    from kariera import db
    from kariera.web import vytvor_app
    p = tmp_path / "k.db"
    c = db.migrate(db.connect(p))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'A'), ('2', 'B')")
    for i, ico in ((1, "1"), (2, "2")):
        c.execute("INSERT INTO osloveni (id, ico, komu, predmet, telo, kolo, stav, odeslano, follow_up, sekvence)"
                  " VALUES (?, ?, 'a@b.cz', 'p', 't', 'k', 'odeslano', '2026-11-20', '2026-11-25', 1)", (i, ico))
    c.execute("INSERT INTO navrhy (osloveni_id, druh, komu, predmet, telo, stav) VALUES (1, 'follow_up', 'a@b.cz', 'p', 't', 'k_revizi'),"
              " (2, 'follow_up', 'a@b.cz', 'p', 't', 'zahozeno')")
    c.commit()
    fu = {f["id"]: f for f in TestClient(vytvor_app(p, token="t")).get("/api/prehled", headers={"Authorization": "Bearer t"}).json()["follow_upy"]}
    assert fu[1]["navrh"] == "k_revizi" and fu[1]["druh"] == "follow_up"
    assert fu[2]["navrh"] is None


def test_teamio_alias_naborare_se_sparuje():
    from kariera import db, posta
    c = db.migrate(db.connect(":memory:"))
    c.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'TSK'), ('2', 'X'), ('3', 'Y')")
    a = "petra.tsk.ud9@recruit.teamio.com"
    c.execute("INSERT INTO osloveni (id, ico, komu, predmet, telo, kolo) VALUES (1, '1', ?, 'p', 't', 'k'),"
              " (2, '2', 'noreply@teamio.com', 'p', 't', 'k'), (3, '3', 'noreply@teamio.com', 'p', 't', 'k')", (a,))
    assert posta.najdi_osloveni(c, [a], [])["id"] == 1
    assert posta.najdi_osloveni(c, ["noreply@teamio.com"], []) is None  # sdílená adresa dvou leadů
    c.execute("INSERT INTO osloveni (id, ico, komu, predmet, telo, kolo) VALUES (4, '2', 'system@recruitis.io', 'p', 't', 'k')")
    assert posta.najdi_osloveni(c, ["system@recruitis.io"], []) is None  # systémová adresa i u jediného leadu


def test_nastaveni_api(klient):
    k = klient[0]
    r = k.get("/api/nastaveni", headers=H).json()
    assert r["nastaveni"]["ja"]["email"] == "jana@example.com" and r["tajne"]["openrouter_token"] is False
    r = k.put("/api/nastaveni", headers=H, json={"hledani": {"prah_shody": 60}})
    assert r.status_code == 200 and r.json()["nastaveni"]["hledani"]["prah_shody"] == 60
    assert k.put("/api/nastaveni", headers=H, json={"ja": {"heslo": "x"}}).status_code == 400
    r = k.put("/api/nastaveni/tajne", headers=H, json={"openrouter_token": "sk-or-x"})
    assert r.json() == {"tajne": {"posta_heslo": False, "openrouter_token": True, "lokalni_klic": False, "telegram_token": False}}
    assert "sk-or-x" not in k.get("/api/nastaveni", headers=H).text
    assert k.get("/api/nastaveni").status_code == 401


def test_skript_nastaveni(klient):
    r = klient[0].get("/nastaveni.js")
    assert r.status_code == 200 and "async function nastaveni()" in r.text
    assert '<script src="/nastaveni.js"></script>' in klient[0].get("/").text


def test_test_modelu_bez_nastaveni(klient):
    r = klient[0].post("/api/nastaveni/test-modelu", headers=H, json={"skillset": "copywriter"})
    assert r.status_code == 200 and r.json()["ok"] is False and "copywriter" in r.json()["chyba"]


def test_test_posty_bez_nastaveni(klient):
    r = klient[0].post("/api/nastaveni/test-posty", headers=H)
    assert r.status_code == 200 and r.json()["ok"] is False and "IMAP" in r.json()["chyba"]
