import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from kariera import db, nastaveni, notifikace, skillsety, ulohy


@pytest.fixture
def conn():
    return db.migrate(db.connect(":memory:"))


def test_uloha_bezi_prikazy_postupne(conn):
    volane = []

    def run(prikaz, **kw):
        volane.append(prikaz)
        return SimpleNamespace(returncode=0, stdout=f"{prikaz[-1]} hotovo\n", stderr="")

    uid = ulohy.zaloz(conn, "sber", [["python", "a.py", "x"], ["python", "b.py", "y"]])
    assert ulohy.stav(conn, uid) == "ceka"
    assert ulohy.spust_dalsi(conn, run=run) == uid
    assert volane == [["python", "a.py", "x"], ["python", "b.py", "y"]]
    u = ulohy.seznam(conn)[0]
    assert u["stav"] == "hotovo" and "y hotovo" in u["vystup"] and u["popis"].startswith("Sběr")
    assert ulohy.spust_dalsi(conn, run=run) is None  # nic nečeká


def test_chyba_ukonci_ulohu(conn):
    def run(prikaz, **kw):
        if prikaz[1] == "a.py":
            return SimpleNamespace(returncode=1, stdout="", stderr="spojení selhalo")
        raise AssertionError("druhý příkaz se po chybě nespouští")

    uid = ulohy.zaloz(conn, "sber", [["python", "a.py"], ["python", "b.py"]])
    ulohy.spust_dalsi(conn, run=run)
    r = conn.execute("SELECT stav, chyba, vystup FROM ulohy WHERE id = ?", (uid,)).fetchone()
    assert r["stav"] == "chyba" and r["chyba"] == "a.py skončil kódem 1" and "spojení selhalo" in r["vystup"]

    def pomaly(prikaz, **kw):
        raise subprocess.TimeoutExpired(prikaz, 1)

    uid = ulohy.zaloz(conn, "kontakty", [["python", "kontakty.py"]])
    ulohy.spust_dalsi(conn, run=pomaly, limit_s=60)
    assert conn.execute("SELECT chyba FROM ulohy WHERE id = ?", (uid,)).fetchone()[0] == "překročen limit 1 min: kontakty.py"


def test_zruseni_a_zaseknuta_uloha(conn):
    a = ulohy.zaloz(conn, "sber", [["x"]])
    assert ulohy.zrus(conn, a) == {"ok": True} and ulohy.stav(conn, a) == "zruseno"
    assert ulohy.zrus(conn, a) == {"ok": False}
    b = ulohy.zaloz(conn, "sber", [["x"]])
    conn.execute("UPDATE ulohy SET stav = 'bezi', zacato = datetime('now', '-1 day') WHERE id = ?", (b,))
    ulohy.spust_dalsi(conn, run=None)
    assert ulohy.stav(conn, b) == "chyba"


def test_skutecny_skript_sberu(conn, tmp_path):
    """Skript ze sber/ se spustí stejným Pythonem a dostane složku dávky."""
    uid = ulohy.zaloz(conn, "kontakty", [ulohy.skript("kontakty.py", tmp_path)])
    (tmp_path / "vybrane.json").write_text("[]")
    ulohy.spust_dalsi(conn)
    assert ulohy.stav(conn, uid) == "hotovo" and json.loads((tmp_path / "kontakty.json").read_text()) == []
    assert ulohy.skript("portaly.py", "d")[0] == sys.executable


def test_pracovnik_krok(conn):
    syncy, kroky = [], []
    p = ulohy.Pracovnik(":memory:", syncy.append, lambda: 3600, kazdy_krok=kroky.append)
    p.krok(conn)
    p.krok(conn)
    assert len(syncy) == 1 and len(kroky) == 2  # sync jen jednou za interval, levná práce každý krok


def test_hledani_pro_skripty(tmp_path):
    sys.path.insert(0, str(ulohy.SKRIPTY))
    try:
        import cisteni
        import portaly
    finally:
        sys.path.remove(str(ulohy.SKRIPTY))
    assert portaly.nacti_hledani(tmp_path) == {}
    puvodni = cisteni.RELEVANTNI, cisteni.NERELEVANTNI, cisteni.MISTO
    try:
        cisteni.nastav({"pozice_ano": ["účetní"], "pozice_ne": [], "lokality": ["Brno"]})
        assert cisteni.RELEVANTNI.search("Hlavní účetní") and not cisteni.RELEVANTNI.search("IT analytik")
        assert cisteni.NERELEVANTNI is puvodni[1]  # prázdný seznam nechá výchozí
        assert cisteni.MISTO.search("Brno-střed") and cisteni.MISTO.search("Remote") and not cisteni.MISTO.search("Praha 4")
    finally:
        cisteni.RELEVANTNI, cisteni.NERELEVANTNI, cisteni.MISTO = puvodni


def test_token_aplikace(monkeypatch):
    t = nastaveni.token()
    assert len(t) >= 24 and nastaveni.token() == t
    assert oct(os.stat(nastaveni.slozka() / "token.txt").st_mode & 0o777) == "0o600"
    monkeypatch.setenv("JOBAGENT_TOKEN", "z-prostredi")
    assert nastaveni.token() == "z-prostredi"


def test_telegram_jen_kdyz_je_nastaven():
    odeslano = []

    class Odpoved(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def volej(req, timeout=0):
        odeslano.append((req.full_url, json.loads(req.data)))
        return Odpoved(b'{"ok": true}')

    assert notifikace.posli("ahoj", volej=volej) is False  # kanál aplikace
    nastaveni.uloz({"upozorneni": {"kanal": "telegram", "telegram_chat_id": "42"}})
    assert notifikace.posli("ahoj", volej=volej) is False  # chybí token
    nastaveni.uloz_tajne({"telegram_token": "123:abc"})
    assert notifikace.posli("ahoj", volej=volej) is True
    assert odeslano == [("https://api.telegram.org/bot123:abc/sendMessage", {"chat_id": "42", "text": "ahoj"})]


def test_skillsety_a_vlastni_prompt():
    jmena = {s["jmeno"] for s in skillsety.seznam()}
    assert {"copywriter", "shoda-s-profilem", "trideni-posty", "rozbor-zadani", "sumar-firmy"} <= jmena
    for s in skillsety.seznam():
        meta, telo = skillsety.nacti(s["jmeno"])
        assert meta["name"] == s["jmeno"] and meta.get("description"), s["jmeno"]
    assert "{podklady}" in skillsety.prompt("copywriter") and "{firmy}" in skillsety.prompt("shoda-s-profilem")
    vlastni = nastaveni.slozka() / "skillsety" / "copywriter" / "SKILL.md"
    vlastni.parent.mkdir(parents=True)
    vlastni.write_text("---\nname: copywriter\ndescription: můj\n---\n\n## Prompt\nNapiš {druh_text}.\n", encoding="utf-8")
    assert skillsety.prompt("copywriter") == "Napiš {druh_text}."
    assert next(s for s in skillsety.seznam() if s["jmeno"] == "copywriter")["vlastni"]


def test_skillset_ukazuje_pouzivany_model():
    def model(jmeno):
        return next(s for s in skillsety.seznam() if s["jmeno"] == jmeno)["pouziva"]
    assert model("copywriter") == ""
    nastaveni.uloz({"modely": {"vychozi_model": "vychozi-m", "skillsety": {"copywriter": "pisatel-m"}}})
    assert model("copywriter") == "pisatel-m" and model("shoda-s-profilem") == "vychozi-m"
    assert next(s for s in skillsety.seznam() if s["jmeno"] == "kontakty")["pouziva"] == ""  # skript, bez modelu
