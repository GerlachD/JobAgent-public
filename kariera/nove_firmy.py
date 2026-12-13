"""Náborové maily od firem, které v JobAgentu nemají lead (přihlášky mimo CRM).

posta.uloz() sem pošle každý příchozí mail, který nespároval. Uloží se jen ten, který vypadá
jako nábor (předmět) nebo přišel z domény firmy, kterou už evidujeme. V přehledu ho uživatel
buď založí jako lead (pak ho další synchronizace spáruje), nebo doménu ignoruje.
"""
import re

SCHEMA = """
CREATE TABLE IF NOT EXISTS neprirazene (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT UNIQUE,
    od TEXT NOT NULL,
    jmeno TEXT,
    domena TEXT NOT NULL,
    predmet TEXT,
    datum TEXT,
    ico TEXT REFERENCES firmy(ico),
    stav TEXT NOT NULL DEFAULT 'novy' CHECK (stav IN ('novy', 'zalozeno', 'ignorovano')),
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
NABOR = re.compile(r"pohovor|výběr|pozic|úkol|case|zadání|pracovní nabídk|nabídk\w* práce|kariér|životopis|\bcv\b|přihlášk|kandidát|"
                   r"spoluprác|recruit|interview|\bjob\b|\brole\b|\bkolo\b|setkání|schůzk|hiring|application", re.I)


def migrate(conn):
    conn.executescript(SCHEMA)
    if "uryvek" not in {r[1] for r in conn.execute("PRAGMA table_info(neprirazene)")}:
        conn.execute("ALTER TABLE neprirazene ADD COLUMN uryvek TEXT")  # začátek textu mailu pro náhled v přehledu
    if "telo" not in {r[1] for r in conn.execute("PRAGMA table_info(neprirazene)")}:
        conn.execute("ALTER TABLE neprirazene ADD COLUMN telo TEXT")  # celé tělo (HTML nebo text) pro popup s náhledem
    conn.commit()


def _koren(domena):
    """kariera.firma.cz → firma.cz (poslední dvě části, stačí pro české a běžné domény)."""
    return ".".join(domena.lower().split(".")[-2:])


def firma_podle_domeny(conn, domena):
    """IČO firmy, jejíž web nebo e-maily jsou na stejné doméně, nebo None."""
    k = _koren(domena)
    if not k:
        return None
    for r in conn.execute("SELECT ico, web, emaily FROM firmy WHERE web LIKE ? OR emaily LIKE ?", (f"%{k}%", f"%{k}%")):
        for kus in re.split(r"[\s,;/]+", f"{r['web'] or ''} {r['emaily'] or ''}"):
            host = kus.split("@")[-1].lower().removeprefix("https:").removeprefix("http:").strip("/").removeprefix("www.")
            if host.split("/")[0] and _koren(host.split("/")[0]) == k:
                return r["ico"]
    return None


def zachyt(conn, e, od, jmena, osobni_domeny, slozka="Inbox", run=None):
    """Uloží nespárovaný příchozí mail, pokud vypadá jako nábor. Vrací True, když ho uložil."""
    from kariera.posta import AUTOMAT, domena, je_ats
    # Maily z náborových systémů nesou adresu systému, ne firmy: lead podle nich zakládat nejde.
    adresa = next((a for a in od if domena(a) and domena(a) not in osobni_domeny and not je_ats(domena(a))), None)
    mid = e.get("message-id")
    if not adresa or not mid or AUTOMAT.search(e.get("subject") or ""):
        return False
    d = domena(adresa)
    if conn.execute("SELECT 1 FROM neprirazene WHERE message_id = ? OR (domena = ? AND stav = 'ignorovano')",
                    (mid, d)).fetchone():
        return False
    ico = firma_podle_domeny(conn, d)
    if not ico and not NABOR.search(e.get("subject") or ""):
        return False
    text, telo = _nahled(slozka, e.get("id"), run) if run else (None, None)
    conn.execute("INSERT INTO neprirazene (message_id, od, jmeno, domena, predmet, datum, ico, uryvek, telo)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (mid, adresa, next((j for j in jmena if j), None), d, e.get("subject"), e.get("date"), ico, text, telo))
    return True


def _cisty(surovy, delka=600):
    """Náhled z HTML mailu: bez hlavičky, stylů a značek, entity převedené na znaky."""
    import html
    t = re.sub(r"(?is)<(head|style|script|title)[^>]*>.*?</\1>|<!DOCTYPE[^>]*>", " ", surovy or "")
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"(?mi)^(From|To|Cc|Subject|Date|Reply-To|Content-[\w-]+):.*$|^\s*\[\d+\] [\w/.+-]+ \([^)]*\).*$", " ", t)  # hlavička, kterou himalaya vypíše nad text
    t = re.sub(r"Content-[\w-]+: [^\s;]+(;\s*[\w-]+=\S+)*", " ", " ".join(t.split()))
    return " ".join(t.split())[:delka] or None


def telo_zpravy(vystup):
    """Tělo z výstupu `himalaya message read`: bez hlavičky nad textem a bez značek MIME části."""
    radky = (vystup or "").splitlines()
    while radky and (not radky[0].strip() or re.match(r"(From|To|Cc|Bcc|Subject|Date|Reply-To):", radky[0])):
        radky.pop(0)
    t = "\n".join(l for l in radky if not re.match(r"\s*\[\d+\] [\w/.+-]+ \([^)]*\)\s*$", l))
    t = re.sub(r"^\s*(Content-[\w-]+: [^\s;]+(;\s*[\w-]+=\S+)*\s*)+", "", t)
    # Další části zprávy (obrázky, přílohy) himalaya vypíše jen jako hlavičky; náhled končí před nimi.
    return re.split(r"(?m)^\s*Content-Type: (?!text/)", t)[0].strip() or None


def _nahled(slozka, id_, run):
    """(krátký výtah, celé tělo). Výtah vzniká z celé zprávy: zkrácené HTML by nešlo očistit."""
    from kariera.posta import ucet
    r = run(["himalaya", "message", "read", "-a", ucet(), "-m", slozka, str(id_)], capture_output=True, text=True, timeout=60)
    return (_cisty(r.stdout), telo_zpravy(r.stdout)) if r.returncode == 0 else (None, None)


def maily(conn, domena):
    """Nové maily z domény pro popup, nejnovější první."""
    return [dict(r) for r in conn.execute(
        "SELECT id, od, jmeno, predmet, datum, telo, uryvek FROM neprirazene WHERE domena = ? AND stav = 'novy' ORDER BY datum DESC",
        (domena,))]


def doplnit_uryvky(conn, obalky, slozka, run):
    """Starším záznamům bez náhledu doplní začátek textu z obálek, které synchronizace právě načetla."""
    chybi = {r[0] for r in conn.execute("SELECT message_id FROM neprirazene WHERE stav = 'novy' AND (uryvek IS NULL OR telo IS NULL)")}
    for e in obalky:
        if e.get("message-id") in chybi:
            conn.execute("UPDATE neprirazene SET uryvek = ?, telo = ? WHERE message_id = ?",
                         (*_nahled(slozka, e.get("id"), run), e.get("message-id")))
    conn.commit()


def seznam(conn):
    """Domény s novými maily: jedna položka na doménu, nejnovější mail nahoře."""
    rows = [dict(r) for r in conn.execute(
        "SELECT n.domena, max(n.datum) AS datum, count(*) AS pocet, min(n.id) AS id,"
        " (SELECT predmet FROM neprirazene m WHERE m.domena = n.domena AND m.stav = 'novy' ORDER BY m.datum DESC LIMIT 1) AS predmet,"
        " (SELECT od FROM neprirazene m WHERE m.domena = n.domena AND m.stav = 'novy' ORDER BY m.datum DESC LIMIT 1) AS od,"
        " (SELECT jmeno FROM neprirazene m WHERE m.domena = n.domena AND m.stav = 'novy' ORDER BY m.datum DESC LIMIT 1) AS jmeno,"
        " (SELECT uryvek FROM neprirazene m WHERE m.domena = n.domena AND m.stav = 'novy' ORDER BY m.datum DESC LIMIT 1) AS uryvek,"
        " max(n.ico) AS ico, f.nazev"
        " FROM neprirazene n LEFT JOIN firmy f ON f.ico = n.ico WHERE n.stav = 'novy' GROUP BY n.domena ORDER BY datum DESC")]
    return rows


def zaloz_lead(conn, domena, nazev=None, stav="jednani"):
    """Založí lead (a případně firmu) pro doménu. Vrací id oslovení; maily spáruje další synchronizace."""
    rows = conn.execute("SELECT * FROM neprirazene WHERE domena = ? AND stav = 'novy' ORDER BY datum", (domena,)).fetchall()
    if not rows:
        raise ValueError("pro doménu nejsou žádné nové maily")
    ico = next((r["ico"] for r in rows if r["ico"]), None) or firma_podle_domeny(conn, domena)
    if not ico:
        ico = "mail:" + _koren(domena)
        conn.execute("INSERT OR IGNORE INTO firmy (ico, nazev, web, zdroj, poznamka) VALUES (?, ?, ?, 'posta', ?)",
                     (ico, (nazev or "").strip() or _koren(domena), _koren(domena),
                      "založeno z příchozí pošty, IČO doplňte"))
    posledni = rows[-1]
    cur = conn.execute(
        "INSERT INTO osloveni (ico, komu, predmet, telo, stav, odeslano, kolo, kanal) VALUES (?, ?, ?, ?, ?, ?, 'mimo-crm', 'primo')",
        (ico, posledni["od"], posledni["predmet"] or "Výběrové řízení",
         "Přihláška mimo JobAgenta. Lead založen z příchozí pošty.", stav, (rows[0]["datum"] or "")[:10] or None))
    conn.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, ?, 'lead založen z příchozí pošty')", (cur.lastrowid, stav))
    conn.execute("UPDATE neprirazene SET stav = 'zalozeno', ico = ? WHERE domena = ? AND stav = 'novy'", (ico, domena))
    conn.commit()
    return cur.lastrowid


def ignoruj(conn, domena):
    """Maily z domény už nenabízet (ani budoucí)."""
    conn.execute("UPDATE neprirazene SET stav = 'ignorovano' WHERE domena = ?", (domena,))
    conn.commit()
