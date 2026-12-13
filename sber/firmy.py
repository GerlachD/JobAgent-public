"""Z inzerátů všech portálů (inzeraty.jsonl) a z rejstříku ARES sestaví kandidáty pro JobAgent.

1. Firmy z inzerátů: IČO, obchodní jméno, obor (NACE) a velikost z ARES podle názvu.
2. Rejstřík: pražské firmy s převažujícím oborem programování (CZ-NACE 6210) a 50+ zaměstnanci,
   i když zrovna nic neinzerují.
3. Vyřadí personální agentury (NACE 78), firmy pod 50 zaměstnanců z rejstříku a firmy z osloveno.txt.
Výstup: kandidati.jsonl {firma, ico, obchodni_jmeno, nace, velikost, software, zdroje, pozice, url_nabidek, web, email}.
Dotazy na ARES se ukládají do ares_cache.jsonl, opakovaný běh se ptá jen na nové firmy.
Spuštění: python3 firmy.py [složka]. Napsal Claude pro JobAgent (24. 11. 2026).
"""
import json
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://ares.gov.cz/ekonomicke-subjekty-v-be/rest/ekonomicke-subjekty"
PRAHA = 554782
OBORY = ["6210"]  # ARES zná jen nové CZ-NACE; 6210 = programování (ostatní IT kódy vrací 0)
FORMY = r"\b(a\s*\.?\s*s|s\s*\.?\s*r\s*\.?\s*o|spol|s\s*r\s*o|k\s*\.?\s*s|v\s*\.?\s*o\s*\.?\s*s|se|inc|ltd|gmbh|skupina|group|czech republic|česká republika|cz)\b\.?"
VLNA3 = Path(__file__).resolve().parent.parent / "vlna3"
ZAMEK, POSLEDNI = threading.Lock(), [0.0]


def norm(s):
    s = "".join(c for c in unicodedata.normalize("NFKD", (s or "").lower()) if not unicodedata.combining(c))
    return " ".join(re.sub(FORMY, " ", re.sub(r"[,.()]", " ", s)).split())


def volej(url, body=None):
    """ARES blokuje rychlé série (403 na minutu): nejvýš 3 dotazy za sekundu, při 403/429 čekat."""
    data = json.dumps(body).encode() if body else None
    for _ in range(6):
        with ZAMEK:
            time.sleep(max(0, POSLEDNI[0] + 0.35 - time.time()))
            POSLEDNI[0] = time.time()
        req = urllib.request.Request(url, data, {"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429):
                return {}
            time.sleep(30)
        except Exception:  # noqa: BLE001 - síť
            time.sleep(5)
    return {}


def velikost(kat):
    try:
        c = int(kat)
    except (TypeError, ValueError):
        return ""
    return "50-249" if 230 <= c <= 310 else "250+" if c >= 320 else "pod 50"


def detail(ico):
    z = (volej(API + "-res/" + ico).get("zaznamy") or [{}])[0]
    nace = str(z.get("czNacePrevazujici") or "")
    return nace, velikost((z.get("statistickeUdaje") or {}).get("kategoriePoctuPracovniku"))


def podle_jmena(firma):
    jmena = [firma, " ".join(firma.split()[:-1])] if len(firma.split()) > 1 else [firma]
    for jmeno in jmena:
        hity = [h for h in volej(API + "/vyhledat", {"obchodniJmeno": jmeno, "pocet": 5}).get("ekonomickeSubjekty", [])
                if h.get("ico")]
        if hity:
            chci = norm(firma)
            h = (next((h for h in hity if norm(h["obchodniJmeno"]) == chci), None)
                 or next((h for h in hity if chci and norm(h["obchodniJmeno"]).startswith(chci)), None))
            if h:  # bez shody jména raději bez IČO než cizí firma
                nace, vel = detail(h["ico"])
                return {"ico": h["ico"], "obchodni_jmeno": h["obchodniJmeno"], "nace": nace, "velikost": vel}
    return {"ico": "", "obchodni_jmeno": "", "nace": "", "velikost": ""}


def nacti_cache(slozka):
    cache = {}
    # Firmy dohledané už ve třetí vlně (jobs.cz) se znovu nehledají.
    for p in (VLNA3 / "portal_firmy.jsonl", slozka / "ares_cache.jsonl"):
        if p.is_file():
            for r in (json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()):
                cache[r["firma"]] = {k: r.get(k, "") for k in ("ico", "obchodni_jmeno", "nace", "velikost")}
    return cache


def z_rejstriku():
    """Pražské firmy z oboru programování s 50+ zaměstnanci: [{ico, obchodni_jmeno, nace, velikost}]."""
    out = []
    for nace in OBORY:
        start = 0
        while True:
            d = volej(API + "/vyhledat", {"czNace": [nace], "sidlo": {"kodObce": PRAHA}, "pocet": 100, "start": start})
            subjekty = d.get("ekonomickeSubjekty") or []
            out += [{"ico": s["ico"], "obchodni_jmeno": s["obchodniJmeno"], "nace": nace} for s in subjekty if s.get("ico")]
            start += 100
            if not subjekty or start >= (d.get("pocetCelkem") or 0):
                break
    return out


def main(argv):
    global OBORY
    slozka = Path(argv[0]) if argv else Path(__file__).parent
    try:
        OBORY = json.loads((slozka / "hledani.json").read_text(encoding="utf-8")).get("obory") or OBORY
    except FileNotFoundError:
        pass
    inzeraty = [json.loads(x) for x in (slozka / "inzeraty.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    cache = nacti_cache(slozka)
    nove = sorted({i["firma"] for i in inzeraty if not i.get("ico")} - set(cache))
    zamek = threading.Lock()

    def dohledej(firma):
        r = podle_jmena(firma)
        with zamek, open(slozka / "ares_cache.jsonl", "a", encoding="utf-8") as f:
            cache[firma] = r
            f.write(json.dumps({"firma": firma, **r}, ensure_ascii=False) + "\n")

    with ThreadPoolExecutor(3) as ex:
        list(ex.map(dohledej, nove))
    print("ARES podle jména:", len(nove), "nových dotazů,", sum(1 for f in cache.values() if f["ico"]), "firem s IČO v cache")

    # Inzeráty s IČO (Úřad práce) se podle jména nehledají; z ARES se doplní jen obor a velikost.
    s_ico = sorted({i["ico"] for i in inzeraty if i.get("ico")} - {k[4:] for k in cache if k.startswith("ico:")})

    def podle_ico(ico):
        nace, vel = detail(ico)
        with zamek, open(slozka / "ares_cache.jsonl", "a", encoding="utf-8") as f:
            cache["ico:" + ico] = {"ico": ico, "obchodni_jmeno": "", "nace": nace, "velikost": vel}
            f.write(json.dumps({"firma": "ico:" + ico, **cache["ico:" + ico]}, ensure_ascii=False) + "\n")

    with ThreadPoolExecutor(3) as ex:
        list(ex.map(podle_ico, s_ico))
    print("ARES podle IČO:", len(s_ico), "nových dotazů")

    firmy = {}
    for i in inzeraty:
        a = (dict(cache.get("ico:" + i["ico"]) or {}, ico=i["ico"], obchodni_jmeno=i["firma"]) if i.get("ico")
             else cache.get(i["firma"]) or {})
        klic = a.get("ico") or "jmeno:" + norm(i["firma"])
        f = firmy.setdefault(klic, {"firma": i["firma"], "ico": a.get("ico", ""), "obchodni_jmeno": a.get("obchodni_jmeno", ""),
                                    "nace": a.get("nace", ""), "velikost": a.get("velikost", ""), "zdroje": [], "pozice": [],
                                    "url_nabidek": [], "web": None, "email": None})
        for k, v in (("zdroje", i["portal"]), ("pozice", i["pozice"]), ("url_nabidek", i["url"])):
            if v not in f[k]:
                f[k].append(v)
        f["web"] = f["web"] or i.get("web")
        f["email"] = f["email"] or i.get("email")

    rejstrik = z_rejstriku()
    pridano = 0
    for r in rejstrik:
        if r["ico"] in firmy:
            if "ARES obor" not in firmy[r["ico"]]["zdroje"]:
                firmy[r["ico"]]["zdroje"].append("ARES obor")
            continue
        nace, vel = (cache.get("ico:" + r["ico"]) or {}).get("nace"), (cache.get("ico:" + r["ico"]) or {}).get("velikost")
        if vel is None:
            nace, vel = detail(r["ico"])
            with open(slozka / "ares_cache.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"firma": "ico:" + r["ico"], "ico": r["ico"], "obchodni_jmeno": r["obchodni_jmeno"],
                                    "nace": nace, "velikost": vel}, ensure_ascii=False) + "\n")
        if vel in ("50-249", "250+"):
            firmy[r["ico"]] = {"firma": r["obchodni_jmeno"], "ico": r["ico"], "obchodni_jmeno": r["obchodni_jmeno"],
                               "nace": nace or r["nace"], "velikost": vel, "zdroje": ["ARES obor"], "pozice": [],
                               "url_nabidek": [], "web": None, "email": None}
            pridano += 1
    print("ARES obor:", len(rejstrik), "pražských firem, z toho", pridano, "s 50+ zaměstnanci navíc")

    pravidla = []
    if (VLNA3 / "osloveno.txt").is_file():
        pravidla = [re.compile(r"(^|\W)" + re.escape(p.strip().lower()) + r"(\W|$)")
                    for p in (VLNA3 / "osloveno.txt").read_text(encoding="utf-8").splitlines() if p.strip() and not p.startswith("#")]
    vysledek, agentury, oslovene = [], 0, 0
    for f in firmy.values():
        if f["nace"].startswith("78"):
            agentury += 1
            continue
        jmeno = (f["obchodni_jmeno"] + " | " + f["firma"]).lower()
        if any(p.search(jmeno) for p in pravidla):
            oslovene += 1
            continue
        f["software"] = f["nace"].startswith(("62", "63")) or f["nace"] in ("5821", "5829")
        vysledek.append(f)
    with open(slozka / "kandidati.jsonl", "w", encoding="utf-8") as out:
        for f in sorted(vysledek, key=lambda f: f["firma"].lower()):
            out.write(json.dumps(f, ensure_ascii=False) + "\n")
    print("kandidátů", len(vysledek), "(s IČO", sum(1 for f in vysledek if f["ico"]), ") vyřazeno: agentury", agentury,
          "oslovené", oslovene)


if __name__ == "__main__":
    main(sys.argv[1:])
