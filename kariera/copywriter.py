"""Návrhy komunikace od skillsetu copywriter (skillsety/copywriter/SKILL.md, model z Nastavení).

zadej() založí úkol ve stavu „ceka“. synchronizuj() (pracovník na pozadí i `kariera sync`) vezme čekající
úkoly, zavolá model a hotový text uloží jako návrh k revizi. Copywriter nic neodesílá; podpis a příloha
CV doplňuje aplikace.
"""
import re

from kariera import llm, nastaveni, navrhy, profil, skillsety

DRUHY = {"osloveni": "První oslovení firmy", "follow_up": "Follow-up po oslovení bez odpovědi",
         "odpoved": "Odpověď na zprávu firmy", "rozlouceni": "Rozloučení, třetí a poslední mail bez odpovědi"}
# Pravidlo tří mailů: první oslovení, po 7 dnech follow-up, po dalších 7 dnech rozloučení, pak konec.
SEKVENCE = {1: "follow_up", 2: "rozlouceni"}
MAX_BEZI = 2  # kolik automatických úkolů copywritera smí čekat najednou
NA_SYNC = 2  # kolik návrhů napíše jedna synchronizace
ZASEKNUTO_MIN = 30  # úkol „bezi“ déle než tohle (pád procesu) se vrátí do fronty
JAZYKY = {"cs": "česky", "en": "anglicky", "sk": "slovensky"}
ZASTUPNE = re.compile(r"\[[^\]\n]+\]")


def podpis():
    """Signature from settings: the custom one, or name, phone, e-mail and links."""
    ja = nastaveni.nacti()["ja"]
    if ja["podpis"].strip():
        return ja["podpis"].strip()
    radky = [ja["jmeno"], " | ".join(x for x in (ja["telefon"], ja["email"]) if x),
             " | ".join(x for x in (ja["web"], ja["linkedin"]) if x)]
    return "S pozdravem\n\n" + "\n".join(r for r in radky if r)


SCHEMA = """
CREATE TABLE IF NOT EXISTS copy_ukoly (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    druh TEXT NOT NULL CHECK (druh IN ('osloveni', 'follow_up', 'odpoved', 'rozlouceni')),
    ico TEXT REFERENCES firmy(ico),
    osloveni_id INTEGER REFERENCES osloveni(id),
    zprava_id INTEGER REFERENCES zpravy(id),
    pokyn TEXT,
    auto INTEGER NOT NULL DEFAULT 0,
    job_id TEXT,
    stav TEXT NOT NULL DEFAULT 'ceka' CHECK (stav IN ('ceka', 'bezi', 'hotovo', 'chyba')),
    chyba TEXT,
    navrh_id INTEGER REFERENCES navrhy(id),
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
NAVRHY_SLOUPCE = [("druh", "TEXT NOT NULL DEFAULT 'osloveni'"), ("osloveni_id", "INTEGER"), ("in_reply_to", "TEXT")]

DELKY = {"osloveni": "Délka 120 až 180 slov. Na konci navrhni krátký hovor nebo schůzku.",
         "follow_up": ("Délka 50 až 90 slov. Zdvořile připomeň první mail a přidej jednu věc, kterou první mail neřekl: "
                       "z profil.md nebo cv.txt, nebo vazbu na inzerát. Když žádnou nemáš, napiš jen krátké připomenutí. Bez výčitek."),
         "odpoved": "Odpověz přesně na to, co firma napsala (termín, dotaz, podklady). Délka podle potřeby, stručně.",
         "rozlouceni": ("Délka 40 až 70 slov. Je to třetí a poslední mail: řekni, že už nebudeš psát, nech dveře "
                        "otevřené pro budoucí projekty, poděkuj. Bez tlaku, bez výčitek, nic nového neopakuj.")}
class Chyba(Exception):
    pass


def migrate(conn):
    stare = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'copy_ukoly'").fetchone()
    if stare and "'rozlouceni'" not in stare[0]:
        # Starší tabulka nezná rozloučení ani sloupec auto: přestavět a data převzít.
        sloupce = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(copy_ukoly)"))
        conn.execute("ALTER TABLE copy_ukoly RENAME TO copy_ukoly_stare")
        conn.executescript(SCHEMA)
        conn.execute(f"INSERT INTO copy_ukoly ({sloupce}) SELECT {sloupce} FROM copy_ukoly_stare")
        conn.execute("DROP TABLE copy_ukoly_stare")
    conn.executescript(SCHEMA)
    sloupce = {r[1] for r in conn.execute("PRAGMA table_info(copy_ukoly)")}
    if "nahrazuje" not in sloupce:
        conn.execute("ALTER TABLE copy_ukoly ADD COLUMN nahrazuje INTEGER")  # přegenerování: id návrhu, který nová verze nahradí
    if "zacato" not in sloupce:
        conn.execute("ALTER TABLE copy_ukoly ADD COLUMN zacato TEXT")
    mame = {r[1] for r in conn.execute("PRAGMA table_info(navrhy)")}
    for jmeno, typ in NAVRHY_SLOUPCE:
        if jmeno not in mame:
            conn.execute(f"ALTER TABLE navrhy ADD COLUMN {jmeno} {typ}")
    conn.commit()


def _zkrat(text, n=1500):
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + " …"


def podklady(conn, u):
    """Markdown s firmou, inzeráty, komunikací a pokynem pro jeden úkol."""
    f = conn.execute("SELECT * FROM firmy WHERE ico = ?", (u["ico"],)).fetchone()
    radky = [f"# Podklady: {DRUHY[u['druh']]}", ""]
    if f:
        radky += ["## Firma", f"- Název: {f['nazev']}", f"- IČO: {f['ico']}"]
        for k, popis in (("web", "Web"), ("velikost", "Velikost"), ("kontakt_osoba", "Kontaktní osoba"),
                         ("poznamka", "Poznámka"), ("fit", "Shoda s profilem (%)")):
            if f[k]:
                radky.append(f"- {popis}: {f[k]}")
        inz = conn.execute("SELECT pozice, url FROM inzeraty WHERE ico = ? AND vyrazeno IS NULL ORDER BY naposledy_videno DESC LIMIT 5",
                           (u["ico"],)).fetchall()
        if inz:
            radky += ["", "## Inzeráty firmy"] + [f"- {r['pozice']} ({r['url']})" for r in inz]
    if u["osloveni_id"]:
        o = conn.execute("SELECT * FROM osloveni WHERE id = ?", (u["osloveni_id"],)).fetchone()
        radky += ["", "## Dosavadní komunikace", f"Stav leadu: {o['stav']}, první mail odeslán {o['odeslano']}.", "",
                  f"### Odeslaný první mail: {o['predmet']}", _zkrat(o["telo"])]
        for z in conn.execute("SELECT * FROM zpravy WHERE osloveni_id = ? ORDER BY datum", (u["osloveni_id"],)):
            kdo = "Přišlo od " + (z["od"] or "firmy") if z["smer"] == "in" else "Odešlo"
            radky += ["", f"### {kdo}, {z['datum']}: {z['predmet']}", _zkrat(z["uryvek"])]
    if u["zprava_id"]:
        z = conn.execute("SELECT * FROM zpravy WHERE id = ?", (u["zprava_id"],)).fetchone()
        radky += ["", "## Zpráva, na kterou odpovídáš", f"Od: {z['od']}, {z['datum']}", f"Předmět: {z['predmet']}",
                  _zkrat(z["uryvek"], 4000)]
    radky += ["", "## Pokyn uživatele", (u["pokyn"] or "").strip() or "(bez dalšího pokynu)"]
    return "\n".join(radky) + "\n"


def zadej(conn, druh, ico=None, osloveni_id=None, zprava_id=None, pokyn="",
          slozka_profilu=profil.PROFIL, auto=False, nahrazuje=None):
    """Založí úkol copywritera ve frontě (stav „ceka“). Vrací id úkolu."""
    if druh not in DRUHY:
        raise Chyba("neznámý druh návrhu " + str(druh))
    if druh != "osloveni" and not osloveni_id:
        raise Chyba("follow-up a odpověď potřebují lead")
    if osloveni_id:
        o = conn.execute("SELECT ico FROM osloveni WHERE id = ?", (osloveni_id,)).fetchone()
        if not o:
            raise Chyba("lead neexistuje")
        ico = o["ico"]
    if druh == "odpoved" and not zprava_id:
        zprava_id = (conn.execute("SELECT id FROM zpravy WHERE osloveni_id = ? AND smer = 'in' ORDER BY datum DESC LIMIT 1",
                                  (osloveni_id,)).fetchone() or [None])[0]
        if not zprava_id:
            raise Chyba("lead nemá žádnou příchozí zprávu, na kterou odpovědět")
    if not ico or not conn.execute("SELECT 1 FROM firmy WHERE ico = ?", (ico,)).fetchone():
        raise Chyba("firma neexistuje")
    if not profil.cti("profil", slozka_profilu).strip() and not profil.cti("cv", slozka_profilu).strip():
        raise Chyba("nejdřív nahrajte životopis nebo vyplňte profil")
    cur = conn.execute("INSERT INTO copy_ukoly (druh, ico, osloveni_id, zprava_id, pokyn, auto, nahrazuje)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?)", (druh, ico, osloveni_id, zprava_id, pokyn, 1 if auto else 0, nahrazuje))
    conn.commit()
    return cur.lastrowid


def napis(conn, u, chat=None, slozka_profilu=profil.PROFIL):
    """Zavolá model se skillsetem copywriter a vrátí upravený (předmět, text). llm.Busy nechá na příště."""
    chat = chat or (lambda p, **kw: llm.chat(p, skillset="copywriter", **kw))
    nast = nastaveni.nacti()
    text = skillsety.prompt("copywriter").format(
        druh_text=DRUHY[u["druh"]].lower(), delka=DELKY[u["druh"]], uchazec=nast["ja"]["jmeno"] or "uchazeč",
        jazyk=JAZYKY.get(nast["osloveni"]["jazyk"], nast["osloveni"]["jazyk"]),
        pravidla_stylu=nast["osloveni"]["pravidla_stylu"].strip() or "Žádná další pravidla.",
        podklady=podklady(conn, u), profil=profil.cti("profil", slozka_profilu) or "(profil nevyplněn)",
        cv=profil.cti("cv", slozka_profilu) or "(životopis nenahrán)")
    return precti_vystup(chat(text, max_tokens=1500))


def precti_vystup(odpoved):
    """Předmět a text z odpovědi modelu (řádek „Předmět:“, prázdný řádek, text) s kontrolou kvality."""
    odpoved = re.sub(r"(?s)^.*?(?=Předmět:)", "", (odpoved or "").strip(), count=1)  # úvod před mailem pryč
    hlava, _, telo = odpoved.strip().partition("\n")
    if not hlava.lower().startswith("předmět:") or not hlava.split(":", 1)[1].strip():
        raise Chyba("model nevrátil řádek Předmět:")
    predmet, telo = uprav_text(hlava.split(":", 1)[1], telo)
    if len(telo.split()) < 25:
        raise Chyba("text od modelu je moc krátký")
    zastupne = ZASTUPNE.findall(predmet + "\n" + telo)
    if zastupne:
        raise Chyba("v textu zůstala zástupná pole k doplnění: " + ", ".join(zastupne))
    return predmet, telo


def _komu(conn, u):
    if u["zprava_id"]:
        od = conn.execute("SELECT od FROM zpravy WHERE id = ?", (u["zprava_id"],)).fetchone()[0]
        if od:
            return od
    if u["osloveni_id"]:
        return conn.execute("SELECT komu FROM osloveni WHERE id = ?", (u["osloveni_id"],)).fetchone()[0]
    emaily = conn.execute("SELECT emaily FROM firmy WHERE ico = ?", (u["ico"],)).fetchone()[0] or ""
    return next((e.strip() for e in emaily.replace(";", ",").split(",") if "@" in e), "")


def _navaz(conn, u):
    """Message-ID, na který návrh odpovídá (zpráva firmy, u follow-upu náš první mail)."""
    if u["zprava_id"]:
        return conn.execute("SELECT message_id FROM zpravy WHERE id = ?", (u["zprava_id"],)).fetchone()[0]
    if u["osloveni_id"]:
        return conn.execute("SELECT message_id FROM osloveni WHERE id = ?", (u["osloveni_id"],)).fetchone()[0]
    return None


POMLCKA = re.compile(r"\s*[–—]\s*|\s+-\s+")
OSLOVENI = re.compile(r"^(Dobrý den|Dobrý večer|Vážen|Ahoj|Zdravím)", re.I)


def uprav_text(predmet, telo):
    """Opraví, co lokální model opakovaně kazí: pomlčky, chybějící oslovení, poznámky o počtu slov."""
    predmet = POMLCKA.sub(", ", predmet.strip()).strip(" ,")
    radky = [r for r in telo.strip().splitlines() if not re.match(r"\s*\(?počet slov", r, re.I)]
    telo = POMLCKA.sub(", ", "\n".join(radky)).strip()
    if not OSLOVENI.match(telo):
        telo = "Dobrý den,\n\n" + telo[:1].upper() + telo[1:]
    return predmet, telo


def prevezmi(conn, u, predmet, telo):
    """Z hotového textu založí návrh k revizi a úkol uzavře. Vrací id návrhu."""
    if u["druh"] != "osloveni" and u["osloveni_id"] and not predmet.lower().startswith("re:"):
        puvodni = conn.execute("SELECT predmet FROM zpravy WHERE id = ?", (u["zprava_id"],)).fetchone() if u["zprava_id"] else None
        zaklad = (puvodni[0] if puvodni and puvodni[0] else
                  conn.execute("SELECT predmet FROM osloveni WHERE id = ?", (u["osloveni_id"],)).fetchone()[0])
        predmet = zaklad if zaklad.lower().startswith("re:") else "Re: " + zaklad
    stary = None
    if u["nahrazuje"]:
        stary = conn.execute("SELECT * FROM navrhy WHERE id = ?", (u["nahrazuje"],)).fetchone()
    komu = _komu(conn, u)
    if stary and "@" not in (komu or "") and "@" in (stary["komu"] or ""):
        komu = stary["komu"]  # adresu doplněnou ručně ve staré verzi neztratit
    nid = navrhy.vytvor(conn, u["ico"], komu, predmet, telo + "\n\n" + podpis(), autor="agent")
    if stary and stary["stav"] in ("k_revizi", "test", "schvaleno"):
        navrhy.zahod(conn, stary["id"])
    conn.execute("UPDATE navrhy SET druh = ?, osloveni_id = ?, in_reply_to = ? WHERE id = ?",
                 (u["druh"], u["osloveni_id"], _navaz(conn, u), nid))
    conn.execute("UPDATE copy_ukoly SET stav = 'hotovo', navrh_id = ?, chyba = NULL WHERE id = ?", (nid, u["id"]))
    conn.commit()
    return nid


def synchronizuj(conn, chat=None, slozka_profilu=profil.PROFIL, limit=NA_SYNC):
    """Napíše až `limit` čekajících návrhů. Obsazený nebo nenastavený model nechá úkoly ve frontě. Vrací počet nových."""
    conn.execute("UPDATE copy_ukoly SET stav = 'ceka' WHERE stav = 'bezi' AND zacato < datetime('now', ?)",
                 (f"-{ZASEKNUTO_MIN} minutes",))
    conn.commit()
    nove = 0
    for u in conn.execute("SELECT * FROM copy_ukoly WHERE stav = 'ceka' ORDER BY id LIMIT ?", (limit,)).fetchall():
        # Synchronizaci spouští pracovník webu i plánovaný sync; úkol píše jen ten, kdo ho první přepne.
        if conn.execute("UPDATE copy_ukoly SET stav = 'bezi', zacato = datetime('now') WHERE id = ? AND stav = 'ceka'",
                        (u["id"],)).rowcount == 0:
            continue
        conn.commit()
        try:
            predmet, telo = napis(conn, u, chat=chat, slozka_profilu=slozka_profilu)
            prevezmi(conn, u, predmet, telo)
            nove += 1
        except llm.Busy as e:
            conn.execute("UPDATE copy_ukoly SET stav = 'ceka', chyba = ? WHERE id = ?",
                         (str(e)[:300] if isinstance(e, llm.NeniNastaveno) else None, u["id"]))
            conn.commit()
            break
        except Chyba as e:
            conn.execute("UPDATE copy_ukoly SET stav = 'chyba', chyba = ? WHERE id = ?", (str(e)[:300], u["id"]))
            conn.commit()
    return nove


def firma_odpovedela(conn, o):
    """True, když po našem posledním mailu přišla od firmy skutečná odpověď (ne automat ani potvrzení přijetí)."""
    from kariera import posta
    posledni = conn.execute("SELECT max(datum) FROM zpravy WHERE osloveni_id = ? AND smer = 'out'", (o["id"],)).fetchone()[0]
    od = max(filter(None, [posledni, o["odeslano"]]), default="")
    for z in conn.execute("SELECT predmet, navrh_stavu FROM zpravy WHERE osloveni_id = ? AND smer = 'in' AND datum >= ?",
                          (o["id"], od)):
        if not posta.AUTOMAT.search(z["predmet"] or "") and z["navrh_stavu"] != "prijato":
            return True
    return False


def ke_sekvenci(conn, dnes):
    """Leady, kterým podle pravidla tří mailů dnes patří follow-up nebo rozloučení: [(řádek, druh)]."""
    vysledek = []
    for o in conn.execute("SELECT * FROM osloveni WHERE stav IN ('odeslano', 'prijato') AND vyrazeno IS NULL"
                          " AND follow_up IS NOT NULL AND follow_up <= ? AND sekvence < 3 AND kanal = 'email' ORDER BY follow_up",
                          (dnes,)).fetchall():
        druh = SEKVENCE[o["sekvence"]]
        # Každý krok se zadá automaticky jen jednou: zahozený nebo neúspěšný návrh se znovu nezakládá,
        # další pokus spustí uživatel tlačítkem v detailu leadu.
        uz_bylo = conn.execute("SELECT 1 FROM copy_ukoly WHERE osloveni_id = ? AND druh = ?"
                               " UNION SELECT 1 FROM navrhy WHERE osloveni_id = ? AND druh = ?",
                               (o["id"], druh, o["id"], druh)).fetchone()
        if not uz_bylo and not firma_odpovedela(conn, o):
            vysledek.append((o, druh))
    return vysledek


def auto_navrhy(conn, dnes=None, slozka_profilu=profil.PROFIL):
    """Zadá copywriterovi splatné kroky sekvence, nejvýš MAX_BEZI najednou. Nic neodesílá. Vrací id úkolů."""
    from datetime import date
    dnes = dnes or date.today().isoformat()
    volno = MAX_BEZI - conn.execute("SELECT count(*) FROM copy_ukoly WHERE auto = 1 AND stav IN ('ceka', 'bezi')").fetchone()[0]
    zadane = []
    for o, druh in ke_sekvenci(conn, dnes)[:max(volno, 0)]:
        try:
            zadane.append(zadej(conn, druh, osloveni_id=o["id"], slozka_profilu=slozka_profilu, auto=True))
        except Chyba:
            break  # profil chybí; zkusí se při další synchronizaci
    return zadane


def seznam(conn):
    return [dict(r) for r in conn.execute(
        "SELECT u.id, u.druh, u.auto, u.ico, f.nazev, u.osloveni_id, u.stav, u.chyba, u.navrh_id, u.nahrazuje, u.vytvoreno"
        " FROM copy_ukoly u LEFT JOIN firmy f USING (ico)"
        " WHERE u.stav IN ('ceka', 'bezi', 'chyba') OR u.vytvoreno >= datetime('now', '-1 day') ORDER BY u.id DESC LIMIT 30")]
