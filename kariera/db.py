"""SQLite evidence firem, inzerátů, hodnocení a oslovení."""
import re
import sqlite3
import os
from pathlib import Path

# Data folder: $JOBAGENT_DATA, else data/ in the repository (same rule as nastaveni.slozka()).
DATA = Path(os.environ.get("JOBAGENT_DATA") or Path(__file__).resolve().parent.parent / "data")
DEFAULT_PATH = DATA / "kariera.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS firmy (
    ico TEXT PRIMARY KEY,
    nazev TEXT NOT NULL,
    web TEXT,
    web_overen INTEGER NOT NULL DEFAULT 0,
    velikost TEXT,
    nace TEXT,
    software INTEGER NOT NULL DEFAULT 0,
    url_kariera TEXT,
    emaily TEXT,
    telefon TEXT,
    kontaktni_stranka TEXT,
    zdroj TEXT,
    poznamka TEXT,
    aktualizovano TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS inzeraty (
    url TEXT PRIMARY KEY,
    ico TEXT REFERENCES firmy(ico),
    firma_text TEXT NOT NULL,
    pozice TEXT NOT NULL,
    klicove_slovo TEXT,
    portal TEXT NOT NULL DEFAULT 'jobs.cz',
    lokalita TEXT,
    nalezeno TEXT NOT NULL DEFAULT (date('now')),
    naposledy_videno TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS hodnoceni (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ico TEXT NOT NULL REFERENCES firmy(ico),
    inzerat_url TEXT REFERENCES inzeraty(url),
    kategorie TEXT NOT NULL CHECK (kategorie IN ('A', 'B', 'C', 'X')),
    duvod TEXT,
    kolo TEXT NOT NULL,
    datum TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS osloveni (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ico TEXT NOT NULL REFERENCES firmy(ico),
    inzerat_url TEXT REFERENCES inzeraty(url),
    komu TEXT NOT NULL,
    predmet TEXT NOT NULL,
    telo TEXT NOT NULL,
    stav TEXT NOT NULL DEFAULT 'navrh' CHECK (stav IN
        ('navrh', 'odeslano', 'prijato', 'jednani', 'pohovor', 'ukol', 'feedback', 'nabidka', 'zamitnuto', 'bez_odpovedi')),
    odeslano TEXT,
    follow_up TEXT,
    kolo TEXT NOT NULL,
    poznamka TEXT
);
CREATE TABLE IF NOT EXISTS udalosti (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    osloveni_id INTEGER NOT NULL REFERENCES osloveni(id),
    datum TEXT NOT NULL DEFAULT (datetime('now')),
    typ TEXT NOT NULL,
    text TEXT
);
"""


def connect(path=DEFAULT_PATH):
    """Otevře databázi a zapne cizí klíče; řádky jdou číst i podle názvu sloupce."""
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    # Web, sync pošty a sumáře model píší do jedné databáze; 5 s výchozího čekání na zámek nestačilo.
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(conn):
    """Vytvoří tabulky, které chybějí. Opakované volání nic nemaže."""
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


NOVE_SLOUPCE = {
    "inzeraty": [("vyrazeno", "TEXT")],  # důvod, proč inzerát čištění vyřadilo (mimo obor, agentura, duplicita)
    "firmy": [("fit", "INTEGER"), ("vyber", "TEXT"), ("kontakt_osoba", "TEXT"), ("formular_url", "TEXT")],
    "osloveni": [("kanal", "TEXT NOT NULL DEFAULT 'email'"), ("message_id", "TEXT"), ("vyrazeno", "TEXT"),
                 ("kolo_pohovoru", "INTEGER NOT NULL DEFAULT 0"),
                 ("sekvence", "INTEGER NOT NULL DEFAULT 1")],  # kolikátý mail pravidla tří mailů odešel
}

SCHEMA_CRM = """
CREATE TABLE IF NOT EXISTS zpravy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    osloveni_id INTEGER REFERENCES osloveni(id),
    ico TEXT REFERENCES firmy(ico),
    smer TEXT NOT NULL CHECK (smer IN ('in', 'out')),
    message_id TEXT UNIQUE,
    in_reply_to TEXT,
    od TEXT,
    komu TEXT,
    predmet TEXT,
    datum TEXT,
    uryvek TEXT,
    navrh_stavu TEXT,
    potvrzeno INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS navrhy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ico TEXT REFERENCES firmy(ico),
    inzerat_url TEXT,
    komu TEXT NOT NULL,
    predmet TEXT NOT NULL,
    telo TEXT NOT NULL,
    autor TEXT NOT NULL DEFAULT 'claude' CHECK (autor IN ('claude', 'agent')),
    stav TEXT NOT NULL DEFAULT 'k_revizi' CHECK (stav IN ('k_revizi', 'test', 'schvaleno', 'odeslano', 'zahozeno')),
    kolo TEXT,
    test_odeslan TEXT,
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now')),
    upraveno TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS terminy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    osloveni_id INTEGER REFERENCES osloveni(id),
    typ TEXT NOT NULL CHECK (typ IN ('pohovor', 'ukol', 'jine')),
    nazev TEXT NOT NULL,
    zacatek TEXT NOT NULL,
    konec TEXT,
    odkaz TEXT,
    poznamka TEXT,
    hotovo INTEGER NOT NULL DEFAULT 0,
    zprava_id INTEGER REFERENCES zpravy(id),
    zdroj TEXT NOT NULL DEFAULT 'rucne',
    UNIQUE (zprava_id, typ)
);
CREATE TABLE IF NOT EXISTS zadani (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    osloveni_id INTEGER REFERENCES osloveni(id),
    zprava_id INTEGER UNIQUE REFERENCES zpravy(id),
    text TEXT,
    prilohy TEXT,
    souhrn TEXT,
    navrh TEXT,
    otazky TEXT,
    termin TEXT,
    stav TEXT NOT NULL DEFAULT 'ceka' CHECK (stav IN ('ceka', 'bezi', 'hotovo', 'chyba')),
    chyba TEXT,
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now')),
    zpracovano TEXT
);
"""

NOVE_STAVY = "('navrh', 'odeslano', 'prijato', 'jednani', 'pohovor', 'ukol', 'feedback', 'nabidka', 'zamitnuto', 'bez_odpovedi')"


def _prestav_osloveni(conn):
    """Starou tabulku oslovení s užším výčtem stavů přestaví; stav odpoved přejde na jednani."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'osloveni'").fetchone()[0]
    if "'feedback'" in sql:
        return
    jmena = [r[1] for r in conn.execute("PRAGMA table_info(osloveni)")]
    sloupce = ", ".join(jmena)
    vyber = ", ".join("CASE stav WHEN 'odpoved' THEN 'jednani' ELSE stav END" if j == "stav" else j for j in jmena)
    nove = re.sub(r"\(\s*'navrh'[^)]*\)", NOVE_STAVY, sql, count=1).replace("CREATE TABLE osloveni", "CREATE TABLE osloveni_nova", 1)
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(nove)
        conn.execute(f"INSERT INTO osloveni_nova ({sloupce}) SELECT {vyber} FROM osloveni")
        conn.execute("DROP TABLE osloveni")
        conn.execute("ALTER TABLE osloveni_nova RENAME TO osloveni")
        conn.execute("UPDATE zpravy SET navrh_stavu = 'jednani' WHERE navrh_stavu = 'odpoved'")
        conn.execute("UPDATE udalosti SET typ = 'jednani' WHERE typ = 'odpoved'")
        conn.execute("COMMIT")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def migrate(conn):
    """Doplní sloupce a tabulky pro CRM. Opakované volání nic nemění."""
    init(conn)
    for tabulka, sloupce in NOVE_SLOUPCE.items():
        mame = {r[1] for r in conn.execute(f"PRAGMA table_info({tabulka})")}
        for jmeno, typ in sloupce:
            if jmeno not in mame:
                conn.execute(f"ALTER TABLE {tabulka} ADD COLUMN {jmeno} {typ}")
    conn.executescript(SCHEMA_CRM)
    mame = {r[1] for r in conn.execute("PRAGMA table_info(terminy)")}
    if "forma" not in mame:  # osobně / online; staré termíny s odkazem na schůzku jsou online
        conn.execute("ALTER TABLE terminy ADD COLUMN forma TEXT")
        conn.execute("UPDATE terminy SET forma = 'online' WHERE typ = 'pohovor' AND odkaz IS NOT NULL")
    if "misto" not in mame:  # adresa osobního pohovoru
        conn.execute("ALTER TABLE terminy ADD COLUMN misto TEXT")
    conn.commit()
    _prestav_osloveni(conn)
    from kariera import copywriter  # tabulka úkolů copywritera a sloupce návrhů
    copywriter.migrate(conn)
    from kariera import nove_firmy  # náborové maily od firem bez leadu
    nove_firmy.migrate(conn)
    from kariera import davka  # dávky po sběru: shoda, e-maily, návrhy
    davka.migrate(conn)
    from kariera import sumar  # sumář firmy a shoda x/10 pro revizi návrhů
    sumar.migrate(conn)
    from kariera import notifikace  # zvonek v záhlaví
    notifikace.migrate(conn)
    from kariera import posta  # fronta nespárovaných příchozích mailů
    posta.migrate(conn)
    from kariera import klasifikace  # typ zprávy podle modelu a důvod ke kontrole
    klasifikace.migrate(conn)
    from kariera import ulohy  # fronta dlouhých úloh (sběr, kontakty)
    ulohy.migrate(conn)
    return conn
