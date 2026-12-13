"""Návrhy mailů: revize, test na vlastní adresu, schválení a odeslání přes himalaya."""
import re
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from kariera import nastaveni, posta_klient, profil

CV = "auto"  # nejnovější PDF v data/profil (profil.aktualni_cv), jen k prvnímu oslovení
UPRAVITELNE = ("komu", "predmet", "telo")


# Šablonová pole, která lokální model občas nechá v textu: [Jméno společnosti], {pozice}, <oblast>.
ZASTUPNE = re.compile(r"\[[^\]\n]{1,80}\]|\{[^}\n]{1,80}\}|<[^>@/\n]{1,40}>")


class Chyba(Exception):
    pass


def zastupne(*texty):
    """Zástupná pole v textech, každé jednou, v pořadí výskytu."""
    return list(dict.fromkeys(m for t in texty for m in ZASTUPNE.findall(t or "")))


def _bez_zastupnych(n):
    pole = zastupne(n["predmet"], n["telo"])
    if pole:
        raise Chyba("v textu zůstala nevyplněná pole " + ", ".join(pole) + "; doplňte je nebo návrh přegenerujte")


def upozorneni(n, profil_zmenen=None):
    """Varování k návrhu pro revizi: [{uroven: 'chyba'|'pozor', text}]."""
    v = []
    pole = zastupne(n["predmet"], n["telo"])
    if pole:
        v.append({"uroven": "chyba", "text": "Nevyplněná pole: " + ", ".join(pole) + ". Takhle návrh nejde schválit ani odeslat."})
    if profil_zmenen and (n["upraveno"] or n["vytvoreno"] or "") < profil_zmenen:
        v.append({"uroven": "pozor", "text": "Návrh vznikl před poslední úpravou profilu. Zkontrolujte dostupnost a fakta, nebo ho přegenerujte."})
    return v


def vytvor(conn, ico, komu, predmet, telo, autor="claude", kolo=None, inzerat_url=None):
    cur = conn.execute(
        "INSERT INTO navrhy (ico, inzerat_url, komu, predmet, telo, autor, kolo) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ico, inzerat_url, komu, predmet, telo, autor, kolo),
    )
    conn.commit()
    return cur.lastrowid


def nacti(conn, id_):
    r = conn.execute("SELECT * FROM navrhy WHERE id = ?", (id_,)).fetchone()
    if r is None:
        raise Chyba(f"návrh {id_} neexistuje")
    return r


def uprav(conn, id_, **pole):
    """Změní komu/předmět/text. Upravený návrh se vrací do revize a musí se znovu schválit."""
    n = nacti(conn, id_)
    if n["stav"] in ("odeslano", "zahozeno"):
        raise Chyba("odeslaný nebo zahozený návrh nejde upravit")
    pole = {k: v for k, v in pole.items() if k in UPRAVITELNE and v is not None}
    for k, v in pole.items():
        conn.execute(f"UPDATE navrhy SET {k} = ? WHERE id = ?", (v, id_))
    conn.execute("UPDATE navrhy SET stav = CASE WHEN stav = 'schvaleno' THEN 'k_revizi' ELSE stav END,"
                 " upraveno = datetime('now') WHERE id = ?", (id_,))
    conn.commit()


def zahod(conn, id_):
    if nacti(conn, id_)["stav"] == "odeslano":
        raise Chyba("odeslaný návrh nejde zahodit")
    conn.execute("UPDATE navrhy SET stav = 'zahozeno', upraveno = datetime('now') WHERE id = ?", (id_,))
    conn.commit()


def mime(n, komu, cv=CV):
    msg = EmailMessage()
    msg["From"] = nastaveni.odesilatel()
    msg["To"] = komu
    msg["Subject"] = n["predmet"]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=nastaveni.hodnota("ja.email").rpartition("@")[2] or "localhost")
    keys = n.keys()
    navaz = n["in_reply_to"] if "in_reply_to" in keys else None
    if navaz:
        msg["In-Reply-To"] = navaz
        msg["References"] = navaz
    msg.set_content(n["telo"])
    if cv == "auto":
        cv = profil.aktualni_cv() if ("druh" not in keys or n["druh"] == "osloveni") else None
    if cv and Path(cv).is_file():
        msg.add_attachment(Path(cv).read_bytes(), maintype="application", subtype="pdf", filename=Path(cv).name)
    return msg


def posli(msg, run):
    r = run(["himalaya", "message", "send", "-a", nastaveni.hodnota("posta.himalaya_ucet")], input=msg.as_bytes(), capture_output=True, timeout=120)
    if r.returncode != 0:
        raise Chyba("himalaya: " + (r.stderr or b"").decode(errors="ignore")[-300:])


def posli_test(conn, id_, run=posta_klient.run, cv=CV):
    """Pošle návrh na testovací adresu. Stav se mění na 'test'."""
    n = nacti(conn, id_)
    if n["stav"] in ("odeslano", "zahozeno"):
        raise Chyba("návrh už je odeslaný nebo zahozený")
    posli(mime(n, nastaveni.hodnota("ja.test_email"), cv), run)
    conn.execute("UPDATE navrhy SET stav = 'test', test_odeslan = datetime('now') WHERE id = ?", (id_,))
    conn.commit()


def schval(conn, id_):
    """Schválí návrh. V kole musí předtím odejít aspoň jeden test."""
    n = nacti(conn, id_)
    if n["stav"] not in ("k_revizi", "test"):
        raise Chyba(f"návrh ve stavu {n['stav']} nejde schválit")
    _bez_zastupnych(n)
    test = conn.execute("SELECT 1 FROM navrhy WHERE coalesce(kolo, '') = coalesce(?, '') AND test_odeslan IS NOT NULL",
                        (n["kolo"],)).fetchone()
    if not test:
        raise Chyba("v tomto kole ještě neodešel testovací mail")
    conn.execute("UPDATE navrhy SET stav = 'schvaleno', upraveno = datetime('now') WHERE id = ?", (id_,))
    conn.commit()


def odesli(conn, id_, run=posta_klient.run, cv=CV, dnes=None):
    """Odešle schválený návrh, zapíše oslovení s follow-upem za 7 dní a událost. Vrací id oslovení."""
    n = nacti(conn, id_)
    if n["stav"] != "schvaleno":
        raise Chyba("odeslat jde jen schválený návrh")
    _bez_zastupnych(n)
    if not n["ico"]:
        raise Chyba("návrh nemá firmu (IČO)")
    msg = mime(n, n["komu"], cv)
    posli(msg, run)
    dnes = dnes or date.today()
    if "osloveni_id" in n.keys() and n["osloveni_id"]:
        return _odesli_v_leadu(conn, n, msg, dnes)
    cur = conn.execute(
        "INSERT INTO osloveni (ico, inzerat_url, komu, predmet, telo, stav, odeslano, follow_up, kolo, message_id)"
        " VALUES (?, ?, ?, ?, ?, 'odeslano', ?, ?, ?, ?)",
        (n["ico"], n["inzerat_url"], n["komu"], n["predmet"], n["telo"], dnes.isoformat(),
         (dnes + timedelta(days=nastaveni.hodnota("osloveni.rozestup_dni"))).isoformat(), n["kolo"] or dnes.strftime("%Y-%m"), msg["Message-ID"]),
    )
    conn.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, 'odeslano', 'z CRM, návrh ' || ?)",
                 (cur.lastrowid, id_))
    conn.execute("UPDATE navrhy SET stav = 'odeslano', upraveno = datetime('now') WHERE id = ?", (id_,))
    conn.commit()
    return cur.lastrowid


def _odesli_v_leadu(conn, n, msg, dnes):
    """Follow-up nebo odpověď v existujícím leadu: zpráva do historie, žádné nové oslovení."""
    oid = n["osloveni_id"]
    conn.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, in_reply_to, od, komu, predmet, datum, uryvek, potvrzeno)"
                 " VALUES (?, ?, 'out', ?, ?, ?, ?, ?, ?, ?, 1)",
                 (oid, n["ico"], msg["Message-ID"], n["in_reply_to"], nastaveni.odesilatel(), n["komu"], n["predmet"],
                  dnes.isoformat(), n["telo"][:2000]))
    typ = n["druh"] if n["druh"] in ("follow_up", "rozlouceni") else "odpoved"
    popis = {"follow_up": "follow-up (2. mail ze 3)", "rozlouceni": "rozloučení (3. mail ze 3)", "odpoved": "odpověď"}[typ]
    conn.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, ?, ?)",
                 (oid, typ, popis + " odeslán z CRM, návrh " + str(n["id"])))
    if typ == "follow_up":
        # Pravidlo tří mailů: za týden přijde na řadu rozloučení.
        conn.execute("UPDATE osloveni SET sekvence = max(sekvence, 2), follow_up = ? WHERE id = ?",
                     ((dnes + timedelta(days=nastaveni.hodnota("osloveni.rozestup_dni"))).isoformat(), oid))
    elif typ == "rozlouceni":
        conn.execute("UPDATE osloveni SET sekvence = 3, follow_up = NULL,"
                     " stav = CASE WHEN stav IN ('odeslano', 'prijato') THEN 'bez_odpovedi' ELSE stav END WHERE id = ?", (oid,))
        conn.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, 'bez_odpovedi', 'konec sekvence tří mailů')", (oid,))
    conn.execute("UPDATE navrhy SET stav = 'odeslano', upraveno = datetime('now') WHERE id = ?", (n["id"],))
    conn.commit()
    return oid


def hromadne(conn, ids, akce, run=posta_klient.run, cv=CV, pauza=3.0):
    """Test nebo odeslání více návrhů. Odeslání neschválený návrh nejdřív schválí (pravidlo testu v kole platí).
    Chyba u jednoho návrhu ostatní nezastaví. Vrací [{id, ok, chyba?, osloveni_id?}]."""
    import time
    vysledky = []
    for i, id_ in enumerate(dict.fromkeys(int(x) for x in ids)):
        if i and pauza and akce != "zahodit":
            time.sleep(pauza)  # schránka na seznamu nemá ráda dávku mailů v jedné vteřině
        try:
            if akce == "zahodit":
                zahod(conn, id_)
                vysledky.append({"id": id_, "ok": True})
                continue
            if akce == "test":
                posli_test(conn, id_, run=run, cv=cv)
                vysledky.append({"id": id_, "ok": True})
                continue
            n = nacti(conn, id_)
            if "@" not in (n["komu"] or ""):
                raise Chyba("chybí adresát (Komu)")
            if n["stav"] in ("k_revizi", "test"):
                schval(conn, id_)
            vysledky.append({"id": id_, "ok": True, "osloveni_id": odesli(conn, id_, run=run, cv=cv)})
        except Chyba as e:
            vysledky.append({"id": id_, "ok": False, "chyba": str(e)})
    return vysledky
