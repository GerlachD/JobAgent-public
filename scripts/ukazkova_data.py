"""Ukázková data pro vyzkoušení aplikace a screenshoty: vymyšlená uchazečka a firmy.

Použití (do prázdné složky dat, ať se nesmíchají se skutečnými):
    JOBAGENT_DATA=/tmp/jobagent-ukazka uv run python scripts/ukazkova_data.py
    JOBAGENT_DATA=/tmp/jobagent-ukazka uv run kariera-web
Všechny firmy, lidé, adresy a IČO jsou smyšlené (domény .example).
"""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kariera import cli, db, nastaveni, profil, ulohy  # noqa: E402

DNES = date.today()


def den(posun, hodina=None):
    d = DNES + timedelta(days=posun)
    return d.isoformat() if hodina is None else datetime(d.year, d.month, d.day, hodina).strftime("%Y-%m-%d %H:%M")


# ico, název, web, velikost, obor, shoda 0–10, co sedí, co chybí, souhrn
FIRMY = [
    ("90000001", "Nordlab Analytics s.r.o.", "https://nordlab.example", "50–99", "Datová analytika", 9,
     "produktová analytika, SQL, práce s B2B klienty", "zkušenost s dbt",
     "Nordlab staví analytickou platformu pro e-shopy a hledá produktového analytika do týmu v Praze."),
    ("90000002", "Kovář & Partneři Software a.s.", "https://kovarpartneri.example", "100–249", "Vývoj software", 8,
     "řízení projektů, agilní tým, komunikace se zákazníkem", "certifikace PMP",
     "Softwarová firma s vlastním ERP pro výrobu, rozšiřuje projektový tým."),
    ("90000003", "Mlýnek Logistics s.r.o.", "https://mlynek.example", "250+", "Logistika", 6,
     "procesní analýza, reporting", "znalost SAP",
     "Logistická firma digitalizuje sklady, hledá analytika procesů."),
    ("90000004", "Brightloop AI s.r.o.", "https://brightloop.example", "10–49", "Umělá inteligence", 9,
     "práce s jazykovými modely, prototypy, Python", "",
     "Start-up s nástroji pro automatizaci zákaznické podpory nad jazykovými modely."),
    ("90000005", "Zelená energie Morava a.s.", "https://zelenaenergie.example", "100–249", "Energetika", 5,
     "datová analýza", "obor energetiky, němčina",
     "Výrobce a obchodník s energií z obnovitelných zdrojů."),
    ("90000006", "Pixelhouse Studio s.r.o.", "https://pixelhouse.example", "10–49", "Digitální agentura", 7,
     "UX výzkum, produktové myšlení", "portfolio designu",
     "Digitální agentura pro e-commerce a mobilní aplikace."),
]
POZICE = {"90000001": "Produktový analytik", "90000002": "Projektový manažer", "90000003": "Analytik procesů",
          "90000004": "AI produktový specialista", "90000005": "Datový analytik", "90000006": "UX analytik"}

PROFIL = """# Profil uchazeče

## Kdo jsem
Jana Nováková, produktová a datová analytička, 6 let praxe v e-commerce a SaaS.

## Co hledám
- Pozice: produktový analytik, projektový manažer, AI produktový specialista.
- Úvazek: HPP nebo IČO, Praha nebo práce na dálku.

## Silné stránky a výsledky
- Zavedla reporting, který zkrátil měsíční uzávěrku o 3 dny.
- SQL, Python, Looker, práce s jazykovými modely.

## Podpis mailů
Jana Nováková
+420 600 000 000, jana.novakova.example
"""


def napln(conn):
    nastaveni.uloz({
        "ja": {"jmeno": "Jana Nováková", "osloveni": "Jano", "email": "jana@novakova.example",
               "telefon": "+420 600 000 000", "test_email": "test@novakova.example", "forma": "HPP nebo IČO",
               "podpis": "Jana Nováková\n+420 600 000 000"},
        "hledani": {"klicova_slova": ["produktový analytik", "projektový manažer", "AI"],
                    "lokality": ["Praha", "remote"], "prah_shody": 75},
        "modely": {"poskytovatel": "openrouter", "vychozi_model": "google/gemma-3-27b-it"},
        "posta": {"imap_server": "imap.novakova.example", "smtp_server": "smtp.novakova.example",
                  "uzivatel": "jana@novakova.example"},
    })
    profil.uloz("profil", PROFIL, profil.PROFIL)

    for ico, nazev, web, velikost, obor, skore, sedi, chybi, sumar in FIRMY:
        dom = web.split("//")[1]
        conn.execute("INSERT OR REPLACE INTO firmy (ico, nazev, web, web_overen, velikost, nace, software, emaily, zdroj)"
                     " VALUES (?, ?, ?, 1, ?, ?, 1, ?, 'ukázka')", (ico, nazev, web, velikost, obor, f"kariera@{dom}"))
        url = f"{web}/kariera/{ico[-1]}"
        conn.execute("INSERT OR REPLACE INTO inzeraty (url, ico, firma_text, pozice, klicove_slovo, portal, lokalita, nalezeno)"
                     " VALUES (?, ?, ?, ?, 'analytik', 'jobs.cz', 'Praha', ?)", (url, ico, nazev, POZICE[ico], den(-12)))
        conn.execute("INSERT OR REPLACE INTO firmy_sumar (ico, sumar, skore, sedi, chybi) VALUES (?, ?, ?, ?, ?)",
                     (ico, sumar, skore, sedi, chybi))
        conn.execute("UPDATE firmy SET fit = ? WHERE ico = ?", (skore * 10 - 2, ico))

    def lead(ico, stav, odeslano, follow_up=None, poznamka=None):
        dom = next(f[2] for f in FIRMY if f[0] == ico).split("//")[1]
        cur = conn.execute(
            "INSERT INTO osloveni (ico, inzerat_url, komu, predmet, telo, stav, odeslano, follow_up, kolo, poznamka)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ukazka', ?)",
            (ico, None, f"kariera@{dom}", f"{POZICE[ico]} – Jana Nováková", "Dobrý den, …", stav,
             odeslano, follow_up, poznamka))
        oid = cur.lastrowid
        conn.execute("INSERT INTO udalosti (osloveni_id, datum, typ, text) VALUES (?, ?, 'odeslano', 'první oslovení')",
                     (oid, odeslano + " 09:12"))
        if stav != "odeslano":
            conn.execute("INSERT INTO udalosti (osloveni_id, datum, typ, text) VALUES (?, ?, ?, 'z odpovědi firmy')",
                         (oid, den(-2, 14), stav))
        return oid

    l1 = lead("90000001", "pohovor", den(-9))
    l2 = lead("90000002", "ukol", den(-14))
    l3 = lead("90000003", "odeslano", den(-8), follow_up=den(-1))
    lead("90000005", "zamitnuto", den(-20))
    l6 = lead("90000006", "jednani", den(-6))

    zpravy = [
        (l1, "90000001", "lucie.svobodova@nordlab.example", "Re: Produktový analytik – Jana Nováková",
         "Dobrý den, paní Nováková, rádi bychom Vás pozvali na první kolo pohovoru…", "pohovor"),
        (l2, "90000002", "hr@kovarpartneri.example", "Případová studie – projektový manažer",
         "Dobrý den, v příloze posíláme zadání případové studie s termínem odevzdání…", "ukol"),
        (l6, "90000006", "petr@pixelhouse.example", "Re: UX analytik",
         "Děkujeme za zájem, můžete poslat ukázky výzkumů, na kterých jste pracovala?", "jednani"),
    ]
    zid = {}
    for i, (oid, ico, od, predmet, uryvek, navrh) in enumerate(zpravy):
        cur = conn.execute("INSERT INTO zpravy (osloveni_id, ico, smer, message_id, od, komu, predmet, datum, uryvek,"
                           " navrh_stavu, potvrzeno) VALUES (?, ?, 'in', ?, ?, 'jana@novakova.example', ?, ?, ?, ?, 1)",
                           (oid, ico, f"<ukazka-{i}@example>", od, predmet, den(-2, 10 + i), uryvek, navrh))
        zid[oid] = cur.lastrowid

    conn.execute("INSERT INTO terminy (osloveni_id, typ, nazev, zacatek, konec, odkaz, forma, zprava_id, zdroj)"
                 " VALUES (?, 'pohovor', 'Pohovor – Nordlab Analytics', ?, ?, 'https://meet.example/nordlab', 'online', ?, 'mail')",
                 (l1, den(2, 10), den(2, 11), zid[l1]))
    conn.execute("INSERT INTO terminy (osloveni_id, typ, nazev, zacatek, zprava_id, zdroj)"
                 " VALUES (?, 'ukol', 'Odevzdat case study – Kovář & Partneři', ?, ?, 'mail')", (l2, den(5, 12), zid[l2]))
    conn.execute("INSERT INTO zadani (osloveni_id, zprava_id, text, prilohy, souhrn, navrh, otazky, termin, stav, zpracovano)"
                 " VALUES (?, ?, ?, '[\"zadani.pdf\"]', ?, ?, ?, ?, 'hotovo', datetime('now'))",
                 (l2, zid[l2], "Navrhněte plán zavedení nového modulu ERP u zákazníka…",
                  "Plán zavedení modulu plánování výroby u středního zákazníka: harmonogram, rizika, komunikace.",
                  "1. Rozdělit zavedení do tří vln.\n2. Pilot na jedné lince.\n3. Týdenní report pro vedení.",
                  "Kdo je u zákazníka sponzor projektu?", den(5)))

    navrhy = [
        ("90000004", "kariera@brightloop.example", "AI produktová specialistka – Jana Nováková", "osloveni", None,
         "Dobrý den,\n\nsleduji, jak Brightloop automatizuje zákaznickou podporu nad jazykovými modely. Posledních šest let "
         "dělám produktovou analytiku v e-commerce a poslední rok stavím prototypy nad jazykovými modely, které v podpoře "
         "ušetřily čtvrtinu ručních odpovědí.\n\nRáda bych se s Vámi potkala na krátkém hovoru, jestli by se Vám taková "
         "zkušenost v týmu hodila. Životopis přikládám.\n\nS pozdravem\nJana Nováková\n+420 600 000 000"),
        ("90000003", "kariera@mlynek.example", "Re: Analytik procesů – Jana Nováková", "follow_up", l3,
         "Dobrý den,\n\nchci se jen připomenout s mou zprávou z minulého týdne k pozici analytika procesů. Digitalizace "
         "skladů mě zajímá a ráda Vám řeknu, jak jsem zkrátila měsíční uzávěrku o tři dny.\n\nS pozdravem\nJana Nováková"),
        ("90000006", "petr@pixelhouse.example", "Re: UX analytik", "odpoved", l6,
         "Dobrý den, pane Petře,\n\nděkuji za odpověď. Posílám odkaz na dva výzkumy: přestavbu košíku e-shopu a test "
         "nové registrace. U obou je popsaný postup i dopad na konverzi.\n\nS pozdravem\nJana Nováková"),
    ]
    for ico, komu, predmet, druh, oid, telo in navrhy:
        conn.execute("INSERT INTO navrhy (ico, komu, predmet, telo, stav, kolo, druh, osloveni_id)"
                     " VALUES (?, ?, ?, ?, 'k_revizi', 'ukazka', ?, ?)", (ico, komu, predmet, telo, druh, oid))

    did = conn.execute("INSERT INTO davky (stav, prah, navrhy_zadany, vytvoreno, dokonceno)"
                       " VALUES ('hotovo', 75, 1, ?, ?)", (den(-1, 7), den(-1, 8))).lastrowid
    for ico, *_ in FIRMY:
        conn.execute("INSERT INTO davka_firmy (davka_id, ico) VALUES (?, ?)", (did, ico))
    for druh, popis in (("sber", "portaly.py"), ("kontakty", "kontakty.py")):
        uid = ulohy.zaloz(conn, druh, [["python", popis]])
        conn.execute("UPDATE ulohy SET stav = 'hotovo', zacato = ?, dokonceno = ?, vystup = 'hotovo' WHERE id = ?",
                     (den(-1, 7), den(-1, 8), uid))
    for typ, text, tab, oid in (("pohovor", "Nordlab Analytics zve na pohovor", "kalendar", l1),
                                ("navrh", "3 nové návrhy k revizi", "navrhy", None),
                                ("davka", "Dávka hotová: 6 firem, 2 nad prahem", "sber", None)):
        conn.execute("INSERT INTO notifikace (typ, text, tab, osloveni_id) VALUES (?, ?, ?, ?)", (typ, text, tab, oid))
    conn.commit()


def main():
    cli.init()
    conn = db.connect(db.DEFAULT_PATH)
    db.migrate(conn)
    if conn.execute("SELECT count(*) FROM firmy").fetchone()[0]:
        print("Databáze už obsahuje firmy, ukázková data přidávám jen do prázdné.", file=sys.stderr)
        return 1
    napln(conn)
    print(f"Ukázková data jsou v {nastaveni.slozka()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
