import json
import stat

import pytest

from kariera import nastaveni


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAGENT_DATA", str(tmp_path))
    return tmp_path


def test_vychozi_bez_souboru(data):
    assert nastaveni.nacti() == nastaveni.VYCHOZI
    assert nastaveni.hodnota("hledani.prah_shody") == 75


def test_ulozeni_je_castecne(data):
    nastaveni.uloz({"ja": {"jmeno": "Jana Novakova", "email": "jana@example.com"}})
    nastaveni.uloz({"hledani": {"prah_shody": 60}})
    assert nastaveni.hodnota("ja.email") == "jana@example.com"
    assert nastaveni.hodnota("hledani.prah_shody") == 60
    assert nastaveni.odesilatel() == "Jana Novakova <jana@example.com>"
    assert json.loads((data / "nastaveni.json").read_text())["ja"]["jmeno"] == "Jana Novakova"


def test_neznama_polozka_a_spatny_typ(data):
    with pytest.raises(nastaveni.Chyba):
        nastaveni.uloz({"ja": {"heslo": "x"}})
    with pytest.raises(nastaveni.Chyba):
        nastaveni.uloz({"hledani": {"prah_shody": "vysoky"}})
    with pytest.raises(nastaveni.Chyba):
        nastaveni.uloz({"hledani": {"prah_shody": True}})


def test_tajne_zvlast_a_s_pravy_600(data):
    assert nastaveni.uloz_tajne({"openrouter_token": "sk-or-test"}) == {
        "posta_heslo": False, "openrouter_token": True, "lokalni_klic": False, "telegram_token": False}
    assert nastaveni.tajne()["openrouter_token"] == "sk-or-test"
    assert stat.S_IMODE((data / "tajne.json").stat().st_mode) == 0o600
    assert "sk-or-test" not in json.dumps(nastaveni.nacti())
    nastaveni.uloz_tajne({"openrouter_token": ""})
    assert nastaveni.stav_tajnych()["openrouter_token"] is False
    with pytest.raises(nastaveni.Chyba):
        nastaveni.uloz_tajne({"heslo": "x"})
