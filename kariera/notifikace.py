"""Notifikace pro zvonek v záhlaví: co se stalo za posledních 14 dní a co uživatel ještě neviděl.

Většinu skládá z tabulek, které už existují (odpovědi firem, hotové návrhy copywritera, dávky,
odeslané maily); vlastní tabulka `notifikace` drží jen to, co jinde zapsané není, třeba výsledek
hromadné akce. Přečteno = čas posledního otevření zvonku (tabulka nastaveni), sdílený pro všechna zařízení.
Časy jsou UTC ve tvaru 'YYYY-MM-DD HH:MM:SS'. Důležité zprávy (hotová dávka) jdou navíc kanálem
z Nastavení → Upozornění: „aplikace“ jen zvonek, „telegram“ i zpráva botem.
"""
import json
import urllib.request

from kariera import nastaveni

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifikace (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cas TEXT NOT NULL DEFAULT (datetime('now')),
    typ TEXT NOT NULL,
    text TEXT NOT NULL,
    tab TEXT,
    osloveni_id INTEGER
);
CREATE TABLE IF NOT EXISTS nastaveni (
    klic TEXT PRIMARY KEY,
    hodnota TEXT
);
"""

DNU = 14
CAS = "replace(replace({}, 'T', ' '), 'Z', '')"


def migrate(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def zapis(conn, typ, text, tab=None, osloveni_id=None):
    conn.execute("INSERT INTO notifikace (typ, text, tab, osloveni_id) VALUES (?, ?, ?, ?)", (typ, text, tab, osloveni_id))
    conn.commit()


def seznam(conn, limit=60):
    od = f"datetime('now', '-{DNU} days')"
    dotaz = f"""
    SELECT * FROM (
      SELECT {CAS.format('z.datum')} AS cas, 'odpoved' AS typ,
             'Odpověď od ' || f.nazev || ': ' || coalesce(z.predmet, '') AS text, 'prehled' AS tab, z.osloveni_id
        FROM zpravy z JOIN firmy f USING (ico) WHERE z.smer = 'in'
      UNION ALL
      SELECT {CAS.format('n.vytvoreno')}, 'navrh', 'Copywriter připravil návrh: ' || coalesce(f.nazev, '?'), 'navrhy', NULL
        FROM navrhy n LEFT JOIN firmy f USING (ico) WHERE n.autor = 'agent'
      UNION ALL
      SELECT {CAS.format('u.vytvoreno')}, 'chyba', 'Copywriter návrh nedopsal: ' || coalesce(f.nazev, '?') ||
             coalesce(' (' || substr(u.chyba, 1, 120) || ')', ''), 'navrhy', NULL
        FROM copy_ukoly u LEFT JOIN firmy f USING (ico) WHERE u.stav = 'chyba'
      UNION ALL
      SELECT {CAS.format('d.dokonceno')}, 'davka', 'Dávka ' || d.id || ' je hotová, návrhy čekají na revizi', 'navrhy', NULL
        FROM davky d WHERE d.stav = 'hotovo' AND d.dokonceno IS NOT NULL
      UNION ALL
      SELECT {CAS.format('d.vytvoreno')}, 'chyba', 'Dávka ' || d.id || ' skončila chybou: ' || coalesce(d.poznamka, ''), 'sber', NULL
        FROM davky d WHERE d.stav = 'chyba'
      UNION ALL
      SELECT cas, typ, text, tab, osloveni_id FROM notifikace
    ) WHERE cas >= {od} ORDER BY cas DESC LIMIT ?"""
    polozky = [dict(r) for r in conn.execute(dotaz, (limit,))]
    precteno = precteno_kdy(conn)
    for p in polozky:
        p["nova"] = p["cas"] > precteno
    return {"polozky": polozky, "neprectene": sum(p["nova"] for p in polozky), "precteno": precteno}


def precteno_kdy(conn):
    r = conn.execute("SELECT hodnota FROM nastaveni WHERE klic = 'notifikace_precteno'").fetchone()
    return r[0] if r else "1970-01-01 00:00:00"


def oznac_prectene(conn):
    conn.execute("INSERT INTO nastaveni (klic, hodnota) VALUES ('notifikace_precteno', datetime('now'))"
                 " ON CONFLICT (klic) DO UPDATE SET hodnota = excluded.hodnota")
    conn.commit()


def posli(text, volej=None):
    """Send text to the external channel chosen in settings. Returns True when sent; the bell shows it anyway."""
    nast = nastaveni.nacti()["upozorneni"]
    if nast["kanal"] != "telegram":
        return False
    token, chat = nastaveni.tajne()["telegram_token"], nast["telegram_chat_id"]
    if not token or not chat:
        return False
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                 data=json.dumps({"chat_id": chat, "text": text}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with (volej or urllib.request.urlopen)(req, timeout=15) as r:
            return json.loads(r.read() or b"{}").get("ok", False)
    except OSError:
        return False  # Telegram nedostupný; dávka je hotová i bez zprávy
