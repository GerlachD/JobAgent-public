"""Jednorázový import pracovních konverzací z pošty jako leadů (osloveni + zpravy)."""
import json
import re
from pathlib import Path

from kariera import posta, posta_klient

LEADY = Path(__file__).resolve().parent.parent / "data" / "historie" / "leady.json"
KOLO = "posta-historie"
SMETI = re.compile(r"^\s*(<|BEGIN:VCALENDAR|!\[\])", re.I)


def _seda(e):
    return " ".join(posta.adresy(e.get("from")) + posta.adresy(e.get("to"))) + " " + (e.get("subject") or "")


def vyber(lead, obalky, od):
    """Vrátí [(slozka, obalka)] patřící k leadu od data `od`, seřazené podle data."""
    jen = re.compile(lead["jen"], re.I) if lead.get("jen") else None
    bez = re.compile(lead["bez"], re.I) if lead.get("bez") else None
    out = []
    for slozka, E in obalky.items():
        for e in E:
            if (e.get("date") or "") < od:
                continue
            s, subj = _seda(e).lower(), e.get("subject") or ""
            if not any(k.lower() in s for k in lead["match"]):
                continue
            if slozka == "Inbox" and posta.hromadna(posta.adresy(e.get("from")), subj):
                continue
            if (jen and not jen.search(subj)) or (bez and bez.search(subj)):
                continue
            out.append((slozka, e))
    return sorted(out, key=lambda x: x[1]["date"])


def importuj(conn, obalky, od, leady=None, run=posta_klient.run):
    """Založí firmu, oslovení a zprávy pro každý lead; už importované přeskočí. Vrací počty."""
    leady = leady or json.loads(LEADY.read_text(encoding="utf-8"))
    n = {"leady": 0, "zpravy": 0}
    for l in leady:
        ico = "posta:" + l["klic"]
        if conn.execute("SELECT 1 FROM osloveni WHERE ico = ? AND kolo = ?", (ico, KOLO)).fetchone():
            continue
        zpr = vyber(l, obalky, od)
        if not zpr:
            continue
        protistrana = ""
        for slozka, e in zpr:
            adr = [a for a in posta.adresy(e.get("to") if slozka == "sent" else e.get("from")) if a != posta.vlastni()]
            lidske = [a for a in adr if not re.search(r"no.?reply|do_not_reply|neodpovidat|jobot|scheduler|myworkday|workday", a)]
            if lidske:
                protistrana = lidske[0]
                break
        prvni = zpr[0][1]
        conn.execute("INSERT INTO firmy (ico, nazev, zdroj, poznamka) VALUES (?, ?, 'pošta', ?) ON CONFLICT(ico) DO NOTHING",
                     (ico, l["nazev"], l.get("poznamka")))
        cur = conn.execute(
            "INSERT INTO osloveni (ico, komu, predmet, telo, stav, odeslano, kolo, kanal, poznamka) VALUES (?, ?, ?, ?, ?, ?, ?, 'email', ?)",
            (ico, protistrana or "(neznámá adresa)", f"{l['pozice']}", "(převzato z pošty, texty jsou v historii)",
             l["stav"], prvni["date"][:10], KOLO, l.get("poznamka")))
        oid = cur.lastrowid
        for slozka, e in zpr:
            mid = e.get("message-id")
            if not mid or conn.execute("SELECT 1 FROM zpravy WHERE message_id = ?", (mid,)).fetchone():
                continue
            text = posta.uryvek("Inbox" if slozka == "Inbox" else "sent", e.get("id"), run=run)
            if SMETI.match(text):
                text = ""
            conn.execute(
                "INSERT INTO zpravy (osloveni_id, ico, smer, message_id, in_reply_to, od, komu, predmet, datum, uryvek, potvrzeno)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                (oid, ico, "out" if slozka == "sent" else "in", mid, ",".join(e.get("in-reply-to") or []),
                 ",".join(posta.adresy(e.get("from"))), ",".join(posta.adresy(e.get("to"))), e.get("subject"), e.get("date"), text))
            n["zpravy"] += 1
        conn.execute("INSERT INTO udalosti (osloveni_id, datum, typ, text) VALUES (?, datetime('now'), ?, ?)",
                     (oid, l["stav"], "převzato z historie pošty" + (": " + l["poznamka"] if l.get("poznamka") else "")))
        n["leady"] += 1
    conn.commit()
    return n
