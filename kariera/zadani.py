"""Zadání case study a úkolů: stáhne mail s přílohami, lokální model napíše souhrn a návrh řešení."""
import email
from html import unescape
import json
import re
import shutil
import subprocess
import threading
import zipfile
from datetime import datetime
from email import policy
from pathlib import Path

from kariera import db, llm, posta, posta_klient, skillsety

SLOZKA_DAT = Path(__file__).resolve().parent.parent / "data" / "zadani"
PROFIL = Path(__file__).resolve().parent.parent / "data" / "profil"
MAX_ZADANI = 14000
_zamek = threading.Lock()



def _text_casti(cast):
    data = cast.get_payload(decode=True) or b""
    return data.decode(cast.get_content_charset() or "utf-8", errors="replace")


def _bez_html(t):
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</tr>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"[ \t]+", " ", t.replace("&nbsp;", " ").replace("&amp;", "&"))


# Přílohy Office/OpenDocument jsou ZIP s XML: text je v těchto souborech (pptx v ppt/slides/slideN.xml).
_XML_V_ZIPU = {".docx": ("word/document.xml",), ".odt": ("content.xml",), ".pptx": ("ppt/slides/slide",)}


def _text_ze_zipu(p, cesty):
    """Text Office/OpenDocument souboru bez závislostí: odstavce na řádky, ostatní značky pryč."""
    try:
        with zipfile.ZipFile(p) as z:
            jmena = sorted((n for n in z.namelist() if n.startswith(cesty) and n.endswith(".xml")),
                           key=lambda n: (len(n), n))
            xml = "\n".join(z.read(n).decode("utf-8", "replace") for n in jmena)
    except (zipfile.BadZipFile, OSError, KeyError):
        return ""
    xml = re.sub(r"<w:tab/>|<text:tab/>", "\t", xml)
    xml = re.sub(r"</w:p>|</text:p>|</text:h>|</a:p>|<w:br/>|<text:line-break/>", "\n", xml)
    return unescape(re.sub(r"<[^>]+>", "", xml))


_RTF_BEZ_TEXTU = re.compile(r"\{\\(?:\*|fonttbl|colortbl|stylesheet|info|pict|header|footer)")


def _text_z_rtf(t):
    """Hrubý převod RTF bez závislostí: skupiny bez textu (fonty, barvy, obrázky) pryč, \\'xx podle cp1250."""
    vystup, hloubka, preskoc, i = [], 0, None, 0
    while i < len(t):
        znak = t[i]
        if znak == "\\" and i + 1 < len(t) and t[i + 1] in "{}\\":
            if preskoc is None:
                vystup.append(t[i:i + 2])
            i += 2
            continue
        if znak == "{":
            if preskoc is None and _RTF_BEZ_TEXTU.match(t, i):
                preskoc = hloubka
            hloubka += 1
        elif znak == "}":
            hloubka -= 1
            if preskoc == hloubka:
                preskoc = None
        elif preskoc is None:
            vystup.append(znak)
        i += 1
    t = re.sub(r"\\\r?\n", r"\\par ", "".join(vystup)).replace("\r", "").replace("\n", "")
    # \uN (mezera za ním je oddělovač) a za ním náhradní znak pro starší čtečky: ? nebo \'xx
    t = re.sub(r"\\u(-?\d+) ?(?:\?|\\'[0-9a-fA-F]{2})?", lambda m: chr(int(m.group(1)) % 65536), t)
    t = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1250", "replace"), t)
    t = re.sub(r"\\(?:par|line)\b ?", "\n", t)
    t = re.sub(r"\\tab\b ?", "\t", t)
    t = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", t)
    return re.sub(r"\\([{}\\])", r"\1", t).strip()


def text_prilohy(cesta):
    """Text přílohy: PDF přes pypdf, DOCX/ODT/PPTX/HTML/RTF v Pythonu, prostý text přímo.

    Starý binární .doc umí jen macOS textutil, pokud je k dispozici; jinak prázdný text.
    """
    p = Path(cesta)
    k = p.suffix.lower()
    if k == ".pdf":
        from pypdf import PdfReader
        return "\n".join((s.extract_text() or "") for s in PdfReader(p).pages)
    if k in _XML_V_ZIPU:
        return _text_ze_zipu(p, _XML_V_ZIPU[k])
    if k in (".html", ".htm"):
        return unescape(_bez_html(p.read_text(errors="replace")))
    if k == ".rtf":
        return _text_z_rtf(p.read_text(encoding="latin-1"))
    if k == ".doc" and shutil.which("textutil"):
        r = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(p)], capture_output=True, text=True, timeout=60)
        return r.stdout if r.returncode == 0 else ""
    if k in (".txt", ".md", ".csv"):
        return p.read_text(errors="replace")
    return ""


def rozloz(surova, cil):
    """Tělo mailu (bez citací) a přílohy uložené do složky cil. Vrací (text, [jména příloh])."""
    msg = email.message_from_bytes(surova, policy=policy.default)
    telo, html, prilohy = "", "", []
    cil.mkdir(parents=True, exist_ok=True)
    for cast in msg.walk():
        if cast.is_multipart():
            continue
        jmeno = cast.get_filename()
        typ = cast.get_content_type()
        if jmeno and not (typ.startswith("image/") and cast.get_content_disposition() == "inline"):
            bezpecne = re.sub(r"[^\w.\- ]", "_", jmeno)[:120]
            (cil / bezpecne).write_bytes(cast.get_payload(decode=True) or b"")
            prilohy.append(bezpecne)
        elif typ == "text/plain" and not telo:
            telo = _text_casti(cast)
        elif typ == "text/html" and not html:
            html = _bez_html(_text_casti(cast))
    telo = telo or html
    radky = []
    for l in telo.splitlines():
        if posta.CITACE.search(l):
            break
        if not l.startswith(">"):
            radky.append(l.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(radky)).strip(), prilohy


def najdi_obalku(message_id, run=posta_klient.run):
    """Složku a id obálky podle Message-ID (prochází posledních 3000 zpráv v Inboxu)."""
    for slozka in ("Inbox", "sent"):
        for e in posta.nacti(slozka, 3000, run=run):
            if (e.get("message-id") or "").strip("<>") == message_id.strip("<>"):
                return slozka, e["id"]
    return None, None


def profil():
    casti = []
    md = PROFIL / "profil.md"
    if md.exists():
        casti.append(md.read_text())
    for pdf in sorted(PROFIL.glob("*.pdf"))[:1]:
        try:
            casti.append(text_prilohy(pdf)[:3500])
        except Exception:
            pass
    return "\n\n".join(casti)[:5000]


def _json(odpoved):
    m = re.search(r"\{.*\}", odpoved, re.S)
    if not m:
        raise ValueError("model nevrátil JSON")
    return json.loads(m.group(0))


NAZVY = {"pristup": "Přístup", "struktura": "Struktura", "struktura_prezentace": "Struktura prezentace",
         "struktura_vystupu": "Struktura výstupu", "obsah": "Hlavní body", "hlavni_body": "Hlavní body",
         "vyuziti_praxe": "Co využít z praxe", "casovy_plan": "Časový plán"}


def _cisty(t):
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", str(t)).strip()
    return re.sub(r"^[•*\-]\s*", "", t)


def _seznam(v, odsazeni=""):
    """Odpověď modelu (text, seznam nebo slovník) jako čitelný text s odrážkami."""
    if isinstance(v, dict):
        return "\n\n".join(f"{NAZVY.get(k, k.replace('_', ' ').capitalize())}:\n{_seznam(h, '  ')}" for k, h in v.items() if h)
    if isinstance(v, list):
        return "\n".join(odsazeni + "• " + _cisty(x) for x in v if str(x).strip())
    radky = []
    for l in str(v or "").splitlines():
        if not l.strip():
            continue
        vnoreny = re.match(r"^\s*[•*\-]\s*[*\-]\s+", l) or l.startswith(("  ", "\t"))
        radky.append(("  • " if vnoreny else "• " if re.match(r"^\s*[•*\-]", l) else "") + _cisty(re.sub(r"^\s*[•*\-]\s*", "", l)))
    return "\n".join(radky)


DNY = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
DNY_VZOR = [r"pondělí|pondělk", r"úterý|úterk", r"středa|středu|středě", r"čtvrt", r"pátek|pátku", r"sobot", r"neděl"]


def over_termin(conn, z, text, termin):
    """Termín od modelu se ověří: přednost má domluvený pohovor do 14 dnů, pak den v týdnu ze zadání."""
    prislo = (z["datum"] or "")[:10]
    if re.search(r"schůzk|prezentac|pohovor|meeting|interview", text, re.I):
        r = conn.execute("SELECT zacatek FROM terminy WHERE osloveni_id = ? AND typ = 'pohovor' AND hotovo >= 0"
                         " AND substr(zacatek, 1, 10) > ? AND julianday(substr(zacatek, 1, 10)) - julianday(?) <= 14"
                         " ORDER BY zacatek LIMIT 1", (z["osloveni_id"], prislo, prislo)).fetchone()
        if r:
            return r[0]
    if termin and termin[:10] < prislo:
        termin = None
    zminene = [i for i, v in enumerate(DNY_VZOR) if re.search(v, text, re.I)]
    if termin and zminene and prislo:
        from datetime import date, timedelta
        d = date.fromisoformat(termin[:10])
        if d.weekday() not in zminene:
            zacatek = date.fromisoformat(prislo)
            d = min(zacatek + timedelta(days=(cil - zacatek.weekday() - 1) % 7 + 1) for cil in zminene)
            termin = d.isoformat() + termin[10:]
    return termin


def zpracuj(conn, zadani_id, run=posta_klient.run, chat=None):
    """Celé zpracování jednoho zadání. Výsledek nebo chyba se zapíše do tabulky zadani."""
    chat = chat or (lambda p, **kw: llm.chat(p, skillset="rozbor-zadani", **kw))
    z = conn.execute("SELECT z.*, m.message_id, m.predmet, m.datum, o.predmet AS pozice, f.nazev AS firma FROM zadani z"
                     " JOIN zpravy m ON m.id = z.zprava_id JOIN osloveni o ON o.id = z.osloveni_id"
                     " JOIN firmy f ON f.ico = o.ico WHERE z.id = ?", (zadani_id,)).fetchone()
    conn.execute("UPDATE zadani SET stav = 'bezi', chyba = NULL WHERE id = ?", (zadani_id,))
    conn.commit()
    try:
        if not z["text"]:
            slozka, env = najdi_obalku(z["message_id"], run=run)
            if not env:
                raise RuntimeError("zprávu se nepodařilo najít v poště")
            raw = posta.surova(slozka, env, run=run)
            if not raw:
                raise RuntimeError("himalaya zprávu nevydala")
            cil = SLOZKA_DAT / str(zadani_id)
            text, prilohy = rozloz(raw, cil)
            for p in prilohy:
                obsah = text_prilohy(cil / p).strip()
                if obsah:
                    text += f"\n\n--- Příloha {p} ---\n{obsah}"
            conn.execute("UPDATE zadani SET text = ?, prilohy = ? WHERE id = ?", (text, json.dumps(prilohy, ensure_ascii=False), zadani_id))
            conn.commit()
        else:
            text = z["text"]
        try:
            den = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"][datetime.fromisoformat(z["datum"].replace("Z", "+00:00")).weekday()]
        except (ValueError, AttributeError):
            den = "?"
        odpoved = chat(skillsety.prompt("rozbor-zadani").format(profil=profil(), firma=z["firma"], pozice=z["pozice"], datum=z["datum"], den=den,
                                     zadani=text[:MAX_ZADANI]))
        d = _json(odpoved)
        termin = d.get("termin") if isinstance(d.get("termin"), str) and re.match(r"\d{4}-\d\d-\d\d", d.get("termin") or "") else None
        termin = over_termin(conn, z, text, termin)
        souhrn = str(d.get("souhrn") or "").strip()
        poz = _seznam(d.get("pozadavky"))
        conn.execute("UPDATE zadani SET souhrn = ?, navrh = ?, otazky = ?, termin = ?, stav = 'hotovo', zpracovano = ? WHERE id = ?",
                     (souhrn + ("\n\nPožadavky:\n" + poz if poz else ""), _seznam(d.get("navrh")), _seznam(d.get("otazky")),
                      termin, datetime.now().isoformat(timespec="seconds"), zadani_id))
        conn.execute("DELETE FROM terminy WHERE zprava_id = ? AND zdroj = 'zadani'", (z["zprava_id"],))
        if termin:
            conn.execute("INSERT OR IGNORE INTO terminy (osloveni_id, typ, nazev, zacatek, zprava_id, zdroj)"
                         " VALUES (?, 'ukol', ?, ?, ?, 'zadani')", (z["osloveni_id"], "Odevzdat: " + (z["predmet"] or "zadání"), termin[:16], z["zprava_id"]))
        conn.commit()
    except Exception as e:
        conn.execute("UPDATE zadani SET stav = 'chyba', chyba = ? WHERE id = ?", (f"{type(e).__name__}: {e}"[:500], zadani_id))
        conn.commit()


def zpracuj_na_pozadi(db_path, ids):
    """Zpracuje zadání ve vlákně (model běží minuty); naráz jen jedno vlákno."""
    def prace():
        with _zamek:
            conn = db.connect(db_path)
            try:
                for i in ids:
                    zpracuj(conn, i)
            finally:
                conn.close()
    if ids:
        threading.Thread(target=prace, daemon=True, name="zadani").start()
