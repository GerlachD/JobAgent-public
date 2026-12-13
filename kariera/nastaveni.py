"""User settings: identity, job search, outreach, mail, models, notifications.

Plain settings live in <data>/nastaveni.json, secrets (passwords, tokens) in <data>/tajne.json
with mode 600. The API never returns secret values, only whether each one is set.
The data folder is $JOBAGENT_DATA, or data/ next to the package.
"""
import copy
import json
import os
import secrets
from pathlib import Path

VYCHOZI = {
    "ja": {
        "jmeno": "", "osloveni": "", "email": "", "telefon": "", "web": "", "linkedin": "",
        "podpis": "", "test_email": "", "dostupnost": "", "forma": "",
    },
    "hledani": {
        # Empty lists mean the bundled defaults of the collection scripts (sber/), which target
        # analyst, project, product and AI roles in Prague.
        "klicova_slova": [], "lokality": [], "portaly": [], "pozice_ano": [], "pozice_ne": [],
        "vyloucene_firmy": [], "obory": [], "prah_shody": 75,
    },
    "osloveni": {"jazyk": "cs", "rozestup_dni": 7, "pravidla_stylu": ""},
    "posta": {
        "backend": "imap", "imap_server": "", "imap_port": 993, "smtp_server": "", "smtp_port": 465,
        "uzivatel": "", "slozka_prijate": "INBOX", "slozka_odeslane": "Sent", "himalaya_ucet": "",
        "interval_min": 15, "ulozit_do_odeslanych": True,
    },
    "modely": {
        "poskytovatel": "lokalni", "lokalni_url": "http://127.0.0.1:11434/v1",
        "openrouter_url": "https://openrouter.ai/api/v1", "vychozi_model": "", "zamek": "",
        "skillsety": {"shoda-s-profilem": "", "copywriter": "", "trideni-posty": "", "rozbor-zadani": ""},
    },
    "upozorneni": {"kanal": "aplikace", "telegram_chat_id": ""},
}
TAJNE = ("posta_heslo", "openrouter_token", "lokalni_klic", "telegram_token")


class Chyba(ValueError):
    pass


def slozka():
    return Path(os.environ.get("JOBAGENT_DATA") or Path(__file__).resolve().parent.parent / "data")


def _cti(soubor):
    try:
        return json.loads(soubor.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _spoj(zaklad, zmeny, cesta=""):
    """Merge zmeny into zaklad; unknown keys and wrong types raise Chyba."""
    vysledek = copy.deepcopy(zaklad)
    for k, v in zmeny.items():
        if k not in zaklad:
            raise Chyba(f"neznámá položka {cesta}{k}")
        if isinstance(zaklad[k], dict):
            if not isinstance(v, dict):
                raise Chyba(f"{cesta}{k} má být objekt")
            vysledek[k] = _spoj(zaklad[k], v, f"{cesta}{k}.")
        elif isinstance(zaklad[k], bool) != isinstance(v, bool) or not isinstance(v, type(zaklad[k])):
            if isinstance(zaklad[k], int) and isinstance(v, int) and not isinstance(v, bool):
                vysledek[k] = v
            else:
                raise Chyba(f"{cesta}{k} má být {type(zaklad[k]).__name__}")
        else:
            vysledek[k] = v
    return vysledek


def nacti():
    """All plain settings: defaults overlaid with the saved file."""
    return _spoj(VYCHOZI, _cti(slozka() / "nastaveni.json"))


def hodnota(klic):
    """One value by dotted key, e.g. hodnota("ja.email")."""
    v = nacti()
    for cast in klic.split("."):
        v = v[cast]
    return v


def uloz(zmeny):
    """Save a partial update and return the full settings."""
    nove = _spoj(nacti(), zmeny)
    slozka().mkdir(parents=True, exist_ok=True)
    (slozka() / "nastaveni.json").write_text(json.dumps(nove, ensure_ascii=False, indent=2), encoding="utf-8")
    return nove


def tajne():
    """Secret values, for the modules that need them. Never send this to the browser."""
    return {k: _cti(slozka() / "tajne.json").get(k, "") for k in TAJNE}


def stav_tajnych():
    return {k: bool(v) for k, v in tajne().items()}


def uloz_tajne(zmeny):
    """Set secrets; an empty string deletes one. Returns only which secrets are set."""
    for k in zmeny:
        if k not in TAJNE:
            raise Chyba(f"neznámý tajný údaj {k}")
    vse = {k: v for k, v in (tajne() | zmeny).items() if v}
    slozka().mkdir(parents=True, exist_ok=True)
    soubor = slozka() / "tajne.json"
    soubor.touch(mode=0o600, exist_ok=True)
    os.chmod(soubor, 0o600)
    soubor.write_text(json.dumps(vse, indent=2), encoding="utf-8")
    return stav_tajnych()


def odesilatel():
    """From header, e.g. 'Jana Novakova <jana@example.com>'."""
    ja = nacti()["ja"]
    return f"{ja['jmeno']} <{ja['email']}>" if ja["jmeno"] else ja["email"]


def token():
    """Access token of the web app: $JOBAGENT_TOKEN, else <data>/token.txt, created on first use (mode 600)."""
    if os.environ.get("JOBAGENT_TOKEN"):
        return os.environ["JOBAGENT_TOKEN"]
    soubor = slozka() / "token.txt"
    if not soubor.is_file():
        slozka().mkdir(parents=True, exist_ok=True)
        soubor.touch(mode=0o600)
        soubor.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return soubor.read_text(encoding="utf-8").strip()
