import json
from types import SimpleNamespace

from kariera import db, posta


def obalka(mid, od, komu, predmet, reply=()):
    return {"message-id": mid, "in-reply-to": list(reply), "subject": predmet, "date": "2026-11-19T08:00:00Z",
            "from": [{"email": od}], "to": [{"email": komu}]}


def databaze():
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('1', 'DEX a.s.')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('1', 'hana.cerna@dex.example', 'PM', 't', 'odeslano', 'k')")
    conn.commit()
    return conn


def falesny_run(slozky):
    def run(args, **kw):
        if args[1] == "message":
            return SimpleNamespace(returncode=0, stdout="Od: x\n\nDěkujeme za zájem.", stderr="")
        slozka = args[args.index("-m") + 1]
        return SimpleNamespace(returncode=0, stdout=json.dumps({"envelopes": slozky.get(slozka, [])}), stderr="")
    return run


def test_navrhni_stav():
    assert posta.navrhni_stav("Re: pozvánka na pohovor") == "pohovor"
    assert posta.navrhni_stav("Bohužel jsme vybrali jiného kandidáta") == "zamitnuto"
    assert posta.navrhni_stav("Re: Projektový manažer") == "jednani"
    assert posta.navrhni_stav("Automatická odpověď: mimo kancelář") is None


def test_synchronizace_paruje_vlakno_a_domenu():
    conn = databaze()
    run = falesny_run({
        "sent": [obalka("<a@x>", posta.vlastni(), "hana.cerna@dex.example", "PM")],
        "Inbox": [obalka("<b@x>", "hana.cerna@dex.example", posta.vlastni(), "Re: PM", ["<a@x>"]),
                  obalka("<c@x>", "hr@dex.example", posta.vlastni(), "Pozvánka na pohovor"),
                  obalka("<d@x>", "info@jinde.cz", posta.vlastni(), "Newsletter")],
    })
    assert posta.synchronizuj(conn, run=run) == {"out": 1, "in": 2}
    assert conn.execute("SELECT message_id FROM osloveni").fetchone()[0] == "<a@x>"
    navrhy = [r[0] for r in conn.execute("SELECT navrh_stavu FROM zpravy WHERE smer = 'in' ORDER BY id")]
    assert navrhy == ["jednani", "pohovor"]


def test_opakovana_synchronizace_nic_nezdvoji():
    conn = databaze()
    run = falesny_run({"Inbox": [obalka("<b@x>", "hana.cerna@dex.example", posta.vlastni(), "Re: PM")]})
    posta.synchronizuj(conn, run=run)
    assert posta.synchronizuj(conn, run=run) == {"out": 0, "in": 0}


def test_stav_z_uryvku():
    assert posta.navrhni_stav("Re: PM", "Bohužel jsme pozici obsadili.") == "zamitnuto"


def test_uryvek_bez_hlavicek_a_citace():
    out = "Date: x\nFrom: a@b.cz\nSubject: Re\n\nDěkujeme, pozici jsme obsadili.\n\n-----Original Message-----\nRád se potkám na videohovoru."
    run = lambda args, **kw: SimpleNamespace(returncode=0, stdout=out, stderr="")
    assert posta.uryvek("Inbox", 1, run=run) == "Děkujeme, pozici jsme obsadili."


def test_hromadna_rozpozna_newsletter():
    from kariera import posta
    assert posta.hromadna(["pomuzeme@jobs.cz"], "44 nových nabídek práce")
    assert posta.hromadna(["jobs-noreply@linkedin.com"], "Auditex nabírá na pozici Consultant")
    assert not posta.hromadna(["eva.mala@auditex.example"], "Auditex - Zadání case study")


def test_navrh_stavu_sleduje_prubeh_vyberu():
    assert posta.navrhni_stav("Děkujeme za zaslaný životopis", "Dáme Vám vědět, jakmile posoudíme.", "odeslano") == "prijato"
    assert posta.navrhni_stav("Auditex - Zadání case study", "Posílám Vám zadání case study.", "pohovor") == "ukol"
    assert posta.navrhni_stav("Re: Addora AI case", "Děkuji za vypracování, koukneme na to a ozvu se.", "ukol") == "feedback"
    assert posta.navrhni_stav("Re: intro", "Díky za čas, ozveme se s dalšími kroky.", "pohovor") == "feedback"
    assert posta.navrhni_stav("Upozornění: Jan / Tomáš Intro", "", "pohovor") is None
    assert posta.navrhni_stav("Re: CV", "Posílám profil na pozici u Bankax.", "jednani") == "jednani"


def test_mail_z_naboroveho_systemu_podle_jmena_a_reply_to():
    conn = databaze()
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('2', 'VLCH Cargo a.s.')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('2', 'iveta@vltavachem.example', 'ERP', 't', 'odeslano', 'k')")
    conn.commit()
    jmeno = obalka("<t1@x>", "recruit@recruit.teamio.com", posta.vlastni(), "Analytik ERP")
    jmeno["from"][0]["name"] = "VLCH Cargo a.s."
    reply = obalka("<t2@x>", "recruit@recruit.teamio.com", posta.vlastni(), "Analytik ERP")
    reply["id"] = "7"

    def run(args, **kw):
        if "--raw" in args:
            return SimpleNamespace(returncode=0, stdout=b"Reply-To: Iveta <iveta@vltavachem.example>\r\nSubject: x\r\n\r\ntext", stderr=b"")
        return falesny_run({"Inbox": [jmeno, reply]})(args, **kw)

    assert posta.synchronizuj(conn, run=run)["in"] == 2
    assert [r[0] for r in conn.execute("SELECT osloveni_id FROM zpravy ORDER BY id")] == [2, 2]


def test_jmeno_firmy_bez_pravni_formy():
    assert posta.jmeno_firmy("VLCH Cargo a.s.") == posta.jmeno_firmy("VLCH Cargo, a. s.") == "vlch cargo"


def test_alias_teamia_paruje_firmu_podle_zkratky():
    """Odmítnutí od Kormoran Media (11. 12. 2026) propadlo: alias Teamia nesl firmu jen ve zkratce."""
    conn = databaze()
    for ico, nazev, komu in [("3", "Kormoran Media a.s.", "hr@kormoranmedia.example"),
                             ("4", "Vltava Life Insurance Services s.r.o.", "kariera@vltavalife.example"),
                             ("5", "Horizont Investments CEE, investiční společnost, a.s.", "hr.cee@horizont.example")]:
        conn.execute("INSERT INTO firmy (ico, nazev) VALUES (?, ?)", (ico, nazev))
        conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES (?, ?, 'PM', 't', 'odeslano', 'k')", (ico, komu))
    conn.commit()
    kormoran = obalka("<a1@x>", "jana.novakova.kormoranmedia.abc111@recruit.teamio.com", posta.vlastni(),
                      "Výběrové řízení na pozici Head of Analytics")
    kormoran["from"][0]["name"] = "Jana Nováková"
    vltava = obalka("<b1@x>", "eva.dvorakova.vltavalifeinsur.abc222@recruit.teamio.com", posta.vlastni(), "Pozvánka na online pohovor")
    # Horizont pojišťovna nemá lead: alias nesmí spárovat jinou firmu Horizont.
    horizont = obalka("<g1@x>", "petra.kralova.horizontpojistovnaas.abc333@recruit.teamio.com", posta.vlastni(),
                      "Výběrové řízení na pozici Digital Product Owner")
    assert posta.synchronizuj(conn, run=falesny_run({"Inbox": [kormoran, vltava, horizont]}))["in"] == 2
    assert [r[0] for r in conn.execute("SELECT ico FROM zpravy ORDER BY id")] == ["3", "4"]


def test_odmitnuti_kandidati_lepe_splnuji_pozadavky():
    text = ("S kolegy jsem prošla Váš životopis, ale nakonec jsme se rozhodli pozvat na pohovor uchazeče, "
            "kteří lépe splňují požadavky na vypsanou pozici.")
    assert posta.navrhni_stav("Výběrové řízení na pozici DIGITAL PRODUCT OWNER", text, "odeslano") == "zamitnuto"


def test_upozorneni_portalu_paruje_firmu_z_predmetu():
    """Zprávy od DataHrad chodily přes StartupJobs: odesílatel jobot@, firma jen v předmětu."""
    conn = databaze()
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('6', 'DataHrad s.r.o.')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('6', 'jana.novakova@datahrad.cz', 'PM', 't', 'pohovor', 'k')")
    conn.commit()
    zprava = obalka("<s1@x>", "jobot@startupjobs.cz", posta.vlastni(), "[StartupJobs] New message from DataHrad s.r.o.")
    zprava["from"][0]["name"] = "StartupJobs"
    cizi = obalka("<s2@x>", "jobot@startupjobs.cz", posta.vlastni(), "[StartupJobs] New message from Neznámá firma s.r.o.")
    assert posta.synchronizuj(conn, run=falesny_run({"Inbox": [zprava, cizi]}))["in"] == 1
    assert [r[0] for r in conn.execute("SELECT ico FROM zpravy")] == ["6"]


def test_naborar_z_firemni_adresy_paruje_lead_s_aliasem_teamia():
    """Poděkování od KORUNA přišlo z lucie.horakova@korunabank.example, lead má její alias na Teamiu."""
    conn = databaze()
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('7', 'KORUNA Money Bank')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES "
                 "('7', 'lucie.horakova.korunamoneybankas.abc444@recruit.teamio.com', 'AI', 't', 'odeslano', 'k')")
    conn.commit()
    koruna = obalka("<m1@x>", "lucie.horakova@korunabank.example", posta.vlastni(), "Děkujeme za projevený zájem o zaměstnání v KORUNA Money Bank")
    jiny = obalka("<m2@x>", "jan.novak@korunabank.example", posta.vlastni(), "Děkujeme za projevený zájem")
    assert posta.synchronizuj(conn, run=falesny_run({"Inbox": [koruna, jiny]}))["in"] == 1
    assert [r[0] for r in conn.execute("SELECT ico FROM zpravy")] == ["7"]


def test_uryvek_z_html_mailu_dekoduje_entity():
    html_mail = "<p>Dobr&yacute; den,<br>vybrali jsme jin&eacute; uchazeče, kteř&iacute; l&eacute;pe odpov&iacute;daj&iacute; potřeb&aacute;m.</p>"
    run = lambda args, **kw: SimpleNamespace(returncode=0, stdout=html_mail, stderr="")
    text = posta.uryvek("Inbox", "1", run=run)
    assert text == "Dobrý den, vybrali jsme jiné uchazeče, kteří lépe odpovídají potřebám."
    assert posta.navrhni_stav("Děkujeme za projevený zájem", text, "bez_odpovedi") == "zamitnuto"


def test_odpoved_z_noreply_naboroveho_systemu_neni_hromadna():
    """Odmítnutí FTMO, Apify a Trezoru (11/2026) přišla z no-reply@ashbyhq.com a skončila jako hromadná pošta."""
    assert not posta.hromadna(["no-reply@ashbyhq.com"], "Unfortunately, it didn't work out at FTMO")
    assert not posta.hromadna(["notifications@app.bamboohr.com"], "Datovka Product Manager for Campaign Systems")
    assert not posta.hromadna(["notifications@genovia.example"], "Thank you for applying at Genovia")
    assert posta.hromadna(["noreply@github.com"], "Run failed: CI")
    assert posta.hromadna(["jobalerts-noreply@linkedin.com"], "Nové pozice: Business Analyst")
    # Připomínka ze Seznam kalendáře na už domluvený pohovor není zpráva od firmy.
    assert posta.hromadna(["neodpovidat@seznam.cz"], "Upozornění: Pohovor TREFA: lektor")


def test_uryvek_html_mailu_bez_hlavicky_a_stylu():
    """Recruitis a Přímá posílají jen HTML: úryvek byl <!DOCTYPE html><head>… a odmítnutí se nepoznalo."""
    html_mail = ('<!DOCTYPE html><html><head><meta charset="utf-8"><style>body{color:#333}</style></head>'
                 "<body><p>Dobr&yacute; den, s politov&aacute;n&iacute;m V&aacute;m mus&iacute;me ozn&aacute;mit, "
                 "že jsme dali přednost jiným kandidátům.</p></body></html>")
    text = posta.uryvek("Inbox", "1", run=lambda args, **kw: SimpleNamespace(returncode=0, stdout=html_mail, stderr=""))
    assert text.startswith("Dobrý den, s politováním")
    assert "<" not in text and "color" not in text
    assert posta.navrhni_stav("Výběrové řízení", text) == "zamitnuto"


def test_kratky_nazev_firmy_z_predmetu_portalu():
    """„[StartupJobs] New message from Q17“: tříznakový název firmy se dřív vůbec neporovnával."""
    conn = databaze()
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('7', 'Q17')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('7', 'jana.novakova@q17.example', 'PM', 't', 'odeslano', 'k')")
    conn.commit()
    zprava = obalka("<k1@x>", "jobot@startupjobs.cz", posta.vlastni(), "[StartupJobs] New message from Q17")
    zprava["from"][0]["name"] = "StartupJobs"
    assert posta.synchronizuj(conn, run=falesny_run({"Inbox": [zprava]}))["in"] == 1
    assert conn.execute("SELECT ico FROM zpravy").fetchone()[0] == "7"


def test_nesparovany_mail_se_zkusi_znovu_i_mimo_poslednich_200():
    """Potvrzení od Sunlyst (16. 11.) se nespárovalo a z okna 200 obálek vypadlo dřív, než šlo spárovat."""
    conn = databaze()
    zprava = obalka("<r1@x>", "petra.svobodova.sunlystsolarsro.abc123@recruit.teamio.com", posta.vlastni(), "Potvrzení přijetí dokumentů")
    assert posta.synchronizuj(conn, run=falesny_run({"Inbox": [zprava]}))["in"] == 0
    assert conn.execute("SELECT count(*) FROM fronta_posty").fetchone()[0] == 1
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('8', 'Sunlyst Solar s.r.o.')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('8', 'hr@sunlyst.example', 'AI Lead', 't', 'odeslano', 'k')")
    conn.commit()
    # Mail už mezi posledními obálkami není; spáruje se z fronty a z fronty zmizí.
    assert posta.synchronizuj(conn, run=falesny_run({"Inbox": []}))["in"] == 1
    assert conn.execute("SELECT ico FROM zpravy").fetchone()[0] == "8"
    assert conn.execute("SELECT count(*) FROM fronta_posty").fetchone()[0] == 0
