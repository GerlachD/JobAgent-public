from email.message import EmailMessage

import pytest

from kariera import nastaveni, posta, posta_klient

ZPRAVY = {
    "INBOX": {
        "11": (b"Message-ID: <a1@firma.example>\r\nDate: Mon, 14 Dec 2026 09:30:00 +0100\r\n"
               b"From: =?utf-8?q?Jana_Kr=C3=A1lov=C3=A1?= <hr@firma.example>\r\nTo: jana@example.com\r\n"
               b"Subject: =?utf-8?q?Pozv=C3=A1nka_na_pohovor?=\r\nIn-Reply-To: <o1@example.com>\r\n"
               b"Content-Type: text/plain; charset=utf-8\r\n\r\nDobry den, zveme vas.\r\n"),
        "12": (b"Message-ID: <a2@firma.example>\r\nDate: Tue, 15 Dec 2026 10:00:00 +0000\r\nFrom: info@jinde.example\r\n"
               b"To: jana@example.com\r\nSubject: Newsletter\r\nContent-Type: text/html; charset=utf-8\r\n\r\n<p>Ahoj</p>\r\n"),
    },
    "Sent": {},
}


class FalesnyImap:
    pripojeni = []

    def __init__(self, host, port, ssl_context=None, timeout=None):
        self.vybrana = None
        FalesnyImap.pripojeni.append((host, port))

    def login(self, user, heslo):
        assert (user, heslo) == ("jana@example.com", "heslo")

    def select(self, nazev, readonly=False):
        nazev = nazev.strip('"')
        if nazev not in ZPRAVY:
            return "NO", [b"no such folder"]
        self.vybrana = nazev
        return "OK", [str(len(ZPRAVY[nazev])).encode()]

    def uid(self, prikaz, *args):
        z = ZPRAVY[self.vybrana]
        if prikaz == "SEARCH":
            return "OK", [" ".join(sorted(z, key=int)).encode()]
        uids, co = args
        data = []
        for u in uids.split(","):
            if u in z:
                obsah = z[u].split(b"\r\n\r\n")[0] + b"\r\n\r\n" if "HEADER" in co else z[u]
                data += [(f"{u} (UID {u} BODY[] {{{len(obsah)}}}".encode(), obsah), b")"]
        return "OK", data

    def append(self, nazev, flags, datum, raw):
        ZPRAVY[nazev.strip('"')]["99"] = raw

    def logout(self):
        pass


class FalesneSmtp:
    odeslano = []

    def __init__(self, host, port, context=None, timeout=None):
        pass

    def login(self, user, heslo):
        pass

    def send_message(self, msg):
        FalesneSmtp.odeslano.append(msg)

    def quit(self):
        pass


@pytest.fixture
def imap(monkeypatch):
    monkeypatch.setattr(posta_klient.imaplib, "IMAP4_SSL", FalesnyImap)
    monkeypatch.setattr(posta_klient.smtplib, "SMTP_SSL", FalesneSmtp)
    nastaveni.uloz({"posta": {"imap_server": "imap.example", "smtp_server": "smtp.example", "uzivatel": "jana@example.com"}})
    nastaveni.uloz_tajne({"posta_heslo": "heslo"})


def test_obalky_jako_himalaya(imap):
    e = posta.nacti("Inbox", 50, run=posta_klient.run)
    assert [x["id"] for x in e] == ["12", "11"]
    assert e[1] == {"id": "11", "message-id": "a1@firma.example", "in-reply-to": ["o1@example.com"], "flags": [],
                    "subject": "Pozvánka na pohovor", "from": [{"name": "Jana Králová", "email": "hr@firma.example"}],
                    "to": [{"name": None, "email": "jana@example.com"}], "date": "2026-12-14T08:30:00Z"}


def test_cteni_textu_html_a_surove(imap):
    assert "zveme vas" in posta.uryvek("Inbox", "11", run=posta_klient.run)
    r = posta_klient.run(["himalaya", "message", "read", "-a", "x", "-m", "Inbox", "12"], text=True)
    assert r.returncode == 0 and "Subject: Newsletter" in r.stdout and "<p>Ahoj</p>" in r.stdout
    assert posta.surova("Inbox", "11", run=posta_klient.run).startswith(b"Message-ID: <a1@")


def test_odeslani_ulozi_kopii(imap):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "jana@example.com", "hr@firma.example", "Test"
    msg.set_content("Ahoj")
    r = posta_klient.run(["himalaya", "message", "send", "-a", "x"], input=msg.as_bytes())
    assert r.returncode == 0 and FalesneSmtp.odeslano[-1]["Subject"] == "Test" and "99" in ZPRAVY["Sent"]


def test_chyby_a_himalaya_backend(imap, monkeypatch):
    r = posta_klient.run(["himalaya", "--json", "envelope", "list", "-a", "x", "-m", "Neni", "-s", "5"], text=True)
    assert r.returncode == 1 and "Neni" in r.stderr
    nastaveni.uloz_tajne({"posta_heslo": ""})
    assert "heslo" in posta_klient.otestuj()["chyba"]
    volano = []
    monkeypatch.setattr(posta_klient.subprocess, "run", lambda args, **kw: volano.append(args) or "himalaya")
    nastaveni.uloz({"posta": {"backend": "himalaya"}})
    assert posta_klient.run(["himalaya", "message", "send"]) == "himalaya" and volano


def test_otestuj(imap):
    r = posta_klient.otestuj()
    assert r["ok"] is True and r["imap"] == "INBOX: 2 zpráv"


def test_utf7():
    assert posta_klient.utf7("Odeslané") == "Odeslan&AOk-"
    assert posta_klient.utf7("A&B") == "A&-B"
