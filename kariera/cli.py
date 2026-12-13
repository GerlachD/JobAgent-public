"""Příkazy: kariera init | sync | stav | vycistit | token.

Webová aplikace synchronizuje sama na pozadí (ulohy.Pracovnik); `kariera sync` je pro ruční běh nebo cron.
"""
import json
import sys

from kariera import copywriter, davka, db, nastaveni, posta, profil, sumar

UKAZKOVY_PROFIL = """# Profil uchazeče

Tento soubor čte copywriter i hodnocení shody s inzeráty. Přepište ukázku vlastními údaji
(v aplikaci záložka Profil, nebo přímo v souboru data/profil/profil.md).

## Kdo jsem
Jméno Příjmení, obor a počet let praxe. Dvě až tři věty o tom, co umím nejlépe.

## Co hledám
- Pozice: například produktový analytik, projektový manažer.
- Úvazek a forma: HPP, IČO, částečný úvazek.
- Místo: město, nebo práce na dálku.

## Silné stránky a výsledky
- Konkrétní výsledek s číslem (zkrácení procesu o 30 %, tým 5 lidí, …).
- Nástroje a technologie, které používám denně.

## Co nechci
- Obory nebo typy firem, které vynechat.

## Podpis mailů
Jméno Příjmení
telefon, odkaz na LinkedIn nebo web
"""


def init():
    """Vytvoří složku dat, databázi, přístupový token a ukázkový profil (existující soubory nepřepisuje)."""
    data = nastaveni.slozka()
    data.mkdir(parents=True, exist_ok=True)
    ukazka = not (profil.PROFIL / profil.SOUBORY["profil"]).is_file()
    if ukazka:
        profil.uloz("profil", UKAZKOVY_PROFIL, profil.PROFIL)
    nastaveni.token()
    return {"data": str(data), "databaze": str(db.DEFAULT_PATH), "profil": str(profil.PROFIL),
            "ukazkovy_profil": ukazka}


DALSI_KROKY = """Hotovo. Další kroky:
  1. uv run kariera-web            spustí aplikaci na http://127.0.0.1:8814
  2. uv run kariera token          vypíše přístupový token pro přihlášení
  3. V aplikaci otevřete Nastavení: model (lokální nebo OpenRouter), pošta, hledání práce.
  4. V záložce Profil přepište ukázkový profil a nahrajte životopis v PDF."""


def synchronizuj(conn):
    """Pošta, návrhy copywritera, pravidlo tří mailů, dávky a sumáře. Chyba jednoho kroku nezastaví další."""
    try:  # nenastavená nebo nedostupná pošta nesmí zastavit dávky a návrhy
        vysledek = posta.synchronizuj(conn)
    except Exception as e:  # noqa: BLE001
        vysledek = {"posta_chyba": f"{type(e).__name__}: {e}"[:300]}
    try:  # pravidlo tří mailů: zadat splatné follow-upy a rozloučení, napsat čekající návrhy
        vysledek["navrhy_zadano"] = copywriter.auto_navrhy(conn)
        vysledek["navrhy_napsano"] = copywriter.synchronizuj(conn)
    except Exception as e:  # noqa: BLE001 - pošta je synchronizovaná i bez návrhů
        vysledek["copywriter_chyba"] = f"{type(e).__name__}: {e}"[:300]
    try:  # dávka po sběru: import, shoda, e-maily, návrhy, upozornění
        vysledek["davky"] = davka.postup(conn)
    except Exception as e:  # noqa: BLE001 - pošta je synchronizovaná i bez dávky
        vysledek["davka_chyba"] = f"{type(e).__name__}: {e}"[:300]
    try:  # sumář firmy a shoda x/10 k návrhům, pár firem na spuštění
        vysledek["sumare"] = sumar.doplnit(conn)
    except Exception as e:  # noqa: BLE001 - nesmí shodit synchronizaci pošty
        vysledek["sumar_chyba"] = f"{type(e).__name__}: {e}"[:300]
    return vysledek


def krok(conn):
    """Levná práce pracovníka každých pár sekund: jeden čekající návrh a posun rozpracované dávky.

    Dávka tak po skončení sběru pokračuje hned, ne až s další synchronizací pošty.
    """
    vysledek = {}
    try:
        vysledek["navrhy_napsano"] = copywriter.synchronizuj(conn, limit=1)
    except Exception as e:  # noqa: BLE001 - dávka má běžet i bez copywritera
        vysledek["copywriter_chyba"] = f"{type(e).__name__}: {e}"[:300]
    if conn.execute("SELECT 1 FROM davky WHERE stav NOT IN ('hotovo', 'chyba')").fetchone():
        vysledek["davky"] = davka.postup(conn)
    return vysledek


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    prikaz = argv[0] if argv else "stav"
    conn = db.init(db.connect())
    db.migrate(conn)
    if prikaz == "init":
        print(json.dumps(init(), ensure_ascii=False))
        print(DALSI_KROKY, file=sys.stderr)
    elif prikaz == "token":  # přístupový token webové aplikace
        print(nastaveni.token())
    elif prikaz == "sync":
        print(json.dumps(synchronizuj(conn), ensure_ascii=False, default=str))
    elif prikaz == "vycistit":  # označí staré inzeráty, které neprojdou čištěním nového sběru
        print(json.dumps(davka.oznac_evidenci(conn), ensure_ascii=False))
    elif prikaz == "stav":
        for stav, n in conn.execute("SELECT stav, count(*) FROM osloveni GROUP BY stav"):
            print(stav, n)
    else:
        print("použití: kariera init | sync | stav | vycistit | token", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
