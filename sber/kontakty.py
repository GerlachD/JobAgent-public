"""Dohledá firmám z vybrane.json kontaktní osobu, web a e-maily. Zapíše kontakty.json.

1. Inzeráty: kontaktní osoba, odkaz na reakci a e-maily v textu (jobs.cz skutečné adresy obvykle skrývá).
2. Web firmy: zadaný, jinak z profilu firmy na jobs.cz (odkaz /fp/ v inzerátu), jinak z vyhledávání Seznamu.
3. Na webu: úvodní stránka a odkazy na kontakty, kariéru a o nás; e-maily z mailto i z textu.
Spuštění: python3 kontakty.py <složka>. Versionováno v apps/kariera/sber, nasazuje JobAgent.
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

D = sys.argv[1].rstrip("/") + "/"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept-Language": "cs,en;q=0.8"}
MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[a-z]{2,}")
PORTALY = ("jobs.cz", "almacareer", "lmc.eu", "teamio", "prace.cz", "linkedin", "facebook", "instagram", "youtube",
           "twitter", "x.com", "bit.ly", "google", "apple.com", "typekit", "gstatic", "unpkg", "seznam.cz", "cvonline",
           "personaloatrankos", "recruitment.lv", "profesia", "startupjobs", "cocuma", "glassdoor", "tiktok")
STRANKY = re.compile(r"kontakt|contact|kariera|kariéra|career|jobs|prace|práce|o-nas|about|team|tym|tým", re.I)
SMETI = re.compile(r"\.(png|jpe?g|gif|svg|webp)$|^(example|test|name|jmeno|email|your)@|sentry|wixpress|@2x", re.I)


def stahni(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
            return r.geturl(), r.read(1_500_000).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - síť; stránku vynechat
        return url, ""


def emaily(h):
    h = html.unescape(h).replace("[at]", "@").replace("(at)", "@").replace(" (zavináč) ", "@")
    return {m.lower().rstrip(".") for m in MAIL.findall(urllib.parse.unquote(h)) if not SMETI.search(m)}


def viditelny_text(h, n):
    """Čitelný text stránky bez skriptů, stylů a navigace, zkrácený na n znaků (podklad pro sumář firmy)."""
    h = re.sub(r"(?is)<(script|style|noscript|svg|nav|header|footer)[^>]*>.*?</\1>", " ", h)
    meta = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', h, re.I)
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()
    return ((html.unescape(meta.group(1)) + " | ") if meta else "") + t[:n]


def cizi(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    return not host or any(p in host for p in PORTALY)


def inzerat(url):
    _, h = stahni(url)
    o = {"url": url, "kontakt": "", "emaily": sorted(emaily(h)), "odkaz_reakce": "", "profil": "",
         "text": viditelny_text(h, 3000) if h else ""}
    i = h.find("Kontaktní údaje")
    if i >= 0:
        casti = [c.strip() for c in html.unescape(re.sub(r"<[^>]+>", "|", h[i:i + 1500])).split("|") if c.strip()]
        if len(casti) > 1 and not re.search(r"\d{3}", casti[1]):
            o["kontakt"] = casti[1]
    m = re.search(r'href="(https?://[^"]+)"[^>]*data-test="[^"]*(reply|respond|apply)[^"]*"', h)
    if m:
        o["odkaz_reakce"] = html.unescape(m.group(1))
    m = re.search(r'href="(https://www\.jobs\.cz/fp/[^"/]+/)', h)
    if m:
        o["profil"] = m.group(1)
    return o


def web_z_profilu(url):
    """Profil firmy na jobs.cz: první odkaz mimo portály a sociální sítě v bloku o firmě."""
    _, h = stahni(url)
    i = h.find("dozvědět více")
    blok = h[i:i + 3000] if i >= 0 else h
    for u in re.findall(r'href="(https?://[^"]+)"', blok):
        if not cizi(u):
            return html.unescape(u)
    return ""


def hledej_web(nazev):
    """Web firmy z vyhledávání Seznamu: první výsledek mimo portály, mapy a encyklopedie."""
    _, h = stahni("https://search.seznam.cz/?q=" + urllib.parse.quote_plus(nazev))
    for u in re.findall(r'href="(https?://[^"]+)"', h):
        u = html.unescape(u)
        if not cizi(u) and not re.search(r"seznam|mapy\.|wikipedia|firmy\.cz|kurzy\.cz|rejstrik|finstat|penize\.cz|zive\.cz", u):
            p = urllib.parse.urlparse(u)
            return f"{p.scheme}://{p.netloc}/"
    return ""


def z_webu(web):
    if not web:
        return "", [], "", ""
    if not web.startswith("http"):
        web = "https://" + web
    konec, h = stahni(web)
    if not h:
        return web, [], "", ""
    host = urllib.parse.urlparse(konec).netloc.lower().removeprefix("www.")
    nalez = emaily(h)
    odkazy = []
    for u in re.findall(r'href="([^"#]+)"', h):
        u = urllib.parse.urljoin(konec, html.unescape(u))
        if urllib.parse.urlparse(u).netloc.lower().removeprefix("www.") == host and STRANKY.search(u) and u not in odkazy:
            odkazy.append(u)
    for _, s in map(stahni, odkazy[:6]):
        nalez |= emaily(s)
    # Adresy na doméně firmy mají přednost; cizí (agentury, dodavatelé webu) jen když jiná není.
    vlastni = sorted(e for e in nalez if e.split("@")[1].endswith(host.split(".", 1)[-1] if host.count(".") > 1 else host))
    kariera = next((u for u in odkazy if re.search(r"kariera|kariéra|career|jobs|prace-u-nas|volna-mista|volné-pozice", u, re.I)), "")
    return konec, vlastni or sorted(nalez), kariera, viditelny_text(h, 2000)


def firma(f):
    f["inzeraty"] = [inzerat(u) for u in f["url"][:3]]
    web = f.get("web") or ""
    if not web:
        profil = next((z["profil"] for z in f["inzeraty"] if z["profil"]), "")
        web = web_z_profilu(profil) if profil else ""
    if not web:
        web = hledej_web(f["nazev"])
    f["web"], f["web_emaily"], f["kariera"], f["web_text"] = z_webu(web)
    return f


firmy = json.load(open(D + "vybrane.json", encoding="utf-8"))
with ThreadPoolExecutor(4) as ex:
    firmy = list(ex.map(firma, firmy))
json.dump(firmy, open(D + "kontakty.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("firem", len(firmy), "s webem", sum(1 for f in firmy if f["web"]),
      "s e-mailem z webu", sum(1 for f in firmy if f["web_emaily"]))
