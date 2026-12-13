"""Dávka po sběru firem: import → shoda s profilem → e-maily → návrhy copywritera → upozornění.

Spuštění sběru založí dávku a úlohu ve frontě (ulohy.py); synchronizace ji posouvá po krocích:
  sber       čeká na úlohu se sběrem (sber/portaly.py a firmy.py), pak načte kandidáty a inzeráty
  hodnoceni  model skillsetu shoda-s-profilem dá firmám shodu 0–100 %, po dávkách
  kontakty   úloha sber/kontakty.py dohledá e-maily firem nad prahem, které e-mail nemají
  navrhy     skillset copywriter napíše první oslovení každé firmě nad prahem
  hotovo     všechny návrhy doběhly; upozornění, že je co revidovat
Soubory dávky jsou v <data>/sber/davka-<id>. Parametry hledání bere z Nastavení → Hledání.
Nic se neodesílá. Odeslání je ruční (i hromadné) v Návrzích.
"""
import json
import re
from pathlib import Path

from kariera import copywriter, llm, nastaveni, notifikace, profil, skillsety, ulohy

PRAH = 75
NA_SYNC = 3  # kolik volání modelu (po DESET firmách) smí jedna synchronizace udělat
DESET = 10
# Pozice, u kterých nemá smysl ptát se modelu: shoda 0 bez volání (výchozí; Nastavení → Hledání → pozice_ano ho nahradí).
OBOR = re.compile(r"\bit\b|ict|projekt|project|analyt|\bai\b|data|software|product|produkt|digit|scrum|agil|architekt|"
                  r"konzult|consult|transform|automat|governance|vývoj|develop|engineer|inženýr|program|cloud|"
                  r"innovat|inovac|business|system|systém|implement|delivery|manaž|manager|owner|vedouc|lead", re.I)
GENERICKE = re.compile(r"^(info|office|kancelar|recepce|podpora|support|obchod|sales|noreply|no-reply)@", re.I)
HR = re.compile(r"hr|kariera|career|job|nabor|recruit|talent|personal|lidi|people", re.I)
CIZI = ("jobs.cz", "almacareer.com", "lmc.eu", "teamio.com", "prace.cz")
# Adresy, kam motivační mail nepatří (ochrana údajů, podatelna, fakturace, reklamace, technické schránky).
NEPATRI = re.compile(r"^(dpo|gdpr|privacy|dataprotection|data\.protection|osobniudaje|podatelna|epodatelna|faktur|invoice|"
                     r"ucetni|accounting|reklamace|complaints|objednavk|orders|abuse|webmaster|postmaster|noreply|no-reply|"
                     r"newsletter|marketing|press|media|tisk|stiznost)", re.I)
FORMY_FIRMY = re.compile(r"\b(a\.?\s?s|s\.?\s?r\.?\s?o|spol|k\.?\s?s|v\.?\s?o\.?\s?s|se|s\.?p|inc|ltd|gmbh|group|skupina|"
                         r"holding|czech|česká|republika|cz|pobočka|člen|holdingu|ceska)\b", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS davky (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sber_job TEXT,
    stav TEXT NOT NULL DEFAULT 'sber' CHECK (stav IN ('sber', 'hodnoceni', 'kontakty', 'navrhy', 'hotovo', 'chyba')),
    prah INTEGER NOT NULL DEFAULT 75,
    kontakty_job TEXT,
    slozka TEXT,
    navrhy_zadany INTEGER NOT NULL DEFAULT 0,
    poznamka TEXT,
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now')),
    dokonceno TEXT
);
CREATE TABLE IF NOT EXISTS davka_firmy (
    davka_id INTEGER NOT NULL REFERENCES davky(id),
    ico TEXT NOT NULL REFERENCES firmy(ico),
    PRIMARY KEY (davka_id, ico)
);
"""



def vyloucena(jmeno):
    """Firma ze seznamu Nastavení → Hledání → vyloucene_firmy (část názvu, bez ohledu na velikost písmen)."""
    return any(x.strip() and x.strip().lower() in jmeno.lower() for x in nastaveni.hodnota("hledani.vyloucene_firmy"))


def obor():
    slova = [re.escape(x.strip()) for x in nastaveni.hodnota("hledani.pozice_ano") if x.strip()]
    return re.compile("|".join(slova), re.I) if slova else OBOR


def slozka_davky(d):
    return Path(d.get("slozka") or nastaveni.slozka() / "sber" / f"davka-{d['id']}")


def migrate(conn):
    conn.executescript(SCHEMA)
    if "davka_id" not in {r[1] for r in conn.execute("PRAGMA table_info(copy_ukoly)")}:
        conn.execute("ALTER TABLE copy_ukoly ADD COLUMN davka_id INTEGER")
    if "slozka" not in {r[1] for r in conn.execute("PRAGMA table_info(davky)")}:
        conn.execute("ALTER TABLE davky ADD COLUMN slozka TEXT")
    conn.commit()


def zaloz(conn, sber_job=None, prah=PRAH, slozka=None):
    cur = conn.execute("INSERT INTO davky (sber_job, prah, slozka) VALUES (?, ?, ?)",
                       (sber_job, int(prah), str(slozka) if slozka else None))
    did = cur.lastrowid
    if not slozka:
        conn.execute("UPDATE davky SET slozka = ? WHERE id = ?", (str(slozka_davky({"id": did})), did))
    conn.commit()
    return did


def spust_sber(conn, prah=None):
    """Založí dávku a zařadí sběr (portály, pak ARES) s parametry z Nastavení. Vrací (id dávky, id úlohy)."""
    hledani = nastaveni.nacti()["hledani"]
    did = zaloz(conn, prah=hledani["prah_shody"] if prah is None else prah)
    slozka = slozka_davky({"id": did})
    slozka.mkdir(parents=True, exist_ok=True)
    (slozka / "hledani.json").write_text(json.dumps(hledani, ensure_ascii=False, indent=1), encoding="utf-8")
    uid = ulohy.zaloz(conn, "sber", [ulohy.skript("portaly.py", slozka), ulohy.skript("firmy.py", slozka)])
    conn.execute("UPDATE davky SET sber_job = ? WHERE id = ?", (str(uid), did))
    conn.commit()
    return did, uid


def aktualni(conn):
    """Poslední dávka se souhrnem pro přehled, nebo None."""
    d = conn.execute("SELECT * FROM davky ORDER BY id DESC LIMIT 1").fetchone()
    if not d:
        return None
    d = dict(d)
    q = lambda sql: conn.execute(sql, (d["id"],)).fetchone()[0]  # noqa: E731
    d["firem"] = q("SELECT count(*) FROM davka_firmy WHERE davka_id = ?")
    d["ohodnoceno"] = q("SELECT count(*) FROM davka_firmy df JOIN firmy f USING (ico) WHERE df.davka_id = ? AND f.fit IS NOT NULL")
    d["nad_prahem"] = len(cil(conn, d))
    d["navrhy"] = dict(conn.execute("SELECT stav, count(*) FROM copy_ukoly WHERE davka_id = ? GROUP BY stav", (d["id"],)).fetchall())
    d["ceka_na"] = ""  # proč dávka stojí: bez modelu hodnocení ani návrhy nepokračují a jinak by to nebylo vidět
    skillset = {"hodnoceni": "shoda-s-profilem", "navrhy": "copywriter"}.get(d["stav"])
    if skillset:
        try:
            llm.konfigurace(skillset)
        except llm.NeniNastaveno as e:
            d["ceka_na"] = f"čeká na model ({e}), doplňte Nastavení → Modely"
    return d


def _firmy_ze_sberu(adresar):
    """Kandidáti a inzeráty ve společném tvaru. Nový sběr (kandidati.jsonl) i starý jen z jobs.cz (kandidati_v3.jsonl)."""
    adresar = Path(adresar)
    radky = lambda p: [json.loads(r) for r in p.read_text(encoding="utf-8").splitlines() if r.strip()]  # noqa: E731
    if (adresar / "kandidati.jsonl").is_file():
        return radky(adresar / "kandidati.jsonl"), radky(adresar / "inzeraty.jsonl")
    inzeraty = [dict(z, portal="jobs.cz") for z in radky(adresar / "inzeraty.jsonl")]
    return [dict(k, zdroje=["jobs.cz"]) for k in radky(adresar / "kandidati_v3.jsonl")], inzeraty


def cisteni():
    """Modul čištění ze sběrných skriptů (sber/cisteni.py) s filtry z Nastavení; stejný kód běží i ve sběru."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("sber_cisteni", ulohy.SKRIPTY / "cisteni.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.nastav(nastaveni.nacti()["hledani"])
    return m


def proti_evidenci(conn, ciste, dnes, firma_ico, C=None):
    """Zapíše čisté inzeráty do evidence a ohlídá duplicity s tím, co už v ní je.
    Stejná URL, nebo stejná firma (IČO či normalizovaný název) se stejným normalizovaným názvem pozice pod jinou
    adresou, je už známý inzerát: jen se mu posune naposledy_videno. Vrací (nových, známých)."""
    C = C or cisteni()
    podle_klice = {}
    for r in conn.execute("SELECT i.url, i.ico, i.firma_text, i.pozice, f.nazev FROM inzeraty i LEFT JOIN firmy f USING (ico)"):
        p = C.norm_pozice(r["pozice"])
        for k in {C.norm_firma(r["firma_text"]), C.norm_firma(r["nazev"]), r["ico"]} - {None, ""}:
            podle_klice.setdefault((k, p), r["url"])
    nove = zname = 0
    for z in ciste:
        urls = [z["url"], *z.get("duplicity", [])]
        ico = next((firma_ico[u] for u in urls if u in firma_ico), None) or firma_ico.get(z["firma"]) or None
        drive = next((u for u in urls if conn.execute("SELECT 1 FROM inzeraty WHERE url = ?", (u,)).fetchone()), None)
        if not drive:
            p = C.norm_pozice(z["pozice"])
            drive = next((podle_klice[(k, p)] for k in (ico, C.norm_firma(z["firma"])) if k and (k, p) in podle_klice), None)
        if drive:
            zname += 1
            # Prošel dnešním čištěním, takže případné staré vyřazení už neplatí.
            conn.execute("UPDATE inzeraty SET naposledy_videno = ?, ico = coalesce(ico, ?), vyrazeno = NULL WHERE url = ?",
                         (dnes, ico, drive))
            continue
        nove += 1
        conn.execute("INSERT INTO inzeraty (url, ico, firma_text, pozice, klicove_slovo, portal, lokalita, nalezeno, naposledy_videno)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (z["url"], ico, z["firma"], z["pozice"], z.get("klicove_slovo"), z.get("portal") or "jobs.cz",
                      z.get("lokalita") or None, dnes, dnes))
        podle_klice.setdefault((C.norm_firma(z["firma"]), C.norm_pozice(z["pozice"])), z["url"])
    return nove, zname


def oznac_evidenci(conn, C=None):
    """Projde inzeráty v evidenci stejným čištěním jako nový sběr a nevyhovující označí sloupcem vyrazeno
    (důvod). Nic nemaže. Inzerát, na který navazuje oslovení nebo návrh, zůstává platný. Z duplicit
    (stejná firma a pozice pod více adresami) zůstane ten s vazbou, jinak naposledy viděný.
    Vrací {důvod: počet} nově označených a počet ponechaných kvůli vazbě."""
    C = C or cisteni()
    vazba = {r[0] for r in conn.execute("SELECT inzerat_url FROM osloveni WHERE inzerat_url IS NOT NULL"
                                         " UNION SELECT inzerat_url FROM navrhy WHERE inzerat_url IS NOT NULL")}
    rows = [dict(r) for r in conn.execute(
        "SELECT i.url, i.ico, coalesce(nullif(i.firma_text, ''), f.nazev) AS firma, i.pozice, i.lokalita, i.portal,"
        " i.naposledy_videno FROM inzeraty i LEFT JOIN firmy f USING (ico) WHERE i.vyrazeno IS NULL")]
    duvody, ponechano, platne = {}, 0, {}
    oznac = []
    for r in rows:
        c, duvod = C.vycisti(r)
        if duvod:
            oznac.append((r, duvod))
        else:
            platne.setdefault(r["ico"] or C.norm_firma(r["firma"]), {}).setdefault(C.norm_pozice(r["pozice"]), []).append(r)
    for firma in platne.values():
        for skupina in firma.values():
            if len(skupina) > 1:
                drzet = max(skupina, key=lambda r: (r["url"] in vazba, r["naposledy_videno"] or ""))
                oznac += [(r, "duplicita: " + drzet["url"]) for r in skupina if r is not drzet]
    for r, duvod in oznac:
        if r["url"] in vazba:
            ponechano += 1
            continue
        conn.execute("UPDATE inzeraty SET vyrazeno = ? WHERE url = ?", (duvod, r["url"]))
        k = duvod.split(":")[0]
        duvody[k] = duvody.get(k, 0) + 1
    conn.commit()
    return {"oznaceno": duvody, "ponechano_kvuli_vazbe": ponechano}


def klic_firmy(p):
    """IČO, nebo náhradní klíč pro firmu, kterou ARES nenašel (zahraniční, jiný název na portálu)."""
    if p.get("ico"):
        return p["ico"]
    return "portal:" + re.sub(r"[^a-z0-9]+", "-", (p.get("firma") or "").lower()).strip("-")[:60]


def importuj(conn, d, adresar=None):
    """Načte výsledek sběru a vybere do dávky firmy, o kterých se ještě nerozhodlo. Vrací jejich počet."""
    from datetime import date
    dnes = date.today().isoformat()
    kandidati, inzeraty = _firmy_ze_sberu(adresar or slozka_davky(d))
    # Finální čištění i u starších sběrů, které prošly bez něj (jobs.cz z vlny 3): validace, relevance, duplicity.
    C = cisteni()
    ciste, vyrazene, stat = C.zpracuj(inzeraty)
    platne = {u for z in ciste for u in [z["url"], *z.get("duplicity", [])]}
    firma_ico, vybrane, bez_inzeratu = {}, [], 0
    for p in kandidati:
        if not p.get("firma"):
            continue
        if p.get("url_nabidek") and not platne.intersection(p["url_nabidek"]):
            bez_inzeratu += 1  # všechny inzeráty firmy vypadly při čištění (mimo obor, agentura, mimo Prahu)
            continue
        ico = klic_firmy(p)
        nova = not conn.execute("SELECT 1 FROM firmy WHERE ico = ?", (ico,)).fetchone()
        zdroj = "sběr " + dnes + " (" + ", ".join(p.get("zdroje") or []) + ")"
        conn.execute("INSERT INTO firmy (ico, nazev, velikost, nace, software, zdroj, web, emaily) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                     " ON CONFLICT(ico) DO UPDATE SET nace = coalesce(firmy.nace, excluded.nace),"
                     " velikost = coalesce(firmy.velikost, excluded.velikost), web = coalesce(firmy.web, excluded.web),"
                     " emaily = coalesce(nullif(firmy.emaily, ''), excluded.emaily)",
                     (ico, p.get("obchodni_jmeno") or p["firma"], p.get("velikost") or None, p.get("nace") or None,
                      int(bool(p.get("software"))), zdroj, p.get("web"), p.get("email")))
        firma_ico[p["firma"]] = ico
        for url in p.get("url_nabidek") or []:
            firma_ico[url] = ico
        f = conn.execute("SELECT * FROM firmy WHERE ico = ?", (ico,)).fetchone()
        jmeno = f"{f['nazev']} {p.get('firma', '')}"
        rozhodnuto = (f["vyber"] == "vyrazeno"
                      or conn.execute("SELECT 1 FROM osloveni WHERE ico = ?", (ico,)).fetchone()
                      or conn.execute("SELECT 1 FROM navrhy WHERE ico = ? AND stav != 'zahozeno'", (ico,)).fetchone()
                      or (not nova and f["fit"] is not None and f["vyber"] != "kontakt")
                      # firma už je v jiné rozběhnuté dávce (dva sběry krátce po sobě)
                      or conn.execute("SELECT 1 FROM davka_firmy df JOIN davky d ON d.id = df.davka_id WHERE df.ico = ?"
                                      " AND d.id != ? AND d.stav NOT IN ('hotovo', 'chyba')", (ico, d["id"])).fetchone())
        if not rozhodnuto and not vyloucena(jmeno):
            vybrane.append(ico)
    nove, zname = proti_evidenci(conn, ciste, dnes, firma_ico, C)
    vyr = sum(stat["vyrazeno"].values())
    conn.execute("UPDATE davky SET poznamka = ? WHERE id = ?",
                 (f"inzeráty: {nove} nových, {zname} už v evidenci, {stat['duplicit']} duplicit napříč portály sloučeno, "
                  f"{vyr} vyřazeno ({', '.join(f'{k} {v}' for k, v in stat['vyrazeno'].items()) or 'nic'}); "
                  f"firem bez platného inzerátu {bez_inzeratu}", d["id"]))
    conn.executemany("INSERT OR IGNORE INTO davka_firmy (davka_id, ico) VALUES (?, ?)", [(d["id"], i) for i in vybrane])
    conn.commit()
    return len(vybrane)


def _pozice(conn, ico):
    return [r[0] for r in conn.execute("SELECT DISTINCT pozice FROM inzeraty WHERE ico = ? AND vyrazeno IS NULL ORDER BY naposledy_videno DESC LIMIT 6", (ico,))]




def ohodnot(conn, d, chat=None, slozka_profilu=profil.PROFIL, volani=NA_SYNC):
    """Doplní shodu firmám dávky, které ji nemají. Vrací počet ohodnocených; Busy nechá na příště."""
    chat = chat or (lambda p, **kw: llm.chat(p, skillset="shoda-s-profilem", **kw))
    text_profilu = ((profil.cti("profil", slozka_profilu) or "") + "\n" + (profil.cti("cv", slozka_profilu) or "")).strip()[:3500]
    hotovo, vzor = 0, obor()
    for _ in range(volani):
        rows = conn.execute("SELECT f.* FROM davka_firmy df JOIN firmy f USING (ico) WHERE df.davka_id = ? AND f.fit IS NULL"
                            " ORDER BY f.ico", (d["id"],)).fetchall()
        if not rows:
            break
        k_modelu = []
        for f in rows:
            poz = _pozice(conn, f["ico"])
            if poz and not any(vzor.search(p) for p in poz):
                conn.execute("UPDATE firmy SET fit = 0 WHERE ico = ?", (f["ico"],))
                hotovo += 1
            elif len(k_modelu) < DESET:
                k_modelu.append((f, poz))
        conn.commit()
        if not k_modelu:
            continue
        seznam = "\n".join(f"- IČO {f['ico']}: {f['nazev']} (velikost {f['velikost'] or '?'}, NACE {f['nace'] or '?'});"
                           f" pozice: {'; '.join(p[:90] for p in poz) or 'teď nic neinzeruje (z rejstříku, obor programování)'}"
                           for f, poz in k_modelu)
        try:
            odpoved = chat(skillsety.prompt("shoda-s-profilem").format(profil=text_profilu or "(profil nevyplněn)", firmy=seznam), max_tokens=400)
        except llm.Busy:
            break
        cisla = {m.group(1): int(m.group(2)) for m in re.finditer(r"(\S+?)\s*[:=]\s*(\d{1,3})\b", odpoved)}
        for f, _poz in k_modelu:
            fit = cisla.get(f["ico"])
            # Firmu, kterou model vynechal, nehodnotit znovu do nekonečna: dostane 0 a poznámku.
            conn.execute("UPDATE firmy SET fit = ?, poznamka = CASE WHEN ? THEN coalesce(poznamka, 'shodu model nevrátil')"
                         " ELSE poznamka END WHERE ico = ?", (min(fit, 100) if fit is not None else 0, fit is None, f["ico"]))
            hotovo += 1
        conn.commit()
    return hotovo


def cil(conn, d):
    """Firmy dávky nad prahem, seřazené podle shody."""
    return conn.execute("SELECT f.* FROM davka_firmy df JOIN firmy f USING (ico) WHERE df.davka_id = ? AND f.fit >= ?"
                        " AND coalesce(f.vyber, '') != 'vyrazeno' ORDER BY f.fit DESC, f.nazev", (d["id"], d["prah"])).fetchall()


def _bez_emailu(conn, d):
    return [f for f in cil(conn, d) if "@" not in (f["emaily"] or "")]


def zadej_kontakty(conn, d):
    """Připraví seznam firem bez e-mailu a zařadí úlohu kontakty.py. Vrací id úlohy nebo None, když není co hledat."""
    firmy = _bez_emailu(conn, d)
    if not firmy:
        return None
    cil_d = slozka_davky(d)
    cil_d.mkdir(parents=True, exist_ok=True)
    vybrane = [{"ico": f["ico"], "nazev": f["nazev"], "web": f["web"],
                "url": [r[0] for r in conn.execute("SELECT url FROM inzeraty WHERE ico = ? AND vyrazeno IS NULL ORDER BY naposledy_videno DESC", (f["ico"],))]}
               for f in firmy]
    (cil_d / "vybrane.json").write_text(json.dumps(vybrane, ensure_ascii=False, indent=1), encoding="utf-8")
    job = str(ulohy.zaloz(conn, "kontakty", [ulohy.skript("kontakty.py", cil_d)]))
    conn.execute("UPDATE davky SET kontakty_job = ? WHERE id = ?", (job, d["id"]))
    conn.commit()
    return job


def _bez_diakritiky(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def domena_sedi(domena, nazev):
    """Patří doména k firmě? Porovná název domény druhého řádu se slovy názvu nebo s jeho zkratkou."""
    host = (domena or "").lower().split("@")[-1].split("//")[-1].split("/")[0].removeprefix("www.")
    casti = host.split(".")
    if len(casti) < 2:
        return False
    stitek = casti[-2] if casti[-2] not in ("co", "com") or len(casti) < 3 else casti[-3]
    jmeno = _bez_diakritiky(FORMY_FIRMY.sub(" ", nazev or ""))
    slova = [w for w in re.split(r"[^a-z0-9]+", jmeno) if w]
    spojene = "".join(slova)
    zkratka = "".join(w[0] for w in slova)
    stitky = [stitek, stitek.replace("-", "")] + [t for t in stitek.split("-") if len(t) >= 3]
    return any(len(t) >= 3 and (t in spojene or any(len(w) >= 3 and w in t for w in slova))
               or (len(t) >= 2 and (t == zkratka or (len(t) >= 3 and zkratka.startswith(t)))) for t in stitky)


def vyber_email(emaily, nazev=None, web=None):
    """Nejlepší adresa pro oslovení: náborová před osobní, osobní před info@, nikdy portál ani schránka pro GDPR.

    Se jménem firmy bere jen adresy na doméně jejího webu nebo na doméně, která k názvu sedí."""
    emaily = [e for e in emaily if not e.lower().endswith(CIZI) and not NEPATRI.match(e)]
    if nazev:
        web_host = (web or "").lower().split("//")[-1].split("/")[0].removeprefix("www.")
        web_dom = ".".join(web_host.split(".")[-2:])
        emaily = [e for e in emaily if (web_dom and ("." + e.lower().split("@")[1]).endswith("." + web_dom)
                                        and domena_sedi(web_host, nazev)) or domena_sedi(e, nazev)]
    if not emaily:
        return None
    return sorted(emaily, key=lambda e: (0 if HR.search(e.split("@")[0]) else 2 if GENERICKE.match(e) else 1, e))[0]


def nacti_kontakty(conn, d, slozka=None):
    """Zapíše firmám e-mail, kontaktní osobu a odkaz na formulář z kontakty.json. Vrací počet firem s e-mailem."""
    p = Path(slozka or slozka_davky(d)) / "kontakty.json"
    if not p.is_file():
        return 0
    n = 0
    for f in json.loads(p.read_text(encoding="utf-8")):
        inz = f.get("inzeraty") or []
        web = f.get("web") or ""
        nazev = f.get("nazev") or (conn.execute("SELECT nazev FROM firmy WHERE ico = ?", (f["ico"],)).fetchone() or [""])[0]
        email = vyber_email(sorted(set(f.get("web_emaily") or []) | {e for z in inz for e in z.get("emaily") or []}), nazev, web)
        texty = (f.get("web_text") or "" if domena_sedi(web, nazev) else "", "\n---\n".join(z.get("text") or "" for z in inz).strip())
        if any(texty):
            conn.execute("INSERT INTO firmy_texty (ico, web_text, inzerat_text) VALUES (?, ?, ?) ON CONFLICT (ico) DO UPDATE SET"
                         " web_text = coalesce(nullif(excluded.web_text, ''), web_text),"
                         " inzerat_text = coalesce(nullif(excluded.inzerat_text, ''), inzerat_text), datum = datetime('now')",
                         (f["ico"], *texty))
        if web and domena_sedi(web, nazev):
            conn.execute("UPDATE firmy SET web = coalesce(nullif(web, ''), ?), url_kariera = coalesce(nullif(url_kariera, ''), ?)"
                         " WHERE ico = ?", (web, f.get("kariera") or None, f["ico"]))
        osoba = next((z["kontakt"] for z in inz if z.get("kontakt")), None)
        odkaz = next((z["odkaz_reakce"] for z in inz if z.get("odkaz_reakce")), None)
        conn.execute("UPDATE firmy SET emaily = coalesce(nullif(emaily, ''), ?), kontakt_osoba = coalesce(kontakt_osoba, ?),"
                     " formular_url = coalesce(formular_url, ?) WHERE ico = ?", (email, osoba, odkaz, f["ico"]))
        n += bool(email)
    conn.commit()
    return n


def zadej_navrhy(conn, d, slozka_profilu=profil.PROFIL):
    """Zadá copywriterovi první oslovení pro každou firmu nad prahem. Vrací počet zadaných."""
    n = 0
    for f in cil(conn, d):
        # Jedna firma, jedno první oslovení: ani z jiné dávky, ani když už má návrh nebo lead.
        if conn.execute("SELECT 1 FROM copy_ukoly WHERE ico = ? AND druh = 'osloveni' AND stav != 'chyba'"
                        " UNION SELECT 1 FROM navrhy WHERE ico = ? AND stav != 'zahozeno'"
                        " UNION SELECT 1 FROM osloveni WHERE ico = ?", (f["ico"],) * 3).fetchone():
            continue
        inzeruje = conn.execute("SELECT 1 FROM inzeraty WHERE ico = ? AND vyrazeno IS NULL", (f["ico"],)).fetchone()
        pokyn = ("Firma je z automatického sběru, shoda s profilem " + str(f["fit"]) + " %. "
                 + ("Navaž na nejbližší inzerát." if inzeruje else
                    "Firma teď nic neinzeruje (našli jsme ji v rejstříku podle oboru): napiš spontánní oslovení, "
                    "nabídni spolupráci a zeptej se, zda neplánují posílit tým.")
                 + ("" if "@" in (f["emaily"] or "") else " E-mail firmy nemáme, mail se pošle přes formulář nebo ručně."))
        uid = copywriter.zadej(conn, "osloveni", ico=f["ico"], pokyn=pokyn, slozka_profilu=slozka_profilu)
        conn.execute("UPDATE copy_ukoly SET davka_id = ? WHERE id = ?", (d["id"], uid))
        conn.commit()
        n += 1
    conn.execute("UPDATE davky SET navrhy_zadany = 1 WHERE id = ?", (d["id"],))
    conn.commit()
    return n


def zprava(conn, d):
    stavy = dict(conn.execute("SELECT stav, count(*) FROM copy_ukoly WHERE davka_id = ? GROUP BY stav", (d["id"],)).fetchall())
    bez = conn.execute("SELECT count(*) FROM copy_ukoly u JOIN navrhy n ON n.id = u.navrh_id WHERE u.davka_id = ?"
                       " AND n.komu NOT LIKE '%@%'", (d["id"],)).fetchone()[0]
    firem = conn.execute("SELECT count(*) FROM davka_firmy WHERE davka_id = ?", (d["id"],)).fetchone()[0]
    text = (f"JobAgent: sběr firem je zpracovaný. Nových firem k posouzení {firem}, nad prahem shody {d['prah']} % "
            f"{len(cil(conn, d))}. Copywriter připravil {stavy.get('hotovo', 0)} návrhů prvního oslovení")
    if bez:
        text += f" ({bez} bez e-mailu, adresu je třeba doplnit)"
    if stavy.get("chyba"):
        text += f", {stavy['chyba']} se nepodařilo"
    return text + ". Návrhy čekají na revizi v záložce Návrhy, odeslat jde i hromadně."


def dopln_adresy(conn):
    """Návrhům k revizi bez adresy doplní e-mail firmy, jakmile ho firma má. Vrací počet doplněných."""
    # Starší záznamy mají v emaily víc adres oddělených "|"; do pole Komu jde jen první.
    n = conn.execute("UPDATE navrhy SET komu = (SELECT CASE WHEN instr(f.emaily, '|') THEN substr(f.emaily, 1, instr(f.emaily, '|') - 1)"
                     " ELSE f.emaily END FROM firmy f WHERE f.ico = navrhy.ico), upraveno = datetime('now')"
                     " WHERE stav IN ('k_revizi', 'test') AND komu NOT LIKE '%@%'"
                     " AND (SELECT f.emaily FROM firmy f WHERE f.ico = navrhy.ico) LIKE '%@%'").rowcount
    conn.commit()
    return n


def postup(conn, chat=None, slozka_profilu=profil.PROFIL):
    """Posune rozpracované dávky o krok. Vrací {id dávky: stav}."""
    dopln_adresy(conn)
    vysledek = {}
    for d in conn.execute("SELECT * FROM davky WHERE stav NOT IN ('hotovo', 'chyba') ORDER BY id").fetchall():
        d = dict(d)
        stav = d["stav"]
        if stav == "sber":
            st = ulohy.stav(conn, d["sber_job"])
            if st == "hotovo":
                importuj(conn, d)
                stav = "hodnoceni"
            elif st in ("chyba", "zruseno", None):
                stav = "chyba"
                conn.execute("UPDATE davky SET poznamka = ? WHERE id = ?", ("sběr skončil: " + (st or "úloha chybí"), d["id"]))
        if stav == "hodnoceni":
            ohodnot(conn, d, chat=chat, slozka_profilu=slozka_profilu)
            if not conn.execute("SELECT 1 FROM davka_firmy df JOIN firmy f USING (ico) WHERE df.davka_id = ? AND f.fit IS NULL",
                                (d["id"],)).fetchone():
                stav = "kontakty"
        if stav == "kontakty":
            if not d["kontakty_job"]:
                if not zadej_kontakty(conn, d):
                    stav = "navrhy"
            else:
                st = ulohy.stav(conn, d["kontakty_job"])
                if st == "hotovo":
                    nacti_kontakty(conn, d)
                    stav = "navrhy"
                elif st in ("chyba", "zruseno", None):
                    conn.execute("UPDATE davky SET poznamka = ? WHERE id = ?", ("e-maily nedohledány: " + (st or "úloha chybí"), d["id"]))
                    stav = "navrhy"
        if stav == "navrhy":
            if not d["navrhy_zadany"]:
                try:
                    zadej_navrhy(conn, d, slozka_profilu=slozka_profilu)
                    d["navrhy_zadany"] = 1
                except copywriter.Chyba as e:
                    conn.execute("UPDATE davky SET poznamka = ? WHERE id = ?", (str(e)[:300], d["id"]))
            if d["navrhy_zadany"] and not conn.execute(
                    "SELECT 1 FROM copy_ukoly WHERE davka_id = ? AND stav IN ('ceka', 'bezi')", (d["id"],)).fetchone():
                stav = "hotovo"
                conn.execute("UPDATE davky SET dokonceno = datetime('now') WHERE id = ?", (d["id"],))
                notifikace.posli(zprava(conn, d))
        conn.execute("UPDATE davky SET stav = ? WHERE id = ?", (stav, d["id"]))
        conn.commit()
        vysledek[d["id"]] = stav
    return vysledek
