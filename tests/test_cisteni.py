"""Finální čištění inzerátů (sber/cisteni.py), nové portály a kontrola proti evidenci."""
import gzip
import importlib.util
import io
import json
from pathlib import Path

from kariera import davka, db

SBER = Path(__file__).resolve().parent.parent / "sber"


def modul(jmeno):
    spec = importlib.util.spec_from_file_location("t_" + jmeno, SBER / f"{jmeno}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


C = modul("cisteni")


def z(**kw):
    return dict({"portal": "jobs.cz", "pozice": "IT analytik", "firma": "Banka a.s.", "lokalita": "Praha",
                 "url": "https://www.jobs.cz/rpd/1"}, **kw)


def test_vycisteni_textu_a_url():
    c, duvod = C.vycisti(z(pozice="Business Analytik (M/Ž) &amp; Product Owner", firma=" Banka&nbsp;a.s. ",
                           url="https://www.jobs.cz/rpd/1?utm_source=x&rps=233&id=5", email="HR@Banka.cz", web="nic"))
    assert duvod is None
    assert c["pozice"] == "Business Analytik & Product Owner"
    assert c["firma"] == "Banka a.s."
    assert c["url"] == "https://www.jobs.cz/rpd/1?id=5"  # sledovací parametry pryč
    assert c["email"] == "hr@banka.cz" and c["web"] is None


def test_validace_a_relevance():
    assert C.vycisti(z(url="u1"))[1] == "chybí nebo neplatná URL"
    assert C.vycisti(z(firma=""))[1] == "chybí firma"
    assert C.vycisti(z(lokalita="Brno"))[1] == "mimo Prahu"
    assert C.vycisti(z(lokalita="Praha 5 – Smíchov"))[1] is None
    assert C.vycisti(z(lokalita="Remote"))[1] is None
    assert C.vycisti(z(firma="Grafton Recruitment s.r.o."))[1] == "personální agentura"
    assert C.vycisti(z(pozice="Skladník"))[1] == "nerelevantní pozice"
    assert C.vycisti(z(pozice="Stavební projektant"))[1] == "nerelevantní pozice"
    assert C.vycisti(z(pozice="Laborant - úsek organických analýz"))[1] == "nerelevantní pozice"
    assert C.vycisti(z(pozice="Senior Project Manager"))[1] is None


def test_deduplikace_napric_portaly():
    ciste, vyrazene, stat = C.zpracuj([
        z(portal="linkedin", pozice="IT Analytik (m/ž)", firma="Banka, a. s.", url="https://cz.linkedin.com/jobs/view/1"),
        z(portal="uradprace", pozice="IT analytik", firma="BANKA a.s.", url="https://www.uradprace.cz/x#/1",
          ico="123", email="nabor@banka.cz"),
        z(portal="jobs.cz", pozice="IT analytik - Praha", web="https://banka.cz"),
        z(portal="jobs.cz", pozice="Datový analytik", url="https://www.jobs.cz/rpd/2"),
        z(pozice="Pokladní", url="https://www.jobs.cz/rpd/3"),
        None,
    ])
    assert len(ciste) == 2 and stat["duplicit"] == 2 and stat["vyrazeno"] == {"nerelevantní pozice": 1}
    it = next(c for c in ciste if c["pozice"] == "IT analytik")
    assert it["portal"] == "uradprace" and it["ico"] == "00000123" and it["email"] == "nabor@banka.cz"
    assert it["web"] == "https://banka.cz"  # chybějící údaj doplněn z duplicity
    assert set(it["duplicity"]) == {"https://cz.linkedin.com/jobs/view/1", "https://www.jobs.cz/rpd/1"}
    assert set(it["portaly"]) == {"linkedin", "uradprace", "jobs.cz"}
    assert vyrazene[0]["duvod"] == "nerelevantní pozice"


def test_kontrola_proti_evidenci():
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Banka a.s.')")
    conn.execute("INSERT INTO inzeraty (url, ico, firma_text, pozice, nalezeno, naposledy_videno) VALUES"
                 " ('https://www.jobs.cz/rpd/1', '1', 'Banka a.s.', 'IT analytik (m/ž)', '2026-11-01', '2026-11-01'),"
                 " ('https://www.jobs.cz/rpd/7', '1', 'Banka a.s.', 'Scrum Master', '2026-11-01', '2026-11-01')")
    ciste, _, _ = C.zpracuj([
        z(portal="profesia", firma="BANKA, a. s.", url="https://www.profesia.cz/prace/9"),  # stejná pozice jinde
        z(pozice="Scrum Master", url="https://www.jobs.cz/rpd/7"),  # stejná URL
        z(pozice="Product Owner", url="https://www.jobs.cz/rpd/8"),  # nový
    ])
    nove, zname = davka.proti_evidenci(conn, ciste, "2026-12-02", {"Banka a.s.": "1"}, C)
    assert (nove, zname) == (1, 2)
    radky = dict(conn.execute("SELECT url, naposledy_videno FROM inzeraty").fetchall())
    assert "https://www.profesia.cz/prace/9" not in radky
    assert radky["https://www.jobs.cz/rpd/1"] == radky["https://www.jobs.cz/rpd/7"] == "2026-12-02"
    assert radky["https://www.jobs.cz/rpd/8"] == "2026-12-02"


def test_uradprace_otevrena_data(monkeypatch):
    P = modul("portaly")
    polozky = [
        {"portalId": 1, "pozadovanaProfese": {"cs": "Analytik IT systémů"}, "profeseCzIsco": {"id": "CzIsco/25110"},
         "mistoVykonuPrace": {"obec": {"id": "Obec/554782"}}, "zamestnavatel": {"ico": "12345678", "nazev": "Banka a.s."},
         "prvniKontaktSeZamestnavatelem": {"komuSeHlasit": {"email": "hr@banka.cz"}}},
        {"portalId": 2, "pozadovanaProfese": {"cs": "Skladník"}, "profeseCzIsco": {"id": "CzIsco/93330"},
         "mistoVykonuPrace": {"obec": {"id": "Obec/554782"}}, "zamestnavatel": {"ico": "1", "nazev": "Sklad"}},
        {"portalId": 3, "pozadovanaProfese": {"cs": "Projektový manažer"}, "profeseCzIsco": {"id": "CzIsco/24210"},
         "mistoVykonuPrace": {"obec": {"id": "Obec/582786"}}, "zamestnavatel": {"ico": "2", "nazev": "Brno s.r.o."}},
    ]
    data = gzip.compress(json.dumps({"polozky": polozky}, ensure_ascii=False, indent=2).encode())
    monkeypatch.setattr(P.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(data))
    out = P.uradprace()
    assert len(out) == 1
    assert out[0]["ico"] == "12345678" and out[0]["email"] == "hr@banka.cz" and out[0]["portal"] == "uradprace"
    assert out[0]["url"].endswith("volna-mista-detail/1")


def test_firma_bez_platneho_inzeratu_nejde_do_davky(tmp_path):
    conn = db.migrate(db.connect(":memory:"))
    sber = tmp_path / "sber"
    sber.mkdir()
    k = [{"firma": "Sklad s.r.o.", "ico": "5", "zdroje": ["jobs.cz"], "pozice": ["Skladník"],
          "url_nabidek": ["https://www.jobs.cz/rpd/5"], "nace": "52", "velikost": "250+"},
         {"firma": "Softhouse s.r.o.", "ico": "6", "zdroje": ["ARES obor"], "pozice": [], "url_nabidek": [],
          "nace": "6210", "velikost": "250+"}]
    (sber / "kandidati.jsonl").write_text("\n".join(json.dumps(x) for x in k))
    (sber / "inzeraty.jsonl").write_text(json.dumps({"portal": "jobs.cz", "firma": "Sklad s.r.o.", "pozice": "Skladník",
                                                     "url": "https://www.jobs.cz/rpd/5"}))
    did = davka.zaloz(conn, "j", prah=75)
    d = dict(conn.execute("SELECT * FROM davky WHERE id = ?", (did,)).fetchone())
    assert davka.importuj(conn, d, sber) == 1  # firma z rejstříku bez inzerátu zůstává
    assert not conn.execute("SELECT 1 FROM firmy WHERE ico = '5'").fetchone()
    assert "vyřazeno (nerelevantní pozice 1)" in conn.execute("SELECT poznamka FROM davky").fetchone()[0]


def test_oznaceni_stare_evidence():
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Banka a.s.'), ('2', 'Grafton Recruitment s.r.o.')")
    vlozit = [("https://www.jobs.cz/rpd/1", "1", "Banka a.s.", "IT analytik", "2026-11-20"),
              ("https://www.jobs.cz/rpd/2", "1", "Banka a.s.", "IT Analytik (m/ž)", "2026-11-24"),  # duplicita
              ("https://www.jobs.cz/rpd/3", "1", "Banka a.s.", "Pokladní", "2026-11-24"),
              ("https://www.jobs.cz/rpd/4", "2", "Grafton Recruitment s.r.o.", "Project Manager", "2026-11-24"),
              ("https://www.jobs.cz/rpd/5", "1", "Banka a.s.", "Skladník", "2026-11-24")]  # má oslovení
    conn.executemany("INSERT INTO inzeraty (url, ico, firma_text, pozice, nalezeno, naposledy_videno) VALUES (?, ?, ?, ?, ?, ?)",
                     [(u, i, f, p, d, d) for u, i, f, p, d in vlozit])
    conn.execute("INSERT INTO osloveni (ico, inzerat_url, komu, predmet, telo, kolo) VALUES ('1', 'https://www.jobs.cz/rpd/5', 'a@b.cz', 'p', 't', 'k')")
    v = davka.oznac_evidenci(conn, C)
    assert v == {"oznaceno": {"nerelevantní pozice": 1, "personální agentura": 1, "duplicita": 1}, "ponechano_kvuli_vazbe": 1}
    stav = dict(conn.execute("SELECT url, vyrazeno FROM inzeraty").fetchall())
    assert stav["https://www.jobs.cz/rpd/2"] is None and stav["https://www.jobs.cz/rpd/1"].startswith("duplicita")
    assert stav["https://www.jobs.cz/rpd/5"] is None  # s vazbou na oslovení zůstává
    assert davka.oznac_evidenci(conn, C)["oznaceno"] == {}  # opakované spuštění nic nemění
    # Nový sběr najde vyřazený inzerát znovu a teď projde: vyřazení se zruší.
    ciste, _, _ = C.zpracuj([z(url="https://www.jobs.cz/rpd/1")])
    davka.proti_evidenci(conn, ciste, "2026-12-02", {}, C)
    assert conn.execute("SELECT vyrazeno FROM inzeraty WHERE url = 'https://www.jobs.cz/rpd/1'").fetchone()[0] is None
