"""Sběr inzerátů z kariérních portálů pro JobAgent (Praha, analytické, projektové, produktové a AI pozice).

Portály: jobs.cz, prace.cz, Profesia, StartupJobs, Cocuma, LinkedIn (veřejné výsledky bez přihlášení), Jobstack.it,
No Fluff Jobs, DobráPráce, VolnáMísta, Úřad práce ČR (otevřená data MPSV) a Welcome to the Jungle.
Vynechané: Indeed, Jooble a JenPráce blokují roboty (403/429), ITjobs.cz neuvádí zaměstnavatele,
Práce za rohem, Fajn-brigády a Tymbe jsou brigády nebo mobilní aplikace.
Na konci projde všechno cisteni.py: do inzeraty.jsonl jdou jen čisté a deduplikované inzeráty, vyřazené
s důvodem do vyrazene.jsonl, souhrn do cisteni.json.
Výstup: inzeraty.jsonl ve stejné složce, jeden řádek na inzerát:
  {portal, klicove_slovo, pozice, firma, lokalita, url, web, email, ico, duplicity, portaly}
Portál, který neodpoví nebo změnil stránku, se přeskočí a vypíše se u něj 0; ostatní běží dál.
Spuštění: python3 portaly.py [složka] [portál ...]. Napsal Claude pro JobAgent (24. 11. 2026).
"""
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

KLICOVA_SLOVA = ["business analytik", "IT analytik", "systémový analytik", "data analyst", "projektový manažer IT",
                 "project manager", "product manager", "product owner", "scrum master", "delivery manager",
                 "AI engineer", "machine learning"]
# Pro portály bez hledání (StartupJobs, Cocuma): pozice se filtrují podle názvu.
POZICE = re.compile(r"analy|project|projekt|product|produkt|owner|scrum|delivery|\bai\b|machine|\bml\b|data|"
                    r"transform|governance|consult|konzult|architekt|agile|program", re.I)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept-Language": "cs,en;q=0.8"}
STRANEK = 5
PRAHA_KOD = 554782  # kód obce Praha (RÚIAN), jak ho používá MPSV i ARES


def stahni(url, accept=None, pokusu=2):
    hlavicky = dict(UA, **({"Accept": accept} if accept else {}))
    for i in range(pokusu):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hlavicky), timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 - síť; po druhém pokusu stránku vynechat
            if i + 1 == pokusu:
                print("  chyba", url[:90], str(e)[:80], file=sys.stderr)
            time.sleep(2)
    return ""


def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def inz(portal, slovo, pozice, firma, lokalita, url, web=None, email=None):
    pozice, firma = text(pozice), text(firma)
    if not pozice or not firma or not url:
        return None
    return {"portal": portal, "klicove_slovo": slovo, "pozice": pozice, "firma": firma, "lokalita": text(lokalita),
            "url": url, "web": web, "email": email}


# --- jednotlivé portály: každý vrací seznam inzerátů pro jedno klíčové slovo (nebo pro celý portál) ---

def jobs_cz(slovo):
    out = []
    for n in range(1, STRANEK + 1):
        h = stahni(f"https://www.jobs.cz/prace/praha/?q%5B%5D={urllib.parse.quote(slovo)}&page={n}")
        karty = h.split('class="SearchResultCard"')[1:]
        for k in karty:
            poz = re.search(r'data-test-ad-title="([^"]*)"', k)
            url = re.search(r'href="([^"]*https://www\.jobs\.cz/rpd/\d+)', k)
            casti = k.split('data-test="serp-locality"')
            firmy = re.findall(r'<span translate="no">(.*?)</span>', casti[0])
            lok = re.search(r">(.*?)</li>", casti[1], re.S) if len(casti) > 1 else None
            if poz and url and firmy:
                out.append(inz("jobs.cz", slovo, poz.group(1), firmy[-1], lok.group(1) if lok else "", url.group(1)))
        if len(karty) < 10:
            break
    return out


def prace_cz(slovo):
    out = []
    for n in range(1, STRANEK + 1):
        h = stahni(f"https://www.prace.cz/nabidky/praha/?q%5B%5D={urllib.parse.quote_plus(slovo)}&page={n}")
        karty = h.split('data-testid="job-card-title"')[1:]
        for k in karty:
            a = re.search(r'data-testid="advert-link"[^>]*href="([^"?]+)[^"]*"[^>]*>(.*?)</a>', k[:1500], re.S)
            pole = [x for x in (html.unescape(s).strip() for s in re.sub(r"<[^>]+>", "|", k[:4000]).split("|")) if x]
            def za(stitek):
                return next((pole[i + 2] for i, x in enumerate(pole[:-2]) if x == stitek and pole[i + 1] == ":"), "")
            if a:
                out.append(inz("prace.cz", slovo, a.group(2), za("Název firmy"), za("Lokalita"),
                               urllib.parse.urljoin("https://www.prace.cz/", a.group(1))))
        if len(karty) < 10:
            break
    return out


def profesia(slovo):
    out = []
    for n in range(1, STRANEK + 1):
        h = html.unescape(stahni("https://www.profesia.cz/prace/praha/?search_anywhere="
                                 f"{urllib.parse.quote_plus(slovo)}&page_num={n}"))
        karty = h.split('<li class="list-row"')[1:]
        for k in karty:
            a = re.search(r'<h2><a[^>]*href="(/prace/[^"?]+)[^"]*"[^>]*>(.*?)</a>', k, re.S)
            f = re.search(r"class='employer'>(.*?)</span>", k, re.S)
            lok = re.search(r"class='job-location'>(.*?)</span>", k, re.S)
            if a and f:
                out.append(inz("profesia", slovo, a.group(2), f.group(1), lok.group(1) if lok else "",
                               "https://www.profesia.cz" + a.group(1)))
        if len(karty) < 10:
            break
    return out


def linkedin(slovo):
    out = []
    for start in range(0, 100, 25):
        h = stahni("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords="
                   f"{urllib.parse.quote(slovo)}&location=Prague%2C%20Czechia&start={start}")
        karty = h.split('class="base-card')[1:]
        for k in karty:
            url = re.search(r'href="(https://[a-z]+\.linkedin\.com/jobs/view/[^"?]+)', k)
            poz = re.search(r'base-search-card__title">(.*?)</h3>', k, re.S)
            f = re.search(r'base-search-card__subtitle">(.*?)</h4>', k, re.S)
            lok = re.search(r'job-search-card__location">(.*?)</span>', k, re.S)
            if url and poz and f:
                out.append(inz("linkedin", slovo, poz.group(1), f.group(1), lok.group(1) if lok else "", url.group(1)))
        if len(karty) < 10:
            break
        time.sleep(1.5)  # LinkedIn při rychlé sérii vrací 429
    return out


def cocuma(_slovo=None):
    """Cocuma nemá hledání v URL; projde všechny stránky a nechá pozice podle názvu."""
    out = []
    for n in range(1, 40):
        h = stahni("https://www.cocuma.cz/jobs/" + (f"page/{n}/" if n > 1 else ""))
        karty = re.findall(r'<a\s+class="\s*job-thumbnail[^"]*"\s+href="([^"]+)"\s+title="([^"]*)".*?'
                           r'job-thumbnail-company[^>]*>(.*?)</p>.*?(?:job-thumbnail-city[^>]*>(.*?)</p>|</a>)', h, re.S)
        for href, poz, firma, mesto in karty:
            if POZICE.search(poz) and (not mesto or "praha" in mesto.lower() or "prague" in mesto.lower()):
                out.append(inz("cocuma", None, poz, firma, mesto, urllib.parse.urljoin("https://www.cocuma.cz/", href)))
        if not karty:
            break
    return out


def nazev_nabidky(jmena, slug):
    """Název nabídky StartupJobs: česky, jinak v jiném jazyce (anglické nabídky nemají cs), jinak čitelný slug."""
    jmena = jmena if isinstance(jmena, dict) else {}
    nazev = jmena.get("cs") or next((v for v in jmena.values() if v), "")
    return nazev or slug.replace("-", " ").capitalize()


def startupjobs(_slovo=None):
    """StartupJobs: seznam nabídek ze sitemap, detail a firma z veřejného API (back.startupjobs.cz)."""
    mapa = stahni("https://www.startupjobs.cz/sitemap/offers.xml")
    nabidky = [(int(i), s) for i, s in re.findall(r"<loc>https://www\.startupjobs\.cz/nabidka/(\d+)/([^<]+)</loc>", mapa)
               if POZICE.search(s.replace("-", " "))]
    firmy = {}

    def jedna(par):
        oid, slug = par
        try:
            o = json.loads(stahni(f"https://back.startupjobs.cz/api/offers/{oid}", accept="application/ld+json") or "{}")
        except ValueError:
            return None
        mista = [(m.get("name") or {}).get("cs", "") for m in o.get("locations") or []]
        if mista and not any("praha" in m.lower() for m in mista):
            return None
        cid = o.get("company")
        if cid not in firmy:
            try:
                firmy[cid] = (json.loads(stahni(f"https://back.startupjobs.cz/api/companies/{cid}",
                                                accept="application/ld+json") or "{}").get("profile") or {})
            except ValueError:
                firmy[cid] = {}
        p = firmy[cid]
        return inz("startupjobs", None, nazev_nabidky(o.get("name"), slug), p.get("name"), ", ".join(mista),
                   f"https://www.startupjobs.cz/nabidka/{oid}/{slug}", web=p.get("web"), email=p.get("email"))

    with ThreadPoolExecutor(4) as ex:
        return list(ex.map(jedna, nabidky))


def jobstack(slovo):
    """Jobstack.it: IT nabídky, hledání podle slova s lokalitou Praha."""
    out = []
    for n in range(1, STRANEK + 1):
        h = stahni(f"https://www.jobstack.it/it-jobs?keywords={urllib.parse.quote_plus(slovo)}&locations=Praha&page={n}")
        karty = h.split('class="jobposts-item"')[1:]
        for k in karty:
            url = re.search(r'href="(/it-job/[^"?]+)"', k)
            poz = re.search(r"<h3>(.*?)</h3>", k, re.S)
            stitky = re.findall(r'custom-profile-label--secondary">\s*<span class="icon ([^"]+)"[^>]*></span>\s*<span>(.*?)</span>', k, re.S)
            firma = next((t for ikona, t in stitky if "building" in ikona), "")
            lok = next((t for ikona, t in stitky if "pin" in ikona), "")
            if url and poz:
                out.append(inz("jobstack", slovo, poz.group(1), firma, lok, "https://www.jobstack.it" + url.group(1)))
        if len(karty) < 10:
            break
    return out


def nofluffjobs(_slovo=None):
    """No Fluff Jobs: veřejné vyhledávací API, všechny nabídky s místem v Praze, pozice podle názvu."""
    out = []
    for strana in range(1, 6):
        telo = json.dumps({"criteriaSearch": {"city": ["praha"]}, "page": strana}).encode()
        req = urllib.request.Request("https://nofluffjobs.com/api/search/posting?pageTo=%d&pageSize=100&salaryCurrency=CZK"
                                     "&salaryPeriod=month&region=cz&language=cs-CZ" % strana, telo,
                                     dict(UA, **{"Content-Type": "application/infiniteSearch+json"}))
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                d = json.load(r)
        except Exception as e:  # noqa: BLE001 - síť
            print("  chyba nofluffjobs", str(e)[:80], file=sys.stderr)
            break
        for p in d.get("postings") or []:
            mista = [m for m in (p.get("location") or {}).get("places") or []
                     if (m.get("country") or {}).get("code") == "CZE" or (m.get("city") or "").lower() in ("praha", "prague")]
            if mista and POZICE.search(p.get("title") or ""):
                out.append(inz("nofluffjobs", None, p.get("title"), p.get("name"), mista[0].get("city"),
                               "https://nofluffjobs.com/cz/job/" + mista[0].get("url", p.get("url", ""))))
        if strana >= (d.get("totalPages") or 1):
            break
    return out


def dobraprace(_slovo=None):
    """DobráPráce.cz: kategorie Informační technologie v Praze (hledání jde jen formulářem)."""
    h = stahni("https://www.dobraprace.cz/informacni-technologie/praha/")
    out = []
    for k in h.split('class="jobOffer"')[1:]:
        a = re.search(r'class="joboffer__title" href="([^"]+)"[^>]*>(.*?)</a>', k, re.S)
        f = re.search(r'joboffer__zadavatel"[^>]*>(.*?)</div>', k, re.S)
        lok = re.search(r'joboffer__region"[^>]*>(.*?)</div>', k, re.S)
        if a and f and POZICE.search(text(a.group(2))):
            out.append(inz("dobraprace", None, a.group(2), f.group(1), lok.group(1) if lok else "Praha", a.group(1)))
    return out


def volnamista(_slovo=None):
    """VolnáMísta.cz: nejnovější pražské nabídky (data stránky v __NEXT_DATA__), pozice podle názvu."""
    out = []
    for n in range(1, 41):
        h = stahni("https://www.volnamista.cz/praha" + (f"?strana={n}" if n > 1 else ""))
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
        try:
            inzeraty = json.loads(m.group(1))["props"]["pageProps"].get("jobAdverts") or [] if m else []
        except (ValueError, KeyError):
            inzeraty = []
        for a in inzeraty:
            if POZICE.search(a.get("name") or ""):
                lok = a.get("locality") or {}
                out.append(inz("volnamista", None, a.get("name"), (a.get("premise") or {}).get("name"),
                               lok.get("municipality") or lok.get("district") or "Praha",
                               f"https://www.volnamista.cz/nabidka-prace/{a.get('seo_name')}/{a.get('id')}"))
        if len(inzeraty) < 20:
            break
    return out


# CZ-ISCO profese, které odpovídají hledané roli i bez výmluvného názvu: systémoví analytici (2511), analytici
# organizace a řízení (2421), řídící pracovníci v ICT (1330), datoví a statističtí specialisté (2120), manažeři
# strategie a plánování (1213). Vývojáře, testery a správce sítí (2512–2529) nebereme, ti jdou jen podle názvu.
ISCO = ("2511", "2421", "1330", "2120", "1213")


def uradprace(_slovo=None):
    """Úřad práce ČR: otevřená data MPSV (denní export všech volných míst) s IČO a kontaktem zaměstnavatele.
    Soubor má přes 180 MB, proto se čte po jednotlivých položkách a celý se v paměti nedrží."""
    import gzip
    out = []
    try:
        req = urllib.request.Request("https://data.mpsv.cz/od/soubory/volna-mista/volna-mista.json.gz", headers=UA)
        with urllib.request.urlopen(req, timeout=120) as r, gzip.open(r, "rt", encoding="utf-8") as f:
            buf = None
            for radek in f:
                if radek.startswith("    {"):
                    buf = [radek]
                elif buf is not None:
                    buf.append(radek)
                    if radek.startswith("    }"):
                        x = json.loads("".join(buf).rstrip().rstrip(","))
                        buf = None
                        z = _uradprace_jedno(x)
                        if z:
                            out.append(z)
    except Exception as e:  # noqa: BLE001 - síť nebo změna formátu: portál přeskočit
        print("  chyba uradprace", str(e)[:120], file=sys.stderr)
    return out


def _uradprace_jedno(x):
    if ((x.get("mistoVykonuPrace") or {}).get("obec") or {}).get("id") != f"Obec/{PRAHA_KOD}":
        return None
    isco = ((x.get("profeseCzIsco") or {}).get("id") or "")[len("CzIsco/"):]
    nazev = (x.get("pozadovanaProfese") or {}).get("cs") or ""
    relevantni = isco.startswith(ISCO)
    if not (relevantni or POZICE.search(nazev)):
        return None
    zam = x.get("zamestnavatel") or {}
    kontakt = (x.get("prvniKontaktSeZamestnavatelem") or {})
    email = ((kontakt.get("komuSeHlasit") or {}).get("email") or (kontakt.get("kdeSeHlasit") or {}).get("email"))
    z = inz("uradprace", None, nazev, zam.get("nazev"), "Praha",
            f"https://www.uradprace.cz/web/cz/vyhledani-volnych-mist#/volna-mista-detail/{x.get('portalId')}",
            web=x.get("urlAdresa"), email=email)
    if z:
        z["ico"] = zam.get("ico") or ""
        z["relevantni"] = relevantni  # pro cisteni.py: profese sedí podle kódu, název se nehodnotí
    return z


def wttj(_slovo=None):
    """Welcome to the Jungle: pražské nabídky ze sitemap (stránky jsou v JS); pozice a firma z adresy nabídky."""
    import gzip
    out = []
    for i in range(12):
        try:
            req = urllib.request.Request(f"https://www.welcometothejungle.com/sitemaps/job-listings.{i}.xml.gz", headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                xml = gzip.decompress(r.read()).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - další soubor sitemap už není
            break
        for url, firma, slug in re.findall(r"<loc>(https://www\.welcometothejungle\.com/(?:cs|en)/companies/([^/]+)/jobs/([^<]+))</loc>", xml):
            nazev, _, misto = slug.partition("_")
            if re.search(r"prague|praha", misto) and POZICE.search(nazev.replace("-", " ")):
                out.append(inz("wttj", None, nazev.replace("-", " ").capitalize(), firma.replace("-", " ").title(), "Praha", url))
    return out


PORTALY = {"jobs.cz": jobs_cz, "prace.cz": prace_cz, "profesia": profesia, "linkedin": linkedin, "jobstack": jobstack}
CELE = {"cocuma": cocuma, "startupjobs": startupjobs, "nofluffjobs": nofluffjobs, "dobraprace": dobraprace,
        "volnamista": volnamista, "uradprace": uradprace, "wttj": wttj}


def nacti_hledani(slozka):
    """Search settings written by JobAgent into <folder>/hledani.json; missing file = defaults."""
    try:
        return json.loads((Path(slozka) / "hledani.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def main(argv):
    global KLICOVA_SLOVA, POZICE
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import cisteni
    slozka = Path(argv[0]) if argv else Path(__file__).parent
    hledani = nacti_hledani(slozka)
    cisteni.nastav(hledani)
    KLICOVA_SLOVA = hledani.get("klicova_slova") or KLICOVA_SLOVA
    if hledani.get("pozice_ano"):
        POZICE = cisteni.RELEVANTNI
    vybrane = set(argv[1:]) or set(hledani.get("portaly") or []) or set(PORTALY) | set(CELE)
    vybrane &= set(PORTALY) | set(CELE)
    vse = {}
    for jmeno in sorted(vybrane):
        try:
            if jmeno in PORTALY:
                # LinkedIn po jednom slově (429 při souběhu), ostatní po čtyřech.
                with ThreadPoolExecutor(1 if jmeno == "linkedin" else 4) as ex:
                    vysledky = [x for seznam in ex.map(PORTALY[jmeno], KLICOVA_SLOVA) for x in seznam]
            else:
                vysledky = CELE[jmeno]()
        except Exception as e:  # noqa: BLE001 - jeden rozbitý portál nesmí shodit sběr ostatních
            print(f"{jmeno}: chyba {str(e)[:120]}", file=sys.stderr)
            vysledky = []
        nove = {x["url"]: x for x in vysledky if x and x["url"] not in vse}
        vse.update(nove)
        print(f"{jmeno}: {len(nove)} inzerátů")
    ciste, vyrazene, stat = cisteni.zpracuj(list(vse.values()))
    for soubor, radky in (("inzeraty.jsonl", ciste), ("vyrazene.jsonl", vyrazene)):
        with open(slozka / soubor, "w", encoding="utf-8") as f:
            for x in radky:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
    stat["portaly"] = {p: sum(1 for x in ciste if p in x.get("portaly", [])) for p in sorted(vybrane)}
    (slozka / "cisteni.json").write_text(json.dumps(stat, ensure_ascii=False, indent=1), encoding="utf-8")
    print("staženo", stat["na_vstupu"], "inzerátů; vyřazeno", sum(stat["vyrazeno"].values()), stat["vyrazeno"],
          "; sloučeno duplicit", stat["duplicit"], "; čistých", stat["cistych"], "z", stat["firem"], "firem")


if __name__ == "__main__":
    main(sys.argv[1:])
