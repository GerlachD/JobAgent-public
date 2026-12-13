"""Sumář firmy pro revizi návrhů: co firma dělá, shoda uchazeče x/10 a co sedí a co chybí.

Píše model nastavený pro shoda-s-profilem s promptem skillsetu sumar-firmy (llm.chat) z textu webu a inzerátu, který uložil skript kontaktů
(tabulka firmy_texty), z názvů pozic a z profilu uchazeče. Sync bere pár firem na jedno spuštění;
když je model obsazený (llm.Busy), zkusí to příště.
"""
import json
import re

from kariera import llm, profil, skillsety

NA_SYNC = 3
AGENTURA = re.compile(r"manpower|hofmann|grafton|randstad|adecco|hays|michael page|jobs contact|personální|recruit|staffing|"
                      r"agentura práce", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS firmy_texty (
    ico TEXT PRIMARY KEY REFERENCES firmy(ico),
    web_text TEXT,
    inzerat_text TEXT,
    datum TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS firmy_sumar (
    ico TEXT PRIMARY KEY REFERENCES firmy(ico),
    sumar TEXT,
    skore INTEGER,
    sedi TEXT,
    chybi TEXT,
    datum TEXT NOT NULL DEFAULT (datetime('now'))
);
"""



def migrate(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def ke_zpracovani(conn, limit):
    """Firmy s aktivním návrhem prvního oslovení, které ještě nemají sumář."""
    return conn.execute(
        "SELECT DISTINCT f.* FROM navrhy n JOIN firmy f USING (ico) LEFT JOIN firmy_sumar s USING (ico)"
        " WHERE n.stav IN ('k_revizi', 'test', 'schvaleno') AND s.ico IS NULL ORDER BY f.fit DESC, f.nazev LIMIT ?",
        (limit,)).fetchall()


def _json(odpoved):
    m = re.search(r"\{.*\}", odpoved, re.S)
    if not m:
        raise ValueError("model nevrátil JSON")
    d = json.loads(m.group(0))
    skore = int(re.search(r"\d+", str(d.get("skore", ""))).group(0))
    seznam = lambda v: "; ".join(map(str, v)) if isinstance(v, list) else str(v or "")  # noqa: E731
    return {"sumar": str(d.get("sumar") or "").strip(), "skore": max(1, min(10, skore)),
            "sedi": seznam(d.get("sedi")).strip(), "chybi": seznam(d.get("chybi")).strip()}


def doplnit(conn, chat=None, slozka_profilu=profil.PROFIL, limit=NA_SYNC):
    """Napíše sumář až `limit` firmám. Vrací počet hotových; Busy přeruší a nechá zbytek na příště."""
    chat = chat or (lambda p, **kw: llm.chat(p, skillset="shoda-s-profilem", **kw))
    text_profilu = ((profil.cti("profil", slozka_profilu) or "") + "\n" + (profil.cti("cv", slozka_profilu) or "")).strip()[:3500]
    hotovo = 0
    for f in ke_zpracovani(conn, limit):
        t = conn.execute("SELECT web_text, inzerat_text FROM firmy_texty WHERE ico = ?", (f["ico"],)).fetchone()
        pozice = [r[0] for r in conn.execute("SELECT pozice FROM inzeraty WHERE ico = ? AND vyrazeno IS NULL ORDER BY naposledy_videno DESC LIMIT 5",
                                             (f["ico"],))]
        prompt = skillsety.prompt("sumar-firmy").format(profil=text_profilu or "(profil nevyplněn)", nazev=f["nazev"], nace=f["nace"] or "?",
                               velikost=f["velikost"] or "?", pozice="; ".join(pozice) or "žádné",
                               web=((t and t[0]) or "(web není k dispozici)")[:2000],
                               inzerat=((t and t[1]) or "(text inzerátu není k dispozici)")[:3000])
        if (f["nace"] or "").startswith("78") or AGENTURA.search(f["nazev"] or ""):
            # Personální agentura nikoho nezaměstná na danou roli; firmu za ní neznáme.
            conn.execute("INSERT OR REPLACE INTO firmy_sumar (ico, sumar, skore, sedi, chybi) VALUES (?, ?, 1, '', ?)",
                         (f["ico"], "Personální agentura, ne zaměstnavatel.", "personální agentura: oslovení navazuje na neznámého klienta"))
            conn.commit()
            hotovo += 1
            continue
        try:
            d = _json(chat(prompt, max_tokens=400))
        except llm.Busy:
            break
        except (ValueError, AttributeError, json.JSONDecodeError):
            d = {"sumar": "", "skore": None, "sedi": "", "chybi": "model nevrátil použitelné hodnocení"}
        if AGENTURA.search(d["sumar"]) and "agentur" in d["sumar"].lower():
            d["skore"] = 1
        conn.execute("INSERT OR REPLACE INTO firmy_sumar (ico, sumar, skore, sedi, chybi) VALUES (?, ?, ?, ?, ?)",
                     (f["ico"], d["sumar"], d["skore"], d["sedi"], d["chybi"]))
        conn.commit()
        hotovo += 1
    return hotovo
