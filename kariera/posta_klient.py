"""Mail access behind the himalaya command line interface.

The rest of the app calls run(["himalaya", ...]) the way it calls subprocess.run. With the setting
posta.backend == "himalaya" the call goes to the real himalaya; with "imap" (the default) it is
answered here over IMAP and SMTP with the account from the settings, in himalaya's output format:

  himalaya --json envelope list -a ACC -m FOLDER -s N   -> {"envelopes": [...]}, newest first
  himalaya message read [--raw] -a ACC -m FOLDER ID     -> headers, blank line, text part (or raw bytes)
  himalaya message send -a ACC   (message on stdin)     -> SMTP, then a copy into the sent folder

Folder "Inbox"/"INBOX" means posta.slozka_prijate and "sent" means posta.slozka_odeslane.
Envelope ids are IMAP UIDs. Reading never marks a message as seen (BODY.PEEK).
"""
import base64
import email
import email.header
import imaplib
import json
import re
import smtplib
import ssl
import subprocess
import time
from email import policy
from email.utils import getaddresses, parsedate_to_datetime
from datetime import timezone
from types import SimpleNamespace

from kariera import nastaveni

HLAVICKY = "(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID IN-REPLY-TO SUBJECT DATE FROM TO)])"


class Chyba(ValueError):
    pass


def _vysledek(kod, out, err, text):
    if text:
        out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
    else:
        out = out.encode("utf-8") if isinstance(out, str) else out
        err = err.encode("utf-8") if isinstance(err, str) else err
    return SimpleNamespace(returncode=kod, stdout=out, stderr=err)


def run(args, input=None, capture_output=True, text=False, timeout=None, **kw):
    """Drop-in for subprocess.run for himalaya commands."""
    if not args or args[0] != "himalaya" or nastaveni.hodnota("posta.backend") == "himalaya":
        return subprocess.run(args, input=input, capture_output=capture_output, text=text, timeout=timeout, **kw)
    try:
        return _vysledek(0, _prikaz(args[1:], input, timeout or 60), "", text)
    except (OSError, imaplib.IMAP4.error, smtplib.SMTPException, Chyba) as e:
        return _vysledek(1, "", f"imap: {e}", text)


def _argumenty(args):
    volby, poradi, i = {}, [], 0
    while i < len(args):
        a = args[i]
        if a in ("-a", "-m", "-s"):
            volby[a] = args[i + 1]
            i += 2
            continue
        poradi.append(a)
        i += 1
    return volby, [a for a in poradi if a != "--json"]


def _prikaz(args, vstup, timeout):
    volby, poradi = _argumenty(args)
    if poradi[:2] == ["envelope", "list"]:
        with Imap(timeout) as m:
            return json.dumps({"envelopes": m.obalky(volby.get("-m", "Inbox"), int(volby.get("-s", 50)))}, ensure_ascii=False)
    if poradi[:2] == ["message", "read"]:
        raw = "--raw" in poradi
        uid = [a for a in poradi[2:] if a != "--raw"][0]
        with Imap(timeout) as m:
            data = m.surova(volby.get("-m", "Inbox"), uid)
        return data if raw else citelna(data)
    if poradi[:2] == ["message", "send"]:
        odesli(vstup if isinstance(vstup, bytes) else (vstup or "").encode("utf-8"), timeout)
        return ""
    raise Chyba("nepodporovaný příkaz: " + " ".join(poradi))


def utf7(nazev):
    """Folder name in IMAP modified UTF-7 (RFC 3501)."""
    out, buf = [], []

    def flush():
        if buf:
            b = base64.b64encode("".join(buf).encode("utf-16-be")).decode().rstrip("=").replace("/", ",")
            out.append("&" + b + "-")
            buf.clear()
    for ch in nazev:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def slozka(nazev):
    p = nastaveni.nacti()["posta"]
    if nazev.lower() == "inbox":
        return p["slozka_prijate"]
    if nazev.lower() == "sent":
        return p["slozka_odeslane"]
    return nazev


def _q(nazev):
    return '"' + utf7(slozka(nazev)).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _adresy(hodnota):
    return [{"name": n or None, "email": a} for n, a in getaddresses([hodnota or ""]) if a]


def _id(hodnota):
    return (hodnota or "").strip().strip("<>")


def _datum(hodnota):
    try:
        d = parsedate_to_datetime(hodnota)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, IndexError):
        return None


def obalka(uid, hlavicka):
    h = email.message_from_bytes(hlavicka, policy=policy.compat32)

    def pole(k):
        v = h.get(k)
        if v is None:
            return ""
        try:
            return str(email.header.make_header(email.header.decode_header(v)))
        except (ValueError, LookupError, UnicodeError):
            return str(v)
    return {"id": uid, "message-id": _id(pole("Message-ID")), "in-reply-to": [_id(x) for x in pole("In-Reply-To").split()],
            "flags": [], "subject": " ".join(pole("Subject").split()), "from": _adresy(pole("From")),
            "to": _adresy(pole("To")), "date": _datum(pole("Date"))}


def citelna(raw):
    """Like `himalaya message read`: Date/From/To/Subject, blank line, the text (plain, else HTML)."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    hlavicka = "".join(f"{k}: {msg.get(k)}\n" for k in ("Date", "From", "To", "Subject") if msg.get(k))
    cast = msg.get_body(preferencelist=("plain", "html"))
    try:
        telo = cast.get_content() if cast else ""
    except (LookupError, ValueError):
        telo = (cast.get_payload(decode=True) or b"").decode("utf-8", "replace")
    return hlavicka + "\n" + telo


class Imap:
    def __init__(self, timeout=60):
        self.timeout = timeout

    def __enter__(self):
        p = nastaveni.nacti()["posta"]
        heslo = nastaveni.tajne()["posta_heslo"]
        if not (p["imap_server"] and p["uzivatel"] and heslo):
            raise Chyba("není nastavený IMAP server, uživatel nebo heslo")
        self.m = imaplib.IMAP4_SSL(p["imap_server"], p["imap_port"], ssl_context=ssl.create_default_context(),
                                   timeout=self.timeout)
        self.m.login(p["uzivatel"], heslo)
        return self

    def __exit__(self, *exc):
        try:
            self.m.logout()
        except (OSError, imaplib.IMAP4.error):
            pass

    def vyber(self, nazev):
        typ, data = self.m.select(_q(nazev), readonly=True)
        if typ != "OK":
            raise Chyba(f"složka {slozka(nazev)} neexistuje")
        return int(data[0] or 0)

    def obalky(self, nazev, pocet):
        self.vyber(nazev)
        typ, data = self.m.uid("SEARCH", None, "ALL")
        uids = (data[0] or b"").split()[-pocet:]
        if not uids:
            return []
        typ, data = self.m.uid("FETCH", b",".join(uids).decode(), HLAVICKY)
        vysledek = []
        for polozka in data:
            if isinstance(polozka, tuple):
                uid = re.search(rb"UID (\d+)", polozka[0])
                if uid:
                    vysledek.append(obalka(uid.group(1).decode(), polozka[1]))
        return sorted(vysledek, key=lambda e: int(e["id"]), reverse=True)

    def surova(self, nazev, uid):
        self.vyber(nazev)
        typ, data = self.m.uid("FETCH", str(uid), "(BODY.PEEK[])")
        for polozka in data or []:
            if isinstance(polozka, tuple):
                return polozka[1]
        raise Chyba(f"zpráva {uid} ve složce {slozka(nazev)} není")

    def uloz_odeslanou(self, raw):
        self.m.append(_q("sent"), "\\Seen", imaplib.Time2Internaldate(time.time()), raw)


def _smtp(timeout):
    p = nastaveni.nacti()["posta"]
    heslo = nastaveni.tajne()["posta_heslo"]
    if not (p["smtp_server"] and p["uzivatel"] and heslo):
        raise Chyba("není nastavený SMTP server, uživatel nebo heslo")
    ctx = ssl.create_default_context()
    if p["smtp_port"] == 465:
        s = smtplib.SMTP_SSL(p["smtp_server"], p["smtp_port"], context=ctx, timeout=timeout)
    else:
        s = smtplib.SMTP(p["smtp_server"], p["smtp_port"], timeout=timeout)
        s.starttls(context=ctx)
    s.login(p["uzivatel"], heslo)
    return s


def odesli(raw, timeout=60):
    msg = email.message_from_bytes(raw, policy=policy.default)
    s = _smtp(timeout)
    try:
        s.send_message(msg)
    finally:
        s.quit()
    if nastaveni.hodnota("posta.ulozit_do_odeslanych"):
        with Imap(timeout) as m:
            m.uloz_odeslanou(raw)


def otestuj(timeout=20):
    """Log in to IMAP and SMTP without sending anything, for the settings page."""
    vysledek = {"ok": False}
    try:
        with Imap(timeout) as m:
            vysledek["imap"] = f"{slozka('Inbox')}: {m.vyber('Inbox')} zpráv"
            m.vyber("sent")
        s = _smtp(timeout)
        s.quit()
        vysledek.update(ok=True, smtp="přihlášení v pořádku")
    except (OSError, imaplib.IMAP4.error, smtplib.SMTPException, Chyba) as e:
        vysledek["chyba"] = str(e)[:300]
    return vysledek
