"""Finální čištění inzerátů ze sběru: normalizace, validace, relevance a deduplikace napříč portály.

Volá ho portaly.py na konci sběru (do inzeraty.jsonl jdou jen čisté inzeráty, vyřazené s důvodem do
vyrazene.jsonl) a JobAgent při importu do databáze (porovnání s inzeráty, které už v evidenci jsou).
Jen standardní knihovna: běží jako samostatný skript i v aplikaci. Napsal Claude pro JobAgent (2. 12. 2026).
"""
import html
import re
import unicodedata
import urllib.parse

# Role, o které uchazeč stojí (analytik, projektové a produktové řízení, data, AI, konzultace).
RELEVANTNI = re.compile(
    r"analy|project|projekt|product|produkt|owner|scrum|delivery|\bai\b|\bml\b|machine learning|data|"
    r"transform|governance|consult|konzult|architekt|architect|agile|program manag|programov[ýé] manaž|business|"
    r"process|proces|requirement|digitaliz|implementa|\bit\b|\bict\b|\bpmo\b|\bba\b|\bpm\b", re.I)
# Názvy, které relevantní slovo obsahují jen náhodou (stavební projektant, analytik v laboratoři, sklad...).
NERELEVANTNI = re.compile(
    r"skladn|řidič|ridic|prodava|pokladn|úklid|uklid|kuchař|číšn|ostrah|strážn|brigád|montér|svářeč|zedník|"
    r"zdravotn|sestra|lékař|lekar|učitel|ucitel|dělník|delnik|recepční|laborant|stavební projektant|projektant|"
    r"stavbyvedouc|elektrikář|mechanik|zámečník|obsluha|vychovatel|asistent prodeje|telefonist|call cent|"
    r"obchodní zástupce|merchandis|stážist|stáž\b|internship|intern\b|trainee|absolvent|junior", re.I)
AGENTURY = re.compile(
    r"manpower|hofmann|grafton|randstad|adecco|\bhays\b|michael page|jobs contact|personální|recruit|staffing|"
    r"agentura práce|jobsystem|good job|trenkwalder|axial personnel|start people|edelman|cpl jobs|antal|"
    r"talentor|people for people|hunters|headhunt", re.I)
MISTO = re.compile(r"praha|prague|prag\b|praga|remote|home ?office|na dálku|z domova|celá čr|česká republika|czech|"
                   r"czechia|hybrid", re.I)
NA_DALKU = r"remote|home ?office|na dálku|z domova|celá čr|česká republika|czech|czechia|hybrid"
FORMY = re.compile(r"\b(a\s*\.?\s*s|s\s*\.?\s*r\s*\.?\s*o|spol|k\s*\.?\s*s|v\s*\.?\s*o\s*\.?\s*s|se|s\s*\.?\s*p|"
                   r"z\s*\.?\s*s|o\s*\.?\s*p\s*\.?\s*s|inc|ltd|gmbh|llc|group|skupina|czech republic|česká republika|cz)\b\.?")
ROD = re.compile(r"\(\s*(m\s*/\s*[žzfw]|[žzf]\s*/\s*m|h\s*/\s*f|f\s*/\s*h|m\s*/\s*f\s*/\s*d|all genders?)\s*\)|"
                 r"\b(m|ž|z)\s*/\s*(ž|z|m)\b|/\s*k[ay]\b|\(ka\)", re.I)
SLEDOVACI = re.compile(r"^(utm_|fbclid|gclid|ref$|source$|rps$|searchid|position$|trk|refid)", re.I)
# Kterému zdroji věřit, když je stejný inzerát na více portálech: bohatší záznam (IČO, e-mail) má přednost.
PORADI = ["uradprace", "jobs.cz", "startupjobs", "cocuma", "prace.cz", "profesia", "nofluffjobs", "jobstack",
          "volnamista", "dobraprace", "wttj", "linkedin"]



def _vzor(slova):
    return "|".join(re.escape(x.strip()) for x in slova if x.strip())


def nastav(hledani):
    """Replace the default filters with the user's search settings (hledani.json): pozice_ano,
    pozice_ne, lokality. An empty or missing list keeps the default."""
    global RELEVANTNI, NERELEVANTNI, MISTO
    if _vzor(hledani.get("pozice_ano") or []):
        RELEVANTNI = re.compile(_vzor(hledani["pozice_ano"]), re.I)
    if _vzor(hledani.get("pozice_ne") or []):
        NERELEVANTNI = re.compile(_vzor(hledani["pozice_ne"]), re.I)
    if _vzor(hledani.get("lokality") or []):
        MISTO = re.compile(_vzor(hledani["lokality"]) + "|" + NA_DALKU, re.I)

def bez_diakritiky(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def text(s):
    s = html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", str(s or ""))))
    return re.sub(r"\s+", " ", s).strip(" \t-–—|,;")


def norm_firma(s):
    s = bez_diakritiky(text(s).lower()).replace("&", " a ")
    s = re.sub(r"[,.()\"'’“”]", " ", s)
    s = re.sub(FORMY, " ", s)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def norm_pozice(s):
    s = re.sub(ROD, " ", text(s).lower())
    s = bez_diakritiky(s)
    s = re.sub(r"\b(praha|prague|brno|remote|hybrid|onsite|on-site|home ?office|hpp|ico|full ?time|part ?time)\b", " ", s)
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s)  # doplňky v závorkách: (Praha 5), [SAP]
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", s).split())


def cista_url(u):
    u = text(u)
    if not re.match(r"^https?://[^\s/]+\.[^\s/]+", u):
        return ""
    p = urllib.parse.urlsplit(u)
    dotaz = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not SLEDOVACI.match(k)])
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path, dotaz, ""))


def vycisti(z):
    """Jeden inzerát: (vyčištěný záznam, None) nebo (None, důvod vyřazení)."""
    c = dict(z)
    c["pozice"] = re.sub(r"\s+", " ", re.sub(ROD, " ", text(z.get("pozice")))).strip(" -–,")
    c["firma"] = text(z.get("firma"))
    c["lokalita"] = text(z.get("lokalita"))
    c["url"] = cista_url(z.get("url"))
    c["web"] = cista_url(z.get("web")) or None
    email = text(z.get("email")).lower()
    c["email"] = email if re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[a-z]{2,}", email) else None
    c["ico"] = re.sub(r"\D", "", str(z.get("ico") or "")).zfill(8) if z.get("ico") else ""
    if not c["url"]:
        return None, "chybí nebo neplatná URL"
    if not c["pozice"] or len(c["pozice"]) > 200:
        return None, "chybí název pozice"
    if not c["firma"]:
        return None, "chybí firma"
    if c["lokalita"] and not MISTO.search(c["lokalita"]):
        return None, "mimo Prahu"
    if AGENTURY.search(c["firma"]):
        return None, "personální agentura"
    if NERELEVANTNI.search(c["pozice"]):
        return None, "nerelevantní pozice"
    # Úřad práce uvádí místo názvu často jen profesi podle CZ-ISCO; když sedí kód profese, název se nehodnotí.
    if not z.get("relevantni") and not RELEVANTNI.search(c["pozice"]):
        return None, "nerelevantní pozice"
    return c, None


def klic(z):
    return (norm_firma(z["firma"]) or z.get("ico"), norm_pozice(z["pozice"]))


def _skore(z):
    portal = z.get("portal") or ""
    return (bool(z.get("ico")), bool(z.get("email")), bool(z.get("web")),
            -(PORADI.index(portal) if portal in PORADI else len(PORADI)))


def deduplikuj(zaznamy):
    """Sloučí stejné inzeráty: stejná URL, nebo stejná firma a stejný název pozice na jiném portálu.
    Ponechá nejbohatší záznam, doplní mu chybějící IČO, web a e-mail z ostatních a uloží jejich URL a portály."""
    skupiny, poradi = {}, []
    for z in zaznamy:
        k = klic(z)
        if k not in skupiny:
            skupiny[k] = []
            poradi.append(k)
        skupiny[k].append(z)
    vysledek, duplicit = [], 0
    for k in poradi:
        sk = skupiny[k]
        nejlepsi = dict(max(sk, key=_skore))
        for z in sk:
            for pole in ("ico", "web", "email", "lokalita", "klicove_slovo"):
                nejlepsi[pole] = nejlepsi.get(pole) or z.get(pole)
        urls = list(dict.fromkeys(z["url"] for z in sk))
        nejlepsi["duplicity"] = [u for u in urls if u != nejlepsi["url"]]
        nejlepsi["portaly"] = list(dict.fromkeys(z.get("portal") for z in sk if z.get("portal")))
        duplicit += len(sk) - 1
        vysledek.append(nejlepsi)
    return vysledek, duplicit


def zpracuj(zaznamy):
    """Celý průchod: vyčistí, vyřadí s důvodem, deduplikuje. Vrací (čisté, vyřazené, statistika)."""
    ciste, vyrazene, duvody = [], [], {}
    for z in zaznamy:
        if not z:
            continue
        c, duvod = vycisti(z)
        if c:
            ciste.append(c)
        else:
            vyrazene.append(dict(z, duvod=duvod))
            duvody[duvod] = duvody.get(duvod, 0) + 1
    unikatni, duplicit = deduplikuj(ciste)
    stat = {"na_vstupu": len([z for z in zaznamy if z]), "vyrazeno": duvody, "duplicit": duplicit,
            "cistych": len(unikatni), "firem": len({norm_firma(z["firma"]) for z in unikatni})}
    return unikatni, vyrazene, stat
