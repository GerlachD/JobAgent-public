"""Typ příchozí zprávy z obsahu: model skillsetu trideni-posty, klíčová slova jako záloha a kontrola.

Audit 13. 12. 2026 (249 skutečných mailů s ručním označením): klíčová slova určila typ správně
u 51 % zpráv a odmítnutí poznala jen v 55 % případů (odmítnutí Horizont jako pozvánka, anglická
odmítnutí jako potvrzení přijetí); Qwen3.5-9B s tímto zadáním u 77 %, odmítnutí v 96 %. Svou jistotu model
odhadnout neumí (hlásil 0,95–1 i u chyb), proto o kontrole člověkem rozhoduje neshoda modelu
s klíčovými slovy, ne jeho jistota. Nic se nezapisuje potichu: výsledek je jen návrh stavu,
který uživatel potvrzuje v přehledu, a sporné zprávy tam mají důvod ke kontrole.
"""
import json
import re

import httpx

from kariera import llm, nastaveni, posta, skillsety

CEKANI_S = 150  # synchronizace běží každých 15 minut; obsazený model nesmí blokovat poštu, nevyřízené dožene dohnat()
TYPY = ("zamitnuti", "pozvanka", "prijeti", "dotaz", "ukol", "nabidka", "jine")
STAV = {"zamitnuti": "zamitnuto", "pozvanka": "pohovor", "prijeti": "prijato", "ukol": "ukol",
        "nabidka": "nabidka", "dotaz": "jednani", "jine": None}
TYP_STAVU = {"zamitnuto": "zamitnuti", "pohovor": "pozvanka", "prijato": "prijeti", "ukol": "ukol",
             "nabidka": "nabidka", "jednani": "dotaz", "feedback": "jine", None: "jine"}
PORADI = ("navrh", "odeslano", "prijato", "jednani", "pohovor", "ukol", "feedback", "nabidka", "zamitnuto")
# Typy, u kterých neshoda s klíčovými slovy znamená skutečně jiný výklad mailu.
ROZHODNE = {"zamitnuti", "pozvanka", "ukol", "nabidka"}



def migrate(conn):
    """Sloupce zpráv: typ podle modelu, důvod ke kontrole a celá odpověď modelu."""
    mame = {r[1] for r in conn.execute("PRAGMA table_info(zpravy)")}
    for jmeno in ("typ", "kontrola", "klasifikace"):
        if jmeno not in mame:
            conn.execute(f"ALTER TABLE zpravy ADD COLUMN {jmeno} TEXT")
    conn.commit()


def _chat(prompt):
    """Model answer as JSON (skillset trideni-posty); llm.Busy when the lock or the model is busy."""
    return llm.chat(prompt, max_tokens=300, skillset="trideni-posty", json_mode=True, wait_s=CEKANI_S)


def zeptej(predmet, text, od="", jmeno="", datum="", chat=None):
    """Slovník {firma, typ, termin, jistota} od modelu, nebo None (model obsazený, nedostupný, nesmyslná odpověď)."""
    try:
        odpoved = (chat or _chat)(skillsety.prompt("trideni-posty").format(od=od, jmeno=jmeno or "", uchazec=nastaveni.hodnota("ja.jmeno"), predmet=predmet or "", datum=datum or "",
                                                text=(text or "")[:2500]))
        d = json.loads(re.search(r"\{.*\}", odpoved, re.S).group(0))
    except (llm.Busy, httpx.HTTPError, AttributeError, ValueError, KeyError, OSError):
        return None
    return d if isinstance(d, dict) and d.get("typ") in TYPY else None


def _dopredu(navrh, stav):
    """Návrh, který stav posouvá; potvrzení přijetí ani obecná zpráva stav nevrací zpět, stejný stav není návrh."""
    if navrh is None or navrh == stav:
        return None
    if navrh in ("prijato", "jednani") and stav in PORADI and PORADI.index(stav) >= PORADI.index(navrh):
        return None
    return navrh


def _stejna_firma(a, b):
    a = posta.bez_diakritiky(posta.PRAVNI_FORMA.sub(" ", a or ""))
    b = posta.bez_diakritiky(posta.PRAVNI_FORMA.sub(" ", b or ""))
    # Jen celé zahrnutí: „Horizont Investments“ a „Horizont pojišťovna“ jsou různé firmy.
    return bool(a) and bool(b) and (a in b or b in a)


def rozhodni(predmet, text, stav, model, firma=None, jine_firmy=()):
    """(návrh stavu, typ, důvod ke kontrole nebo None).

    Rozhoduje model; klíčová slova jsou záloha, když model neodpověděl, a kontrola: když se
    v rozhodném typu (odmítnutí, pozvánka, úkol, nabídka) neshodnou, zpráva jde ke kontrole.
    Ke kontrole jde i zpráva, kde model v mailu čte jinou firmu z `jine_firmy` (ostatní leady), než ke které
    byla spárována. Jen odlišný název nestačí: model píše „Ernst & Young“ místo „EY“ nebo název agentury
    a v auditu se tak „lišilo“ 22 ze 176 správně spárovaných zpráv.
    """
    slova = posta.navrhni_stav(predmet, text, stav)
    typ_slov = TYP_STAVU.get(slova, "jine")
    if model is None:
        return slova, typ_slov, "model neodpověděl, návrh je jen podle klíčových slov"
    typ = model["typ"]
    navrh = _dopredu(STAV[typ], stav)
    duvody = []
    # Spor nemá smysl řešit, když lead už ve stavu podle modelu je (další odmítnutí zamítnutého leadu).
    if typ != typ_slov and (typ in ROZHODNE or typ_slov in ROZHODNE) and STAV[typ] != stav:
        duvody.append(f"model čte {typ}, klíčová slova {typ_slov}")
    cizi = next((j for j in jine_firmy if _stejna_firma(model.get("firma"), j)), None)
    if cizi and not _stejna_firma(model.get("firma"), firma):
        duvody.append(f"v mailu je firma {cizi}, ne {firma}")
    return navrh, typ, "; ".join(duvody) or None


def dohnat(conn, limit=5):
    """Znovu klasifikuje nepotvrzené zprávy, ke kterým model při sběru neodpověděl (model byl obsazený).

    Bere uložený úryvek; skončí u první zprávy, na kterou model zase neodpoví. Vrací počet vyřízených.
    """
    hotovo = 0
    for z in conn.execute("SELECT z.id, z.predmet, z.uryvek, z.od, z.datum, z.ico, o.stav FROM zpravy z"
                          " JOIN osloveni o ON o.id = z.osloveni_id WHERE z.smer = 'in' AND z.potvrzeno = 0"
                          " AND z.typ IS NOT NULL AND z.klasifikace IS NULL ORDER BY z.id DESC LIMIT ?", (limit,)).fetchall():
        model = zeptej(z["predmet"], z["uryvek"], z["od"], "", z["datum"])
        if model is None:
            break
        firma = conn.execute("SELECT nazev FROM firmy WHERE ico = ?", (z["ico"],)).fetchone()
        jine = [r[0] for r in conn.execute("SELECT DISTINCT f.nazev FROM osloveni x JOIN firmy f USING (ico)"
                                           " WHERE x.vyrazeno IS NULL AND x.ico != ?", (z["ico"],))]
        navrh, typ, kontrola = rozhodni(z["predmet"], z["uryvek"], z["stav"], model, firma and firma[0], jine)
        conn.execute("UPDATE zpravy SET navrh_stavu = ?, typ = ?, kontrola = ?, klasifikace = ? WHERE id = ?",
                     (None if navrh == z["stav"] else navrh, typ, kontrola, json.dumps(model, ensure_ascii=False), z["id"]))
        hotovo += 1
    conn.commit()
    return hotovo
