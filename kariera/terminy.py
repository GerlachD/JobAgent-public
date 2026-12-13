"""Termíny z pošty: pozvánky (iCalendar v mailu) se mění na termíny, zadání case study na úkoly."""
import email
import re
from datetime import datetime, timedelta, timezone
from email import policy
from zoneinfo import ZoneInfo

from kariera import posta, posta_klient

PRAHA = ZoneInfo("Europe/Prague")
# Outlook a Teams píšou do TZID windowsí názvy pásem.
WIN_TZ = {
    "central europe standard time": "Europe/Prague",
    "central european standard time": "Europe/Warsaw",
    "w. europe standard time": "Europe/Berlin",
    "romance standard time": "Europe/Paris",
    "gmt standard time": "Europe/London",
    "utc": "UTC",
}
ODKAZ = re.compile(r"https://(?:meet\.google\.com|teams\.microsoft\.com|teams\.live\.com|[\w.-]*zoom\.us)/[^\s<>\"'\\]+", re.I)


def _rozbal(ics):
    """Spojí zalomené řádky iCalendar (pokračování začíná mezerou nebo tabem)."""
    return re.sub(r"\r?\n[ \t]", "", ics).splitlines()


def _cas(klic, hodnota):
    """DTSTART;TZID=...:20261118T160000 -> 'YYYY-MM-DDTHH:MM' v pražském čase."""
    hodnota = hodnota.strip()
    if "VALUE=DATE" in klic and len(hodnota) == 8:
        return f"{hodnota[:4]}-{hodnota[4:6]}-{hodnota[6:8]}"
    try:
        dt = datetime.strptime(hodnota.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    if hodnota.endswith("Z"):
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        m = re.search(r"TZID=\"?([^\";:]+)", klic)
        jmeno = m.group(1).strip() if m else "Europe/Prague"
        try:
            dt = dt.replace(tzinfo=ZoneInfo(WIN_TZ.get(jmeno.lower(), jmeno)))
        except Exception:
            dt = dt.replace(tzinfo=PRAHA)
    return dt.astimezone(PRAHA).strftime("%Y-%m-%dT%H:%M")


def udalosti_ics(ics):
    """Seznam událostí z jednoho iCalendar textu: zacatek, konec, nazev, odkaz, zruseno."""
    vysledek, metoda, ev = [], "", None
    for radek in _rozbal(ics):
        klic, _, hodnota = radek.partition(":")
        k = klic.split(";")[0].upper()
        if k == "METHOD":
            metoda = hodnota.strip().upper()
        elif radek.strip() == "BEGIN:VEVENT":
            ev = {"popis": ""}
        elif radek.strip() == "END:VEVENT" and ev is not None:
            if ev.get("zacatek"):
                odkaz = ODKAZ.search(ev.get("misto", "") + " " + ev["popis"])
                vysledek.append({"zacatek": ev["zacatek"], "konec": ev.get("konec"), "nazev": ev.get("nazev") or "Schůzka",
                                 "odkaz": odkaz.group(0) if odkaz else None, "misto": ev.get("misto") or None,
                                 "zruseno": metoda == "CANCEL" or ev.get("status") == "CANCELLED"})
            ev = None
        elif ev is not None:
            if k == "DTSTART":
                ev["zacatek"] = _cas(klic, hodnota)
            elif k == "DTEND":
                ev["konec"] = _cas(klic, hodnota)
            elif k == "SUMMARY":
                ev["nazev"] = hodnota.replace("\\,", ",").replace("\\;", ";").strip()
            elif k == "LOCATION":
                ev["misto"] = hodnota.replace("\\,", ",").strip()
            elif k in ("DESCRIPTION", "X-GOOGLE-CONFERENCE", "X-MICROSOFT-SKYPETEAMSMEETINGURL", "URL"):
                ev["popis"] += " " + hodnota.replace("\\n", " ")
            elif k == "STATUS":
                ev["status"] = hodnota.strip().upper()
    return vysledek


ONLINE = re.compile(r"online|on-line|videohovor|video ?call|teams|google meet|\bmeet\b|zoom|webex|skype|telefonick|\bcall\b", re.I)
OSOBNE = re.compile(r"osobn[íě]|na adrese|na adresu|recepc|kancelář|v sídle|v naší kancel|budov|\bulice\b|\d+/\d+", re.I)
MESICE = {m: i for i, m in enumerate(("ledna", "února", "března", "dubna", "května", "června", "července",
                                      "srpna", "září", "října", "listopadu", "prosince"), 1)}
# „10. 12. 2026“ i „14. prosince 2026“ (Teamio píše měsíc slovy).
DATUM = re.compile(r"(\d{1,2})\.\s*(?:(\d{1,2})\.|(" + "|".join(MESICE) + r")\b)\s*(20\d\d)?", re.I)
DELKA = re.compile(r"délka\s*:?\s*(\d+)\s*hodin\w*(?:\s*(\d+)\s*minut)?|délka\s*:?\s*(\d+)\s*minut", re.I)
KDE = re.compile(r"\bKde\s*:\s*(.+?)(?=\s+(?:Jak|Prosíme|Kdy|Čas)\b|\s{2,}|$)")
CAS = re.compile(r"\b(?:v|ve|od|na)?\s*(\d{1,2})[:.](\d{2})\s*(?:hod|h\b)?", re.I)
ADRESA = re.compile(r"na adres[eu]\s*:?\s*(.+?)(?=\.\s+[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ]|\s{2,}|$)", re.I)


def forma(*texty):
    """'online', 'osobne' nebo None podle místa, odkazu a textu pozvánky."""
    vse = " ".join(t or "" for t in texty)
    if ODKAZ.search(vse) or ONLINE.search(vse):
        return "online"
    return "osobne" if OSOBNE.search(vse) else None


def z_textu(predmet, text, dnes=None):
    """Termín z obyčejného mailu bez pozvánky („ve čtvrtek 10. 12. 2026 ve 13:00 na adrese …“), nebo None."""
    from datetime import date
    dnes = dnes or date.today()
    t = re.sub(r"\s+", " ", (text or "").replace("&nbsp;", " "))
    for d in DATUM.finditer(t):
        den, rok = int(d.group(1)), int(d.group(4) or dnes.year)
        mesic = int(d.group(2)) if d.group(2) else MESICE[d.group(3).lower()]
        if not (1 <= den <= 31 and 1 <= mesic <= 12):
            continue
        if not d.group(4) and (mesic, den) < (dnes.month, dnes.day):
            rok += 1
        c = CAS.search(t, d.end(), d.end() + 40)
        if not c or int(c.group(1)) > 23:
            continue
        try:
            zac = datetime(rok, mesic, den, int(c.group(1)), int(c.group(2)))
        except ValueError:
            continue
        if zac.date() < dnes:
            continue
        a = ADRESA.search(t)
        kde = KDE.search(t)
        if not a and kde and not ONLINE.search(kde.group(1)):  # „Kde: Lipová 1234/5 180 00, Prague“
            a = kde
        odkaz = ODKAZ.search(t)
        dl = DELKA.search(t, c.end(), c.end() + 60)
        minut = (int(dl.group(1)) * 60 + int(dl.group(2) or 0)) if dl and dl.group(1) else int(dl.group(3)) if dl else 60
        konec = min(zac + timedelta(minutes=minut), zac.replace(hour=23, minute=59))
        return {"zacatek": zac.strftime("%Y-%m-%dT%H:%M"), "konec": konec.strftime("%Y-%m-%dT%H:%M"),
                "nazev": (predmet or "Pohovor").strip(), "odkaz": odkaz.group(0) if odkaz else None,
                "misto": a.group(1).strip(" ,.") if a else None,
                # Adresa rozhoduje před slovy v podpisu („online kurzy“…); odkaz na schůzku je vždy online.
                "forma": "online" if odkaz else "osobne" if a else forma(t)}
    return None


def uloz_z_textu(conn, zprava_id, osloveni_id, predmet, text):
    """Založí pohovor z textu mailu, když v něm je datum a čas. Vrací počet založených (0/1)."""
    ev = z_textu(predmet, text)
    if not ev or conn.execute("SELECT 1 FROM terminy WHERE osloveni_id = ? AND zacatek = ? AND typ = 'pohovor'",
                              (osloveni_id, ev["zacatek"])).fetchone():
        return 0
    conn.execute("INSERT OR IGNORE INTO terminy (osloveni_id, typ, nazev, zacatek, konec, odkaz, misto, forma, zprava_id, zdroj)"
                 " VALUES (?, 'pohovor', ?, ?, ?, ?, ?, ?, ?, 'text')",
                 (osloveni_id, ev["nazev"], ev["zacatek"], ev["konec"], ev["odkaz"], ev["misto"], ev["forma"], zprava_id))
    prepocitej_kolo(conn, osloveni_id)
    return 1


def ics_ze_zpravy(surova):
    """Všechny části text/calendar a přílohy .ics ze surové zprávy."""
    msg = email.message_from_bytes(surova, policy=policy.default)
    vysledek = []
    for cast in msg.walk():
        jmeno = (cast.get_filename() or "").lower()
        if cast.get_content_type() == "text/calendar" or jmeno.endswith(".ics"):
            data = cast.get_payload(decode=True) or b""
            vysledek.append(data.decode(cast.get_content_charset() or "utf-8", errors="replace"))
    return vysledek


def uloz_pozvanky(conn, zprava_id, osloveni_id, surova):
    """Z pozvánky ve zprávě založí termíny pohovoru; zrušení označí shodný termín. Vrací počet změn."""
    zmeny = 0
    for ics in ics_ze_zpravy(surova):
        for ev in udalosti_ics(ics):
            if ev["zruseno"]:
                zmeny += conn.execute("UPDATE terminy SET hotovo = -1, poznamka = 'zrušeno pořadatelem'"
                                      " WHERE osloveni_id = ? AND zacatek = ? AND typ = 'pohovor'",
                                      (osloveni_id, ev["zacatek"])).rowcount
                continue
            if conn.execute("SELECT 1 FROM terminy WHERE osloveni_id = ? AND zacatek = ? AND typ = 'pohovor'",
                            (osloveni_id, ev["zacatek"])).fetchone():
                continue
            f = forma(ev["misto"], ev["odkaz"])
            conn.execute("INSERT OR IGNORE INTO terminy (osloveni_id, typ, nazev, zacatek, konec, odkaz, poznamka, misto, forma, zprava_id, zdroj)"
                         " VALUES (?, 'pohovor', ?, ?, ?, ?, ?, ?, ?, ?, 'pozvanka')",
                         (osloveni_id, ev["nazev"], ev["zacatek"], ev["konec"], ev["odkaz"], ev["misto"],
                          ev["misto"] if f == "osobne" else None, f, zprava_id))
            zmeny += 1
    if zmeny:
        prepocitej_kolo(conn, osloveni_id)
    return zmeny


def prepocitej_kolo(conn, osloveni_id):
    """Kolo výběru = počet různě pojmenovaných nezrušených pohovorů (přeplánování nese stejný název)."""
    n = conn.execute("SELECT count(DISTINCT lower(trim(nazev))) FROM terminy WHERE osloveni_id = ?"
                     " AND typ = 'pohovor' AND hotovo >= 0", (osloveni_id,)).fetchone()[0]
    conn.execute("UPDATE osloveni SET kolo_pohovoru = max(kolo_pohovoru, ?) WHERE id = ?", (n, osloveni_id))


def je_zadani(predmet, text):
    """Mail se zadáním: zmiňuje case study či úkol, není to pozvánka, odpověď ve vlákně ani zamítnutí."""
    vse = (predmet or "") + " " + (text or "")
    return bool(posta.UKOL.search(vse)) and not posta.POHOVOR.search(predmet or "") \
        and not posta.ZAMITNUTO.search(vse) and not (predmet or "").lower().startswith(("re:", "re[", "odp:", "fw"))


def zaloz_zadani(conn, zprava_id, osloveni_id):
    conn.execute("INSERT OR IGNORE INTO zadani (osloveni_id, zprava_id) VALUES (?, ?)", (osloveni_id, zprava_id))


def z_nove_zpravy(conn, zprava_id, osloveni, predmet, text, slozka, env_id, run=posta_klient.run):
    """Volá se při ukládání příchozí zprávy: pozvánky na termíny, zadání do fronty ke zpracování."""
    vse = (predmet or "") + " " + (text or "")
    if posta.POZVANKA.search(vse) or posta.POHOVOR.search(predmet or ""):
        raw = posta.surova(slozka, env_id, run=run)
        if not (raw and uloz_pozvanky(conn, zprava_id, osloveni["id"], raw)) and posta.POHOVOR.search(predmet or ""):
            uloz_z_textu(conn, zprava_id, osloveni["id"], predmet, text)  # pozvánka jen v textu mailu, bez .ics
    elif posta.POHOVOR.search(text or "") and not posta.ZAMITNUTO.search(vse):
        # Potvrzení termínu bez „pohovor“ v předmětu (Vltava: „Výběrové řízení na pozici …“, text „termín 2. kola pohovorů“).
        uloz_z_textu(conn, zprava_id, osloveni["id"], predmet, text)
    if je_zadani(predmet, text):
        zaloz_zadani(conn, zprava_id, osloveni["id"])


def kalendar(conn, od, do):
    """Všechny termíny v rozsahu dnů: pohovory a úkoly z tabulky terminy, follow-upy z oslovení."""
    radky = [dict(r) for r in conn.execute(
        "SELECT t.*, f.nazev AS firma, o.stav FROM terminy t LEFT JOIN osloveni o ON o.id = t.osloveni_id"
        " LEFT JOIN firmy f ON f.ico = o.ico WHERE substr(t.zacatek, 1, 10) BETWEEN ? AND ?"
        " AND (o.vyrazeno IS NULL OR o.id IS NULL) ORDER BY t.zacatek", (od, do))]
    for r in conn.execute(
            "SELECT o.id AS osloveni_id, o.follow_up AS zacatek, f.nazev AS firma, o.stav FROM osloveni o JOIN firmy f USING (ico)"
            " WHERE o.follow_up BETWEEN ? AND ? AND o.vyrazeno IS NULL", (od, do)):
        radky.append({**dict(r), "id": None, "typ": "follow_up", "nazev": "Follow-up", "hotovo": 0})
    return sorted(radky, key=lambda r: r["zacatek"])


def _ics_cas(t):
    return t.replace("-", "").replace(":", "") + ("00" if len(t) > 10 else "")


def ics(t, firma=None):
    """Jeden termín jako soubor iCalendar pro import do kalendáře (Google, Outlook, Apple)."""
    esc = lambda s: (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    cely_den = len(t["zacatek"]) == 10
    nazev = (f"{firma}: " if firma else "") + t["nazev"]
    popis = "\n".join(filter(None, [{"osobne": "Osobní pohovor", "online": "Online pohovor"}.get(t.get("forma")),
                                     t.get("odkaz"), t.get("poznamka") if t.get("poznamka") != t.get("misto") else None]))
    radky = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JobAgent//CS", "CALSCALE:GREGORIAN", "BEGIN:VEVENT",
             f"UID:jobagent-termin-{t['id']}@jobagent", "DTSTAMP:" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")]
    if cely_den:
        radky.append("DTSTART;VALUE=DATE:" + _ics_cas(t["zacatek"]))
    else:
        radky.append("DTSTART;TZID=Europe/Prague:" + _ics_cas(t["zacatek"]))
        if t.get("konec"):
            radky.append("DTEND;TZID=Europe/Prague:" + _ics_cas(t["konec"]))
    radky.append("SUMMARY:" + esc(nazev))
    if t.get("misto") or t.get("odkaz"):
        radky.append("LOCATION:" + esc(t.get("misto") or t.get("odkaz")))
    if t.get("odkaz"):
        radky.append("URL:" + t["odkaz"])
    if popis:
        radky.append("DESCRIPTION:" + esc(popis))
    radky += ["BEGIN:VALARM", "TRIGGER:-PT1H", "ACTION:DISPLAY", "DESCRIPTION:" + esc(nazev), "END:VALARM", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(radky) + "\r\n"
