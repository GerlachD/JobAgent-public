"""Fáze 5: převod příloh bez macOS, české chybové hlášky, `kariera init`."""
import json
import zipfile

import pytest

from kariera import cli, db, llm, nastaveni, posta_klient, profil, zadani


def zip_s(cesta, soubory):
    with zipfile.ZipFile(cesta, "w") as z:
        for jmeno, obsah in soubory.items():
            z.writestr(jmeno, obsah)
    return cesta


def test_docx_odt_pptx_bez_textutil(tmp_path, monkeypatch):
    monkeypatch.setattr(zadani.shutil, "which", lambda _: None)
    docx = zip_s(tmp_path / "zadani.docx", {"word/document.xml":
        '<w:document><w:body><w:p><w:r><w:t>Úkol: návrh</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Termín&#160;do pátku &amp; prezentace</w:t></w:r></w:p></w:body></w:document>'})
    odt = zip_s(tmp_path / "zadani.odt", {"content.xml":
        '<office:document-content><text:h>Case study</text:h><text:p>Analýza trhu</text:p></office:document-content>'})
    pptx = zip_s(tmp_path / "prezentace.pptx", {
        "ppt/slides/slide10.xml": "<p:sld><a:p><a:t>Desátý</a:t></a:p></p:sld>",
        "ppt/slides/slide2.xml": "<p:sld><a:p><a:t>Druhý</a:t></a:p></p:sld>",
        "ppt/slides/slide1.xml": "<p:sld><a:p><a:t>První</a:t></a:p></p:sld>"})
    assert zadani.text_prilohy(docx).split("\n")[:2] == ["Úkol: návrh", "Termín\xa0do pátku & prezentace"]
    assert "Case study\nAnalýza trhu" in zadani.text_prilohy(odt)
    assert [r for r in zadani.text_prilohy(pptx).split("\n") if r] == ["První", "Druhý", "Desátý"]
    assert zadani.text_prilohy(tmp_path / "stary.doc") == ""


def test_html_rtf_a_poskozeny_zip(tmp_path):
    (tmp_path / "a.html").write_text("<html><style>p{}</style><p>Zadání&nbsp;úkolu</p><p>Druhý &lt;odstavec&gt;</p></html>")
    assert "Zadání úkolu" in zadani.text_prilohy(tmp_path / "a.html")
    assert "Druhý <odstavec>" in zadani.text_prilohy(tmp_path / "a.html")
    rtf = (r"{\rtf1\ansi\ansicpg1250{\fonttbl{\f0\fswiss Calibri;}}{\colortbl;\red0\green0\blue0;}"
           r"{\*\generator Word;}\f0\fs22 Zad\'e1n\'ed \'fakolu\par Druh\u253? \u345?\'e1dek s \{z\'e1vorkou\}\par}")
    (tmp_path / "a.rtf").write_bytes(rtf.encode("ascii"))
    assert zadani.text_prilohy(tmp_path / "a.rtf") == "Zadání úkolu\nDruhý řádek s {závorkou}"
    # tvar z macOS TextEdit: \uc0\uN s mezerou jako oddělovačem, konec řádku jako zpětné lomítko a nový řádek
    (tmp_path / "b.rtf").write_bytes(b"{\\rtf1\\ansi {\\fonttbl\\f0\\fnil Helvetica;}\\f0 Zad\\'e1n\\'ed\\\nP\\uc0\\u345 ipravte {\\listtext\t\\uc0\\u8226 \t}bod\\\n}")
    assert zadani.text_prilohy(tmp_path / "b.rtf") == "Zadání\nPřipravte \t•\tbod"
    (tmp_path / "rozbity.docx").write_bytes(b"neni zip")
    assert zadani.text_prilohy(tmp_path / "rozbity.docx") == ""


def test_hlasky_cesky(monkeypatch):
    nastaveni.uloz({"modely": {"poskytovatel": "openrouter", "vychozi_model": "x"}})
    with pytest.raises(llm.NeniNastaveno, match="není nastaven"):
        llm.konfigurace("copywriter")
    with pytest.raises(posta_klient.Chyba, match="není nastavený SMTP"):
        posta_klient._smtp(5)
    assert "není nastavený IMAP" in posta_klient.otestuj()["chyba"]


def test_init_vytvori_ukazkovy_profil_a_neprepise_ho(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(profil, "PROFIL", tmp_path / "profil")
    monkeypatch.setattr(db, "DEFAULT_PATH", tmp_path / "kariera.db")
    assert cli.main(["init"]) == 0
    vystup = json.loads(capsys.readouterr().out)
    assert vystup["ukazkovy_profil"] is True
    assert "## Co hledám" in profil.cti("profil", tmp_path / "profil")
    assert (nastaveni.slozka() / "token.txt").is_file()
    profil.uloz("profil", "Můj profil", tmp_path / "profil")
    assert cli.main(["init"]) == 0
    assert json.loads(capsys.readouterr().out)["ukazkovy_profil"] is False
    assert profil.cti("profil", tmp_path / "profil").strip() == "Můj profil"



def test_ukazkova_data(tmp_path, monkeypatch):
    """Skript s ukázkovými daty jde nad aktuálním schématem a podruhé nic nepřidá."""
    import importlib.util
    from pathlib import Path
    skript = Path(cli.__file__).resolve().parent.parent / "scripts" / "ukazkova_data.py"
    spec = importlib.util.spec_from_file_location("ukazka", skript)
    ukazka = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ukazka)
    monkeypatch.setattr(profil, "PROFIL", tmp_path / "profil")
    monkeypatch.setattr(db, "DEFAULT_PATH", tmp_path / "kariera.db")
    assert ukazka.main() == 0
    conn = db.connect(tmp_path / "kariera.db")
    assert conn.execute("SELECT count(*) FROM firmy").fetchone()[0] == 6
    assert conn.execute("SELECT count(*) FROM navrhy WHERE stav = 'k_revizi'").fetchone()[0] == 3
    assert ukazka.main() == 1


def test_sync_bez_posty_posune_davky(monkeypatch):
    """Nenastavená pošta nesmí zastavit dávky, návrhy ani sumáře."""
    def bez_posty(conn):
        raise posta_klient.Chyba("není nastavený IMAP server, uživatel nebo heslo")
    volano = []
    monkeypatch.setattr(cli.posta, "synchronizuj", bez_posty)
    monkeypatch.setattr(cli.copywriter, "auto_navrhy", lambda conn: 0)
    monkeypatch.setattr(cli.copywriter, "synchronizuj", lambda conn, **k: 0)
    monkeypatch.setattr(cli.davka, "postup", lambda conn: volano.append("davka") or {})
    monkeypatch.setattr(cli.sumar, "doplnit", lambda conn: volano.append("sumar") or 0)
    conn = db.connect(":memory:")
    vysledek = cli.synchronizuj(conn)
    assert "IMAP" in vysledek["posta_chyba"] and volano == ["davka", "sumar"]


def test_krok_posouva_jen_rozpracovanou_davku(monkeypatch):
    conn = db.connect(":memory:")
    db.migrate(conn)
    volano = []
    monkeypatch.setattr(cli.copywriter, "synchronizuj", lambda conn, **k: 0)
    monkeypatch.setattr(cli.davka, "postup", lambda conn: volano.append(1) or {})
    cli.krok(conn)
    assert volano == []
    conn.execute("INSERT INTO davky (stav) VALUES ('sber')")
    cli.krok(conn)
    assert volano == [1]


def test_davka_rika_ze_ceka_na_model():
    from kariera import davka
    conn = db.connect(":memory:")
    db.migrate(conn)
    conn.execute("INSERT INTO davky (stav) VALUES ('hodnoceni')")
    assert "Nastavení → Modely" in davka.aktualni(conn)["ceka_na"]
    nastaveni.uloz({"modely": {"vychozi_model": "m"}})
    assert davka.aktualni(conn)["ceka_na"] == ""


def test_nazev_nabidky_startupjobs():
    import importlib.util
    from pathlib import Path
    skript = Path(cli.__file__).resolve().parent.parent / "sber" / "portaly.py"
    spec = importlib.util.spec_from_file_location("portaly", skript)
    portaly = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(portaly)
    assert portaly.nazev_nabidky({"cs": "Analytik", "en": "Analyst"}, "x") == "Analytik"
    assert portaly.nazev_nabidky({"cs": "", "en": "Business Data Analyst"}, "x") == "Business Data Analyst"
    assert portaly.nazev_nabidky(None, "business-data-analytik") == "Business data analytik"
