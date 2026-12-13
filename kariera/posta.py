"""Načte obálky z pošty přes himalaya, spáruje je s osloveními a navrhne stav."""
import json
import re

from kariera import nastaveni, posta_klient


def ucet():
    """Himalaya account name from settings."""
    return nastaveni.hodnota("posta.himalaya_ucet")


def vlastni():
    """The user's own address from settings, lower case."""
    return nastaveni.hodnota("ja.email").lower()
OBECNE_DOMENY = {"gmail.com", "seznam.cz", "email.cz", "centrum.cz", "outlook.com", "teamio.com", "recruit.teamio.com", "jobs.cz",
                 "myworkday.com", "otp.workday.com", "recruitis.io", "startupjobs.cz", "linkedin.com", "jobstack.it"}

# Adresy, ze kterých náborový systém posílá za všechny firmy (system@recruitis.io, noreply@teamio.com…).
SYSTEMOVA = re.compile(r"(system|no-?reply|do-?not-?reply|notifications?|info|jobs|kariera|careers|hr|recruit\w*)@", re.I)
POHOVOR = re.compile(r"pohovor|schůzk|interview|pozvánk|invitation|setkání|oťukávačk|\bcall\b|zavolal|termín (pohovoru|schůzky|setkání)|byste[^.]{0,30}čas", re.I)
ZAMITNUTO = re.compile(r"bohužel|nepokrač|neúspěš|zamít|obsazen|uzavřen|nemáme volnou|jiného kandidát|jiným(i)? kandidát|pokračovat s jiným|jiné zájemce|hodně štěstí|více odpovídal|lépe (splňuj|odpovíd|vyhovuj)|unfortunately"
                       r"|regret to inform|not (to )?(move|moving) forward|not be moving|not been successful|not (be )?progressing"
                       r"|pursue other candidates|isn't a fit|didn't work out|nepostupujete|dali přednost", re.I)
HLAVICKA = re.compile(r"^(Content-[A-Za-z-]+|MIME-Version|Date|From|To|Cc|Subject|Reply-To|Od|Komu|Kopie|Předmět|Datum|Odesláno):", re.I)
CITACE = re.compile(r"^-{2,}|Original Message|Forwarded message|Přeposlaná zpráva|napsal\(a\)|wrote:|^Od: |^From: .*Sent:", re.I)
HROMADNE_ADRESY = re.compile(r"pomuzeme@jobs\.cz|newsletter|news@|noreply|no-reply|marketing|mailer|inmail|jobalerts|notifications?@", re.I)
# Tyhle adresy jsou hromadné vždy; ostatní no-reply adresy jen mimo náborové systémy a bez náborového předmětu.
VZDY_HROMADNE = re.compile(r"pomuzeme@jobs\.cz|newsletter|news@|marketing|mailer|inmail|jobalerts|messaging-digest|neodpovidat@seznam\.cz", re.I)
NABOROVY_PREDMET = re.compile(r"applica|appl(y|ied)|přihlášk|výběrov|pozic|candida|kandidát|hiring|your interest|zájem", re.I)
HROMADNE_PREDMETY = re.compile(r"nových nabídek|newsletter|nabírá na pozici|najímá do role|Mohli byste se hodit|Upozornění na pracovní|Hlásíme doručení|Latest job offers|job alert|webinář|sleva", re.I)
AUTOMAT = re.compile(r"automatick|out of office|mimo kancelář|nepřítomn|auto-?reply|delivery status|nedoručen|^Upozornění:|^Reminder:", re.I)
UKOL = re.compile(r"case study|\bcase\b|zadání|domácí úkol|úkol k vypracování|assignment|home ?work|take-home|testovací úloh", re.I)
PRIJATO = re.compile(r"(děkujeme|díky)[^.]{0,40}za[^.]{0,30}(zájem|přihlášk|přihlášen|životopis|\bcv\b|reakci)|zpracováváme|zařadili jsme|přihlášení na pozici|máme tvoji přihlášku|doputoval|thank you for (your )?appl|application (has been )?received", re.I)
FEEDBACK = re.compile(r"koukneme|podíváme se|ozv(u|eme) se|dáme (vám )?vědět|dalších? krok|zpětnou vazbu|feedback|projdeme|předali kolegyn|předali kolegovi|nezapomínáme", re.I)
POZVANKA = re.compile(r"invitation|pozvánk|invite|zrušen[áo]? událost|canceled event|aktualizovan[áa] pozvánka", re.I)


def nacti(slozka, pocet=200, run=posta_klient.run):
    """Vrátí seznam obálek ze složky (Inbox nebo sent) jako slovníky z JSON výstupu himalaya."""
    r = run(["himalaya", "--json", "envelope", "list", "-a", ucet(), "-m", slozka, "-s", str(pocet)],
            capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("himalaya selhala: " + (r.stderr or "")[-300:])
    return json.loads(r.stdout)["envelopes"]


def uryvek(slozka, id_, run=posta_klient.run, delka=600):
    """Prvních `delka` znaků textu zprávy; příznak přečtení zůstane, jak byl."""
    r = run(["himalaya", "message", "read", "-a", ucet(), "-m", slozka, str(id_)], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return ""
    if re.search(r"(?i)<html|<!doctype", r.stdout):
        from kariera.nove_firmy import _cisty
        return _cisty(r.stdout, delka) or ""
    radky = []
    for l in r.stdout.splitlines():
        if CITACE.search(l):
            break
        if l.strip() and not l.startswith((">", "[")) and not HLAVICKA.match(l.strip()):
            radky.append(l)
    # HTML maily (KORUNA) mají diakritiku v entitách: „l&eacute;pe“ by jinak minulo rozpoznání odmítnutí.
    import html
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", " ".join(radky))).split())[:delka]


def adresy(seznam):
    return [(a.get("email") or "").lower() for a in seznam or [] if a.get("email")]


def domena(adresa):
    return adresa.rsplit("@", 1)[-1].lower() if "@" in adresa else ""


def navrhni_stav(predmet, text="", stav=None):
    """Z předmětu, úryvku a dosavadního stavu odhadne další stav; automatické zprávy vrací None.

    Průběh z pošty: odeslano -> prijato (potvrzení přijetí) -> jednani (recruiter píše)
    -> pohovor -> ukol (case study) -> feedback (čekáme na vyjádření) -> nabidka / zamitnuto.
    """
    if AUTOMAT.search(predmet or ""):
        return None
    vse = (predmet or "") + " " + (text or "")
    if ZAMITNUTO.search(vse):
        return "zamitnuto"
    if stav in ("ukol", "feedback") and FEEDBACK.search(text or "") and not POZVANKA.search(vse):
        return "feedback"
    if UKOL.search(vse) and not POHOVOR.search(predmet or "") and stav != "feedback":
        return "ukol"
    if POHOVOR.search(vse):
        return "pohovor"
    if stav in (None, "navrh", "odeslano", "prijato") and PRIJATO.search(vse):
        return "prijato"
    if stav in ("pohovor", "feedback") and FEEDBACK.search(text or ""):
        return "feedback"
    if stav == "prijato" and FEEDBACK.search(text or ""):
        return "prijato"
    # Obecná zpráva v pozdější fázi stav nevrací zpět do jednání.
    return "jednani" if stav in (None, "navrh", "odeslano", "prijato", "jednani") else None


def surova(slozka, id_, run=posta_klient.run):
    """Celá zpráva v RFC 5322 bajtech, nebo None."""
    r = run(["himalaya", "message", "read", "--raw", "-a", ucet(), "-m", slozka, str(id_)], capture_output=True, timeout=90)
    if r.returncode != 0 or not r.stdout:
        return None
    return r.stdout.encode() if isinstance(r.stdout, str) else r.stdout


ATS_PRIPONY = ("teamio.com", "recruitis.io", "myworkday.com", "workday.com", "teamtailor-mail.com", "teamtailor.com",
               "icims.eu", "icims.com", "greenhouse.io", "lever.co", "smartrecruiters.com", "workablemail.com",
               "recruitee.com", "personio.de", "bamboohr.com", "jobs.cz", "startupjobs.cz", "jobstack.it",
               "ashbyhq.com", "greenhouse-mail.io", "greenhouse.io", "datacruit.com")


def je_ats(d):
    """Doména náborového systému, který posílá maily za firmy (i jejich poddomény)."""
    return any(d == p or d.endswith("." + p) for p in ATS_PRIPONY)


OSOBNI_DOMENY = {"gmail.com", "seznam.cz", "email.cz", "centrum.cz", "outlook.com"}
PRAVNI_FORMA = re.compile(r",?\s*\b(a\.\s?s|s\.\s?r\.\s?o|spol\.|k\.\s?s|v\.\s?o\.\s?s|se)\b\.?", re.I)


def reply_to(raw):
    """Adresy z hlavičky Reply-To surové zprávy."""
    from email import message_from_bytes
    from email.utils import getaddresses
    hodnota = message_from_bytes(raw or b"").get_all("Reply-To") or []
    return [a.lower() for _, a in getaddresses([str(h) for h in hodnota]) if "@" in a]


def jmeno_firmy(text):
    return " ".join(PRAVNI_FORMA.sub(" ", (text or "").lower()).replace(",", " ").split())


def podle_jmena(conn, jmena, nejmene=4):
    """Oslovení firmy, jejíž název odpovídá zobrazovanému jménu odesílatele (maily z náborových systémů).

    nejmene: nejkratší porovnávaný název; firma z předmětu upozornění portálu může mít i 3 znaky (Q17).
    """
    hledane = {jmeno_firmy(j) for j in jmena if j and len(jmeno_firmy(j)) >= nejmene}
    if not hledane:
        return None
    for r in conn.execute("SELECT o.*, f.nazev AS firma FROM osloveni o JOIN firmy f USING (ico)"
                          " WHERE o.vyrazeno IS NULL ORDER BY o.id DESC"):
        firma = jmeno_firmy(r["firma"])
        # Celý název firmy jako samostatná slova ve jménu odesílatele („Zuzana K. - Kompas Consulting Czech Republic“).
        if len(firma) >= nejmene and any(f" {firma} " in f" {re.sub(r'[^\w ]', ' ', j)} " for j in hledane):
            return r
    return None


def bez_diakritiky(text):
    """„Kormoran Media a.s.“ → „kormoranmediaas“: malá písmena a číslice bez diakritiky a mezer."""
    import unicodedata
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", (text or "").lower()).encode("ascii", "ignore").decode())


def podle_aliasu(conn, adresy_od):
    """Oslovení firmy podle zkratky v osobním aliasu náboráře na Teamiu.

    Teamio píše za náboráře z adres jmeno.prijmeni.<firma>.<kód>@recruit.teamio.com bez Reply-To
    a se jménem náboráře, zkratka firmy je jen předposlední část před zavináčem
    (jana.novakova.kormoranmedia.abc111 → kormoranmedia, někdy i s právní formou: sunlystsolarsro).
    """
    zkratky = {a.split("@")[0].split(".")[-2] for a in adresy_od
               if domena(a).endswith("teamio.com") and a.split("@")[0].count(".") >= 2}
    zkratky = {z for z in zkratky if len(z) >= 4}
    if not zkratky:
        return None
    for r in conn.execute("SELECT o.*, f.nazev AS firma FROM osloveni o JOIN firmy f USING (ico)"
                          " WHERE o.vyrazeno IS NULL ORDER BY o.id DESC"):
        plna, bez = bez_diakritiky(r["firma"]), bez_diakritiky(PRAVNI_FORMA.sub(" ", r["firma"] or ""))
        for z in zkratky:
            # Teamio název někdy zkracuje (vltavalifeinsur ← Vltava Life Insurance Services s.r.o.),
            # jindy připojí právní formu (korunamoneybankas ← KORUNA Money Bank).
            if z in (plna, bez) or (len(bez) >= 6 and z.startswith(bez)) or (len(z) >= 6 and bez.startswith(z)):
                return r
    return None


ODESILATEL_V_PREDMETU = re.compile(r"(?:new message from|nová zpráva od|zpráva od)\s+(.+?)\s*$", re.I)


def jmena_z_predmetu(predmet):
    """Firma z předmětu upozornění portálu („[StartupJobs] New message from DataHrad s.r.o.“ → DataHrad s.r.o.)."""
    m = ODESILATEL_V_PREDMETU.search(" ".join((predmet or "").split()))
    return [m.group(1)] if m else []


def podle_naborare(conn, adresy_od):
    """Oslovení, kde náborář dřív psal z aliasu Teamia a teď píše z firemní adresy.

    klara.vesela@korunabank.example ↔ lead s adresou klara.vesela.korunamoneybankas.<kód>@recruit.teamio.com.
    """
    for a in adresy_od:
        lokalni, d = a.split("@")[0], domena(a)
        if "." not in lokalni or not d or d in OBECNE_DOMENY or je_ats(d) or SYSTEMOVA.match(a):
            continue
        r = conn.execute("SELECT * FROM osloveni WHERE lower(komu) LIKE ? AND vyrazeno IS NULL ORDER BY id DESC",
                         (lokalni + ".%@recruit.teamio.com",)).fetchone()
        if r:
            return r
    return None


def hromadna(adresy_od, predmet):
    """True pro newslettery, přehledy nabídek, připomínky z kalendáře a jiné hromadné maily, které do leadů nepatří.

    Odpovědi firem z Ashby, Lever, Greenhouse či BambooHR chodí z no-reply adres (odmítnutí FTMO, Apify,
    Trezor 11/2026 skončila jako hromadná pošta): no-reply z náborového systému proto hromadné není.
    """
    if HROMADNE_PREDMETY.search(predmet or "") or any(VZDY_HROMADNE.search(a) for a in adresy_od):
        return True
    return any(HROMADNE_ADRESY.search(a) and not je_ats(domena(a)) for a in adresy_od) and not NABOROVY_PREDMET.search(predmet or "")

def najdi_osloveni(conn, protistrany, in_reply_to):
    """Najde oslovení podle vlákna, přesné adresy, nebo firemní domény. Vrací řádek nebo None."""
    for mid in in_reply_to or []:
        r = conn.execute("SELECT * FROM osloveni WHERE message_id = ? AND vyrazeno IS NULL", (mid,)).fetchone()
        if r:
            return r
        z = conn.execute("SELECT osloveni_id FROM zpravy WHERE message_id = ? AND osloveni_id IS NOT NULL", (mid,)).fetchone()
        if z:
            return conn.execute("SELECT * FROM osloveni WHERE id = ? AND vyrazeno IS NULL", (z[0],)).fetchone()
    for a in protistrany:
        rows = conn.execute("SELECT * FROM osloveni WHERE lower(komu) = ? AND vyrazeno IS NULL ORDER BY id DESC", (a,)).fetchall()
        # Na obecné doméně (Teamio, Gmail…) platí přesná adresa jen tehdy, když patří jedinému leadu:
        # Teamio dává každému náboráři vlastní alias, sdílená adresa typu noreply by spárovala cizí lead.
        if rows and (domena(a) not in OBECNE_DOMENY or (len(rows) == 1 and not SYSTEMOVA.match(a))):
            return rows[0]
    for a in protistrany:
        d = domena(a)
        if not d or d in OBECNE_DOMENY:
            continue
        r = conn.execute("SELECT * FROM osloveni WHERE lower(komu) LIKE ? AND vyrazeno IS NULL ORDER BY id DESC", ("%@" + d,)).fetchone()
        if r:
            return r
    return None


# Příchozí maily, které se nespárovaly. Synchronizace čte jen posledních 200 obálek, takže mail, který
# se nespároval hned (Sunlyst 11/2026), by se už nikdy nezkusil: fronta ho zkouší znovu, dokud nevyprší.
FRONTA = """
CREATE TABLE IF NOT EXISTS fronta_posty (
    message_id TEXT PRIMARY KEY,
    slozka TEXT NOT NULL,
    obalka TEXT NOT NULL,
    pokusy INTEGER NOT NULL DEFAULT 1,
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
DNY_FRONTY = 60


def migrate(conn):
    conn.executescript(FRONTA)


def uloz(conn, obalky, smer, slozka="Inbox", run=posta_klient.run):
    """Uloží spárované obálky do tabulky zpravy. Vrací počet nově uložených."""
    nove = 0
    for e in obalky:
        mid = e.get("message-id")
        if not mid or conn.execute("SELECT 1 FROM zpravy WHERE message_id = ?", (mid,)).fetchone():
            continue
        od, komu = adresy(e.get("from")), adresy(e.get("to"))
        if smer == "in" and hromadna(od, e.get("subject")):
            continue
        protistrany = [a for a in (komu if smer == "out" else od) if a != vlastni()]
        o = najdi_osloveni(conn, protistrany, e.get("in-reply-to"))
        if o is None and smer == "in" and any(je_ats(domena(a)) for a in od):
            # Náborové systémy (Teamio, Workday…) posílají z vlastní adresy; firma je v Reply-To nebo ve jménu.
            o = podle_jmena(conn, [a.get("name") for a in e.get("from") or []])
            if o is None:
                o = podle_jmena(conn, jmena_z_predmetu(e.get("subject")), nejmene=3)
            if o is None:
                o = podle_aliasu(conn, od)
            if o is None:
                o = najdi_osloveni(conn, [a for a in reply_to(surova(slozka, e.get("id"), run=run)) if a != vlastni()], [])
        if o is None and smer == "in":
            o = podle_naborare(conn, od)
        if o is None:
            if smer == "in":
                conn.execute("INSERT INTO fronta_posty (message_id, slozka, obalka) VALUES (?, ?, ?)"
                             " ON CONFLICT (message_id) DO UPDATE SET pokusy = pokusy + 1", (mid, slozka, json.dumps(e, ensure_ascii=False)))
            if smer == "in":  # nábor od firmy bez leadu (přihláška mimo CRM) nabídne přehled k založení
                from kariera import nove_firmy
                nove_firmy.zachyt(conn, e, od, [a.get("name") for a in e.get("from") or []], OBECNE_DOMENY, slozka, run)
            continue
        navrh = typ = kontrola = klasifikace_json = None
        text = cely = ""
        if smer == "in":
            # Model dostane delší text než úryvek pro přehled; o typu rozhoduje model, klíčová slova kontrolují.
            from kariera import klasifikace
            cely = uryvek(slozka, e.get("id"), run=run, delka=2500)
            text = cely[:600]
            firma = conn.execute("SELECT nazev FROM firmy WHERE ico = ?", (o["ico"],)).fetchone()
            model = klasifikace.zeptej(e.get("subject"), cely, ",".join(od),
                                       ",".join(a.get("name") or "" for a in e.get("from") or []), e.get("date"))
            jine = [r[0] for r in conn.execute("SELECT DISTINCT f.nazev FROM osloveni x JOIN firmy f USING (ico)"
                                               " WHERE x.vyrazeno IS NULL AND x.ico != ?", (o["ico"],))]
            navrh, typ, kontrola = klasifikace.rozhodni(e.get("subject"), cely, o["stav"], model, firma and firma[0], jine)
            klasifikace_json = json.dumps(model, ensure_ascii=False) if model else None
        if navrh == o["stav"]:
            navrh = None
        cur = conn.execute(
            "INSERT OR IGNORE INTO zpravy (osloveni_id, ico, smer, message_id, in_reply_to, od, komu, predmet, datum, navrh_stavu, uryvek,"
            " typ, kontrola, klasifikace) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (o["id"], o["ico"], smer, mid, ",".join(e.get("in-reply-to") or []), ",".join(od), ",".join(komu),
             e.get("subject"), e.get("date"), navrh, text, typ, kontrola, klasifikace_json),
        )
        conn.execute("DELETE FROM fronta_posty WHERE message_id = ?", (mid,))
        if cur.rowcount and smer == "in":
            from kariera import terminy
            terminy.z_nove_zpravy(conn, cur.lastrowid, o, e.get("subject"), text, slozka, e.get("id"), run=run)
        if smer == "out" and not o["message_id"]:
            conn.execute("UPDATE osloveni SET message_id = ? WHERE id = ?", (mid, o["id"]))
        nove += 1
    conn.commit()
    return nove


def synchronizuj(conn, run=posta_klient.run):
    """Projde Odeslané a Inbox; vrací počty nově uložených zpráv."""
    from kariera import nove_firmy
    inbox = nacti("Inbox", run=run)
    vysledek = {"out": uloz(conn, nacti("sent", run=run), "out", "sent", run), "in": uloz(conn, inbox, "in", "Inbox", run)}
    # Starší nespárované maily ze fronty: mezitím mohl vzniknout lead nebo lepší pravidlo párování.
    conn.execute("DELETE FROM fronta_posty WHERE vytvoreno < datetime('now', ?)", (f"-{DNY_FRONTY} days",))
    videne = {e.get("message-id") for e in inbox}
    cekajici = [json.loads(r[0]) for r in conn.execute("SELECT obalka FROM fronta_posty WHERE slozka = 'Inbox' ORDER BY vytvoreno")]
    vysledek["in"] += uloz(conn, [e for e in cekajici if e.get("message-id") not in videne], "in", "Inbox", run)
    from kariera import klasifikace
    klasifikace.dohnat(conn)  # zprávy, ke kterým model minule neodpověděl
    nove_firmy.doplnit_uryvky(conn, inbox, "Inbox", run)
    return vysledek
