"""Klasifikace příchozích zpráv: model rozhoduje, klíčová slova kontrolují.

Případy jsou ze skutečné pošty 11–12/2026 (audit 13. 12.), jména náborářů a adresy jsou smyšlené.
"""
import json
from types import SimpleNamespace

import pytest

from kariera import db, klasifikace, posta


def odpoved(typ, firma=None, termin=None):
    return lambda prompt: json.dumps({"firma": firma, "typ": typ, "termin": termin, "jistota": 0.95})


# (předmět, úryvek, stav leadu, odpověď modelu, firma leadu) -> (návrh, ke kontrole?)
PRIPADY = {
    # Horizont: zdvořilé odmítnutí bez „bohužel“, slova je dřív četla jako pozvánku na pohovor.
    "horizont_odmitnuti": ("Výběrové řízení na pozici Digital Product Owner",
                           "jsme se rozhodli pozvat na pohovor uchazeče, kteří lépe splňují požadavky na vypsanou pozici.",
                           "odeslano", ("zamitnuti", "Horizont pojišťovna"), "Horizont pojišťovna a.s.",
                           ("zamitnuto", False)),
    # Kormoran přes alias Teamia: odmítnutí.
    "kormoran_odmitnuti": ("Výběrové řízení na pozici Head of Analytics",
                           "Po vyhodnocení vašeho profilu vám bohužel musíme oznámit, že jsme do dalšího kola vybrali jiné uchazeče.",
                           "prijato", ("zamitnuti", "Kormoran Media"), "Kormoran Media a.s.", ("zamitnuto", False)),
    # KORUNA z firemní adresy, odmítnutí bez klíčového slova „bohužel“.
    "koruna_odmitnuti": ("Děkujeme za projevený zájem o zaměstnání v KORUNA Money Bank",
                         "Přestože oceňujeme Vaše vzdělání i nabyté zkušenosti, rozhodli jsme se pokračovat s kandidáty, "
                         "jejichž profil lépe odpovídá požadavkům.", "odeslano", ("zamitnuti", "KORUNA Money Bank"),
                         "KORUNA Money Bank", ("zamitnuto", False)),
    # DataHrad přes StartupJobs: domluva 2. kola; slova kvůli „case study“ navrhla úkol.
    "datahrad_druhe_kolo": ("[StartupJobs] New message from DataHrad s.r.o.",
                          "jak jste na tom časově příští týden pro druhé kolo pohovoru? Ještě upřesním, že case study nebudeme "
                          "posílat předem a proberete ji přímo na callu.", "jednani", ("pozvanka", "DataHrad"), "DataHrad s.r.o.",
                          ("pohovor", True)),
    # Vltava: potvrzení termínu 2. kola, lead už je v pohovoru – stav se nemění, kontrola netřeba.
    "bnp_pozvanka": ("Výběrové řízení na pozici IT Business Analyst",
                     "s radostí potvrzuji termín konání 2. kola pohovorů. Kdy: pondělí 14. prosince 2026 Čas: 14:00",
                     "pohovor", ("pozvanka", "Vltava Life Insurance"), "Vltava Life Insurance Services s.r.o.", (None, False)),
    # Anglické odmítnutí (Leafreach): slova dřív četla „Thank you for your interest“ jako potvrzení přijetí.
    "anglicke_odmitnuti": ("Thank you for your interest in Leafreach",
                           "I regret to inform you we have decided not to move forward with your application.",
                           "odeslano", ("zamitnuti", "Leafreach"), "Leafreach", ("zamitnuto", False)),
}


@pytest.mark.parametrize("nazev", PRIPADY)
def test_skutecne_pripady(nazev):
    predmet, text, stav, (typ, firma_mailu), firma_leadu, (navrh, kontrola) = PRIPADY[nazev]
    model = klasifikace.zeptej(predmet, text, chat=odpoved(typ, firma_mailu))
    vysledek = klasifikace.rozhodni(predmet, text, stav, model, firma_leadu)
    assert vysledek[0] == navrh and vysledek[1] == typ
    assert (vysledek[2] is not None) == kontrola, vysledek[2]


def test_jina_firma_v_mailu_jde_ke_kontrole():
    model = klasifikace.zeptej("Pozvánka", "Zveme vás na pohovor.", chat=odpoved("pozvanka", "Horizont Investments CEE"))
    navrh, typ, kontrola = klasifikace.rozhodni("Pozvánka na pohovor", "Zveme vás na pohovor.", "odeslano", model,
                                                "Horizont pojišťovna a.s.",
                                                ["Horizont Investments CEE, investiční společnost, a.s.", "DEX a.s."])
    assert navrh == "pohovor" and "Horizont Investments" in kontrola


def test_jiny_nazev_tez_firmy_kontrolu_nespusti():
    """Model píše „Ernst & Young“ nebo plný název agentury; to není jiná firma."""
    model = klasifikace.zeptej("EY", "Děkujeme, přihlášku jsme obdrželi.", chat=odpoved("prijeti", "Ernst & Young"))
    assert klasifikace.rozhodni("EY", "Děkujeme, přihlášku jsme obdrželi.", "odeslano", model, "EY", ["DEX a.s."])[2] is None


def test_obecna_zprava_nevraci_stav_zpet():
    model = klasifikace.zeptej("Re: CV", "Děkujeme, CV jsme přijali.", chat=odpoved("prijeti"))
    assert klasifikace.rozhodni("Re: CV", "Děkujeme, CV jsme přijali.", "pohovor", model)[0] is None


def test_nesmyslna_odpoved_modelu_je_jako_zadna():
    assert klasifikace.zeptej("x", "y", chat=lambda p: "nevím") is None
    assert klasifikace.zeptej("x", "y", chat=lambda p: '{"typ": "pochvala"}') is None


def test_bez_modelu_navrh_podle_slov_a_ke_kontrole():
    navrh, typ, kontrola = klasifikace.rozhodni("Re: PM", "Bohužel jsme pozici obsadili.", "odeslano", None)
    assert navrh == "zamitnuto" and typ == "zamitnuti" and "model" in kontrola


def test_synchronizace_ulozi_typ_a_kontrolu(monkeypatch):
    """Spor modelu se slovy se v přehledu ukáže jako zpráva ke kontrole, nic se nezapíše samo."""
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'DataHrad s.r.o.')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1', 'jana.novakova@datahrad.example', 'AI', 't', 'jednani', 'k')")
    conn.commit()
    monkeypatch.setattr(klasifikace, "_chat", odpoved("pozvanka", "DataHrad"))
    e = {"message-id": "<b@x>", "in-reply-to": [], "subject": "Re: AI Solutions Analyst", "date": "2026-12-10T08:00:00Z",
         "from": [{"email": "jana.novakova@datahrad.example", "name": "Jana Nováková"}], "to": [{"email": posta.vlastni()}], "id": "1"}
    text = "Jak jste na tom časově příští týden? Case study proberete přímo na callu."
    run = lambda args, **kw: SimpleNamespace(returncode=0, stdout=text, stderr="")
    assert posta.uloz(conn, [e], "in", run=run) == 1
    z = conn.execute("SELECT navrh_stavu, typ, kontrola, klasifikace, potvrzeno FROM zpravy").fetchone()
    assert (z["navrh_stavu"], z["typ"], z["potvrzeno"]) == ("pohovor", "pozvanka", 0)
    assert "ukol" in z["kontrola"] and json.loads(z["klasifikace"])["firma"] == "DataHrad"


def test_zprava_bez_odpovedi_modelu_se_doklasifikuje(monkeypatch):
    """Delta 13. 12.: zámek modelu byl obsazený, zpráva zůstala jen s návrhem podle slov; další sběr ji dožene."""
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'Delta')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1', 'hr@deltanula.example', 'BA', 't', 'pohovor', 'k')")
    conn.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, predmet, uryvek, typ, kontrola)"
                 " VALUES (1, '1', 'in', '<a@x>', 'Pozvánka na pohovor s manažerem', 'Potvrzuji termín pohovoru ve čtvrtek ve 13:00.',"
                 " 'pozvanka', 'model neodpověděl, návrh je jen podle klíčových slov')")
    conn.commit()
    assert klasifikace.dohnat(conn) == 0  # model pořád obsazený: nic se nemění
    monkeypatch.setattr(klasifikace, "_chat", odpoved("pozvanka", "Delta"))
    assert klasifikace.dohnat(conn) == 1
    z = conn.execute("SELECT navrh_stavu, typ, kontrola, klasifikace FROM zpravy").fetchone()
    assert (z["navrh_stavu"], z["typ"], z["kontrola"]) == (None, "pozvanka", None) and z["klasifikace"]
    assert klasifikace.dohnat(conn) == 0


def test_spor_u_leadu_ve_stejnem_stavu_neni_ke_kontrole():
    """Přímá 1. 12.: odmítnutí bez klíčových slov u leadu, který už je zamítnutý, nic nemění."""
    model = klasifikace.zeptej("Zprávy z Přímé", "Do dalšího kola jsme ale vybrali jiné.", chat=odpoved("zamitnuti", "Přímá"))
    assert klasifikace.rozhodni("Zprávy z Přímé", "Do dalšího kola jsme ale vybrali jiné.", "zamitnuto", model, "Přímá pojišťovna") \
        == (None, "zamitnuti", None)
