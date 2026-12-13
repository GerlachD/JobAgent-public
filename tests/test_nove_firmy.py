from types import SimpleNamespace

from kariera import db, nove_firmy, posta


def obalka(mid, od, predmet, jmeno=None):
    return {"id": mid, "message-id": mid, "in-reply-to": [], "subject": predmet, "date": "2026-11-24T11:00:00Z",
            "from": [{"email": od, "name": jmeno}], "to": [{"email": posta.vlastni()}]}


def run_s(inbox):
    def run(args, **kw):
        if args[1] == "message":
            return SimpleNamespace(returncode=0, stdout="text", stderr="")
        slozka = args[args.index("-m") + 1]
        import json
        return SimpleNamespace(returncode=0, stdout=json.dumps({"envelopes": inbox if slozka == "Inbox" else []}), stderr="")
    return run


def databaze():
    conn = db.migrate(db.connect(":memory:"))
    conn.execute("INSERT INTO firmy (ico, nazev, web) VALUES ('27000001', 'Obzor Media, a.s.', 'https://www.obzormedia.example')")
    conn.commit()
    return conn


INBOX = [obalka("<1@x>", "tereza@obzormedia.example", "Úkol", "Tereza"),
         obalka("<2@x>", "tereza@obzormedia.example", "Teď už o vás víme"),
         obalka("<3@x>", "hr@neznama.cz", "Pozvánka na pohovor"),
         obalka("<4@x>", "info@obchod.cz", "Sleva 20 % na boty"),
         obalka("<5@x>", "kamarad@gmail.com", "Pohovor zítra?")]


def test_zachyti_jen_nabor_a_zname_firmy():
    conn = databaze()
    posta.synchronizuj(conn, run=run_s(INBOX))
    s = {f["domena"]: f for f in nove_firmy.seznam(conn)}
    assert set(s) == {"obzormedia.example", "neznama.cz"}
    assert s["obzormedia.example"]["pocet"] == 2 and s["obzormedia.example"]["ico"] == "27000001"
    posta.synchronizuj(conn, run=run_s(INBOX))  # opakovaně nic nezdvojí
    assert conn.execute("SELECT count(*) FROM neprirazene").fetchone()[0] == 3


def test_zalozeni_leadu_spáruje_maily():
    conn = databaze()
    posta.synchronizuj(conn, run=run_s(INBOX))
    oid = nove_firmy.zaloz_lead(conn, "obzormedia.example")
    o = conn.execute("SELECT ico, komu, stav, kanal FROM osloveni WHERE id = ?", (oid,)).fetchone()
    assert tuple(o) == ("27000001", "tereza@obzormedia.example", "jednani", "primo")
    posta.synchronizuj(conn, run=run_s(INBOX))
    assert conn.execute("SELECT count(*) FROM zpravy WHERE osloveni_id = ?", (oid,)).fetchone()[0] == 2
    assert [f["domena"] for f in nove_firmy.seznam(conn)] == ["neznama.cz"]


def test_nova_firma_bez_ico_a_ignorovani():
    conn = databaze()
    posta.synchronizuj(conn, run=run_s(INBOX))
    oid = nove_firmy.zaloz_lead(conn, "neznama.cz", "Neznámá s.r.o.")
    assert conn.execute("SELECT f.nazev FROM osloveni o JOIN firmy f USING (ico) WHERE o.id = ?", (oid,)).fetchone()[0] == "Neznámá s.r.o."
    conn2 = databaze()
    posta.synchronizuj(conn2, run=run_s(INBOX))
    nove_firmy.ignoruj(conn2, "neznama.cz")
    posta.synchronizuj(conn2, run=run_s(INBOX + [obalka("<6@x>", "hr@neznama.cz", "Další pohovor")]))
    assert [f["domena"] for f in nove_firmy.seznam(conn2)] == ["obzormedia.example"]


def test_ats_a_falesne_nabidky():
    conn = databaze()
    conn.execute("INSERT INTO firmy (ico, nazev) VALUES ('2', 'Kompas Consulting s.r.o.')")
    conn.execute("INSERT INTO osloveni (ico, komu, predmet, telo, stav, kolo) VALUES ('2', 'hr@kompasconsulting.example', 'x', 't', 'odeslano', 'k')")
    conn.commit()
    inbox = [obalka("<a@x>", "zuzana@kompasconsultingczechrepublic.teamtailor-mail.com", "Your Application", "Zuzana Kratka - Kompas Consulting Czech Republic"),
             obalka("<b@x>", "hr@talent.icims.eu", "Feedback on your application", "SoftNova"),
             obalka("<c@x>", "info@bankaxhypotecni.example", "Hypoteční zóna: Nabídka úrokové sazby")]
    posta.synchronizuj(conn, run=run_s(inbox))
    assert conn.execute("SELECT osloveni_id FROM zpravy").fetchone()[0] == 1
    assert nove_firmy.seznam(conn) == []


def test_nahled_mailu_bez_html_a_hlavicek():
    from kariera import nove_firmy
    surovy = ('[3] text/html (5.00 KiB)\nContent-Type: text/html; charset=utf-8 Content-Transfer-Encoding: base64\n'
              '<!DOCTYPE html><html><head><title>T</title><style>#a{padding:0}</style></head>'
              '<body><p>Dobrý&nbsp;den,</p><p>pozvánka na pohovor.</p></body></html>')
    assert nove_firmy._cisty(surovy) == "Dobrý den, pozvánka na pohovor."


def test_telo_zpravy_bez_hlavicek():
    from kariera import nove_firmy
    v = "From: a@b.cz\nSubject: X\n\n[3] text/html (1 KiB)\nContent-Type: text/html; charset=utf-8\n<p>Ahoj</p>\n<p>druhý</p>"
    assert nove_firmy.telo_zpravy(v) == "<p>Ahoj</p>\n<p>druhý</p>"


def test_telo_zpravy_bez_priloh():
    from kariera import nove_firmy
    v = "<p>Ahoj</p>\nContent-Type: image/png\nContent-Transfer-Encoding: base64\nContent-ID: logo.png"
    assert nove_firmy.telo_zpravy(v) == "<p>Ahoj</p>"
