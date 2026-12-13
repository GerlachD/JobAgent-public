"""Profil uchazeče a životopis: nahrání PDF, vytažení textu a ruční úpravy.

Ve složce data/profil leží profil.md (ručně psaný profil a preference), cv.txt (text vytažený
z PDF, jde upravit) a PDF životopisu. Jako příloha mailů jde nejnovější PDF ve složce.
"""
import io
import re
import os
from pathlib import Path

# Data folder: $JOBAGENT_DATA, else data/ in the repository (same rule as nastaveni.slozka()).
DATA = Path(os.environ.get("JOBAGENT_DATA") or Path(__file__).resolve().parent.parent / "data")
PROFIL = DATA / "profil"
SOUBORY = {"profil": "profil.md", "cv": "cv.txt"}
MAX_PDF = 10 * 1024 * 1024


class Chyba(Exception):
    pass


def aktualni_cv(slozka=PROFIL):
    """Nejnovější PDF životopisu, nebo None."""
    pdf = sorted(Path(slozka).glob("*.pdf"), key=lambda p: p.stat().st_mtime)
    return pdf[-1] if pdf else None


def text_z_pdf(data):
    from pypdf import PdfReader

    try:
        stranky = PdfReader(io.BytesIO(data)).pages
    except Exception as e:  # pypdf hlásí poškozené PDF různými výjimkami
        raise Chyba(f"PDF nejde přečíst: {e}")
    text = "\n\n".join((s.extract_text() or "").strip() for s in stranky)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def nahraj_cv(data, jmeno, slozka=PROFIL):
    """Uloží PDF pod původním jménem a jeho text do cv.txt. Vrací stav profilu."""
    if not data.startswith(b"%PDF"):
        raise Chyba("soubor není PDF")
    if len(data) > MAX_PDF:
        raise Chyba("PDF je větší než 10 MB")
    jmeno = re.sub(r"[^\w.\- ]", "_", Path(jmeno or "zivotopis.pdf").name).strip() or "zivotopis.pdf"
    if not jmeno.lower().endswith(".pdf"):
        jmeno += ".pdf"
    text = text_z_pdf(data)
    slozka = Path(slozka)
    slozka.mkdir(parents=True, exist_ok=True)
    (slozka / jmeno).write_bytes(data)
    (slozka / SOUBORY["cv"]).write_text(text + "\n", encoding="utf-8")
    return stav(slozka)


def uloz(druh, text, slozka=PROFIL):
    if druh not in SOUBORY:
        raise Chyba("neznámý soubor profilu " + str(druh))
    Path(slozka).mkdir(parents=True, exist_ok=True)
    cil = Path(slozka) / SOUBORY[druh]
    if cil.is_file() and cil.read_text(encoding="utf-8") == text.strip() + "\n":
        return  # beze změny: čas úpravy profilu hlídá zastaralé návrhy, uložení beze změny ho nemá posunout
    cil.write_text(text.strip() + "\n", encoding="utf-8")


def cti(druh, slozka=PROFIL):
    p = Path(slozka) / SOUBORY[druh]
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def stav(slozka=PROFIL):
    cv = aktualni_cv(slozka)
    return {"profil": cti("profil", slozka), "cv_text": cti("cv", slozka),
            "cv_soubor": cv.name if cv else None,
            "cv_nahrano": cv.stat().st_mtime if cv else None}


def zmeneno(slozka=PROFIL):
    """Čas poslední změny profilu nebo textu CV v UTC ('YYYY-MM-DD HH:MM:SS', jako SQLite), nebo None."""
    from datetime import datetime, timezone
    casy = [p.stat().st_mtime for p in (Path(slozka) / f for f in SOUBORY.values()) if p.is_file()]
    return datetime.fromtimestamp(max(casy), timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if casy else None
