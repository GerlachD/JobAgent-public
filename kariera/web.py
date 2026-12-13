"""Kariéra CRM: webové API a statické UI. Spuštění: uv run kariera-web (adresa z JOBAGENT_HOST a JOBAGENT_PORT)."""
import os
import secrets
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse

from kariera import cli, copywriter, davka, db, llm, nastaveni, navrhy, notifikace, nove_firmy, posta, posta_klient, profil, terminy, skillsety, ulohy, zadani

STATIC = Path(__file__).parent / "static"
STAVY = ("odeslano", "prijato", "jednani", "pohovor", "ukol", "feedback", "nabidka", "zamitnuto", "bez_odpovedi")
TYPY_TERMINU = ("pohovor", "ukol", "jine")


def vytvor_app(db_path=db.DEFAULT_PATH, token=None, run=None, profil_dir=profil.PROFIL):
    """Aplikace nad jednou databází. Pro testy jde podvrhnout token a poštu (run)."""
    app = FastAPI(title="Kariéra CRM")
    kw_run = {"run": run} if run else {}

    def conn():
        # FastAPI spouští závislost a endpoint v různých vláknech, proto check_same_thread=False.
        c = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        db.migrate(c)
        try:
            yield c
        finally:
            c.close()

    def autorizace(authorization: str = Header(default="")):
        if not secrets.compare_digest((authorization or "").encode(), ("Bearer " + (token or nastaveni.token())).encode()):
            raise HTTPException(401, "chybí nebo nesedí token")

    def chyba(e):
        raise HTTPException(400, str(e))

    def radky(cur):
        return [dict(r) for r in cur]

    api = {"dependencies": [Depends(autorizace)]}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/nastaveni.js")
    def nastaveni_js():
        return FileResponse(STATIC / "nastaveni.js", media_type="text/javascript")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/api/prehled", **api)
    def prehled(c=Depends(conn)):
        dnes = date.today().isoformat()
        return {
            "firmy": c.execute("SELECT count(*) FROM firmy").fetchone()[0],
            "ve_vyberu": c.execute("SELECT count(*) FROM firmy WHERE vyber = 'kontakt'").fetchone()[0],
            "stavy": dict(c.execute("SELECT stav, count(*) FROM osloveni WHERE vyrazeno IS NULL GROUP BY stav").fetchall()),
            "navrhy_k_revizi": c.execute("SELECT count(*) FROM navrhy WHERE stav IN ('k_revizi', 'test', 'schvaleno')").fetchone()[0],
            "follow_up": radky(c.execute(
                "SELECT o.id, f.nazev, o.follow_up, o.stav, o.sekvence FROM osloveni o JOIN firmy f USING (ico)"
                " WHERE o.follow_up <= ? AND o.stav IN ('odeslano', 'prijato') AND o.vyrazeno IS NULL ORDER BY o.follow_up", (dnes,))),
            "follow_upy": radky(c.execute(  # všechny naplánované, i budoucí, pro správu v přehledu
                "SELECT o.id, f.nazev, o.follow_up, o.stav, o.sekvence, d.druh,"
                # Stav návrhu pro tento krok: rozepsaný návrh, běžící úloha copywriteru, nebo nic (zahozený se nepočítá).
                " (SELECT n.stav FROM navrhy n WHERE n.osloveni_id = o.id AND n.druh = d.druh AND n.stav != 'zahozeno'"
                "  ORDER BY n.id DESC LIMIT 1) AS navrh,"
                " (SELECT u.stav FROM copy_ukoly u WHERE u.osloveni_id = o.id AND u.druh = d.druh"
                "  ORDER BY u.id DESC LIMIT 1) AS ukol"
                " FROM osloveni o JOIN firmy f USING (ico)"
                " JOIN (SELECT 1 AS s, 'follow_up' AS druh UNION ALL SELECT 2, 'rozlouceni') d ON d.s = min(max(o.sekvence, 1), 2)"
                " WHERE o.follow_up IS NOT NULL AND o.stav IN ('odeslano', 'prijato') AND o.vyrazeno IS NULL ORDER BY o.follow_up")),
            "nove_odpovedi": radky(c.execute(
                "SELECT z.id, z.osloveni_id, f.nazev, z.predmet, z.datum, z.navrh_stavu, z.typ, z.kontrola FROM zpravy z JOIN firmy f USING (ico)"
                " JOIN osloveni o ON o.id = z.osloveni_id AND o.vyrazeno IS NULL WHERE z.smer = 'in' AND z.potvrzeno = 0"
                " AND (z.navrh_stavu IS NOT NULL OR z.kontrola IS NOT NULL) ORDER BY z.datum DESC")),
            "terminy": terminy.kalendar(c, dnes, (date.today() + timedelta(days=14)).isoformat()),
            "nove_firmy": nove_firmy.seznam(c),
            "davka": davka.aktualni(c),
        }

    @app.get("/api/firmy", **api)
    def firmy(c=Depends(conn)):
        rows = radky(c.execute(
            "SELECT f.ico, f.nazev, f.velikost, f.web, f.emaily, f.kontakt_osoba, f.formular_url, f.fit, f.vyber, f.poznamka,"
            " (SELECT max(h.kategorie) FROM hodnoceni h WHERE h.ico = f.ico) AS skupina,"
            " (SELECT o.stav FROM osloveni o WHERE o.ico = f.ico ORDER BY o.id DESC LIMIT 1) AS osloveni"
            " FROM firmy f WHERE f.fit IS NOT NULL OR f.vyber IS NOT NULL"
            " OR EXISTS (SELECT 1 FROM osloveni o WHERE o.ico = f.ico) ORDER BY coalesce(f.fit, 0) DESC, f.nazev"))
        inz = {}
        for r in c.execute("SELECT ico, pozice, url FROM inzeraty WHERE ico IS NOT NULL AND vyrazeno IS NULL"):
            inz.setdefault(r["ico"], []).append({"pozice": r["pozice"], "url": r["url"]})
        leady, navrh = {}, {}
        # Leady nemají vazbu na inzerát (inzerat_url je prázdné), pozici proto nese předmět odeslaného mailu.
        for r in c.execute("SELECT o.id, o.ico, o.stav, o.predmet, o.odeslano, o.vyrazeno, i.pozice FROM osloveni o"
                           " LEFT JOIN inzeraty i ON i.url = o.inzerat_url ORDER BY o.id DESC"):
            leady.setdefault(r["ico"], []).append({"id": r["id"], "stav": r["stav"], "pozice": r["pozice"] or r["predmet"],
                                                   "odeslano": r["odeslano"], "vyrazeno": bool(r["vyrazeno"])})
        for r in c.execute("SELECT ico, stav FROM navrhy WHERE stav IN ('k_revizi', 'test', 'schvaleno')"):
            navrh[r["ico"]] = r["stav"]
        skore = dict(c.execute("SELECT ico, skore FROM firmy_sumar").fetchall())
        for r in rows:
            r["inzeraty"] = inz.get(r["ico"], [])[:5]
            r["pocet_inzeratu"] = len(inz.get(r["ico"], []))
            r["leady"] = leady.get(r["ico"], [])
            r["navrh"] = navrh.get(r["ico"])
            r["skore"] = skore.get(r["ico"])
        return rows

    @app.get("/api/firmy/{ico}", **api)
    def firma_detail(ico: str, c=Depends(conn)):
        f = c.execute("SELECT * FROM firmy WHERE ico = ?", (ico,)).fetchone()
        if not f:
            raise HTTPException(404, "firma neexistuje")
        leady = radky(c.execute(
            "SELECT id, inzerat_url, komu, predmet, stav, odeslano, follow_up, kolo, kolo_pohovoru, sekvence, vyrazeno, poznamka"
            " FROM osloveni WHERE ico = ? ORDER BY coalesce(odeslano, '') DESC, id DESC", (ico,)))
        ids = [o["id"] for o in leady] or [0]
        q = ",".join("?" * len(ids))
        historie = radky(c.execute(
            f"SELECT 'udalost' AS druh, osloveni_id, datum, typ, text, NULL AS predmet FROM udalosti WHERE osloveni_id IN ({q})"
            f" UNION ALL SELECT 'zprava', osloveni_id, datum, smer, NULL, predmet FROM zpravy WHERE osloveni_id IN ({q})"
            " ORDER BY datum DESC", ids + ids))
        hlasil = {o["inzerat_url"] for o in leady if o["inzerat_url"]}
        inz = radky(c.execute("SELECT url, pozice, portal, lokalita, nalezeno, naposledy_videno, vyrazeno FROM inzeraty WHERE ico = ?"
                              " ORDER BY vyrazeno IS NOT NULL, naposledy_videno DESC", (ico,)))
        for i in inz:
            i["hlasil"] = i["url"] in hlasil
        zaznamy = radky(c.execute(f"""
            SELECT * FROM (
              SELECT nalezeno AS cas, 'inzerat' AS druh, 'Nalezen inzerát: ' || pozice || ' (' || portal || ')' AS text, url AS odkaz, NULL AS osloveni_id
                FROM inzeraty WHERE ico = ?
              UNION ALL SELECT datum, 'hodnoceni', 'Hodnocení shody: skupina ' || kategorie || coalesce(' · ' || duvod, ''), NULL, NULL
                FROM hodnoceni WHERE ico = ?
              UNION ALL SELECT d.vytvoreno, 'davka', 'Zařazena do dávky ' || d.id || ' po sběru', NULL, NULL
                FROM davka_firmy df JOIN davky d ON d.id = df.davka_id WHERE df.ico = ?
              UNION ALL SELECT datum, 'sumar', 'Sumář modelu: shoda ' || coalesce(skore || '/10', '?') || coalesce(' · ' || sumar, ''), NULL, NULL
                FROM firmy_sumar WHERE ico = ?
              UNION ALL SELECT vytvoreno, 'copy', 'Copywriterovi zadán návrh (' || druh || ')' || CASE stav WHEN 'chyba' THEN ', nedopsal: ' || coalesce(chyba, '') ELSE '' END, NULL, osloveni_id
                FROM copy_ukoly WHERE ico = ?
              UNION ALL SELECT vytvoreno, 'navrh', 'Návrh mailu: ' || predmet || ' · ' || stav, NULL, osloveni_id
                FROM navrhy WHERE ico = ?
              UNION ALL SELECT test_odeslan, 'navrh', 'Test návrhu odeslán: ' || predmet, NULL, NULL
                FROM navrhy WHERE ico = ? AND test_odeslan IS NOT NULL
              UNION ALL SELECT odeslano, 'lead', 'Odesláno oslovení: ' || predmet || ' → ' || komu, NULL, id
                FROM osloveni WHERE ico = ? AND odeslano IS NOT NULL
              UNION ALL SELECT replace(replace(datum, 'T', ' '), 'Z', ''), CASE smer WHEN 'in' THEN 'prislo' ELSE 'odeslo' END,
                     CASE smer WHEN 'in' THEN 'Přišlo: ' ELSE 'Odešlo: ' END || coalesce(predmet, ''), NULL, osloveni_id
                FROM zpravy WHERE ico = ?
              UNION ALL SELECT datum, 'udalost', 'Lead: ' || typ || coalesce(' · ' || text, ''), NULL, osloveni_id
                FROM udalosti WHERE osloveni_id IN ({q})
              UNION ALL SELECT zacatek, 'termin', 'Termín: ' || nazev, odkaz, osloveni_id
                FROM terminy WHERE osloveni_id IN ({q})
            ) WHERE cas IS NOT NULL ORDER BY cas DESC""", [ico] * 9 + ids + ids))
        return {"firma": dict(f), "leady": leady, "historie": historie, "inzeraty": inz, "zaznamy": zaznamy,
                "navrhy": radky(c.execute("SELECT id, druh, predmet, stav, vytvoreno, inzerat_url FROM navrhy WHERE ico = ?"
                                          " ORDER BY id DESC", (ico,))),
                "hodnoceni": radky(c.execute("SELECT kategorie, duvod, kolo, datum FROM hodnoceni WHERE ico = ? ORDER BY id DESC",
                                             (ico,))),
                "terminy": radky(c.execute(f"SELECT * FROM terminy WHERE osloveni_id IN ({q}) ORDER BY zacatek DESC", ids))}

    @app.post("/api/firmy/{ico}/poznamka", **api)
    def firma_poznamka(ico: str, poznamka: str = Body("", embed=True), c=Depends(conn)):
        if not c.execute("UPDATE firmy SET poznamka = ? WHERE ico = ?", (poznamka.strip() or None, ico)).rowcount:
            raise HTTPException(404, "firma neexistuje")
        c.commit()
        return {"ok": True}

    @app.post("/api/firmy/{ico}/vyber", **api)
    def vyber(ico: str, vyber: str | None = Body(None, embed=True), c=Depends(conn)):
        if vyber not in (None, "kontakt", "vyrazeno"):
            chyba("vyber musí být kontakt, vyrazeno nebo null")
        c.execute("UPDATE firmy SET vyber = ? WHERE ico = ?", (vyber, ico))
        c.commit()
        return {"ok": True}

    @app.get("/api/osloveni", **api)
    def osloveni(vyrazene: bool = False, c=Depends(conn)):
        return radky(c.execute(
            "SELECT o.id, o.ico, f.nazev, o.komu, o.predmet, o.stav, o.kanal, o.odeslano, o.follow_up, o.kolo, o.kolo_pohovoru, o.sekvence,"
            " (SELECT max(z.datum) FROM zpravy z WHERE z.osloveni_id = o.id) AS posledni_zprava,"
            " (SELECT max(u.datum) FROM udalosti u WHERE u.osloveni_id = o.id AND u.typ = o.stav) AS ve_stavu_od,"
            " (SELECT min(t.zacatek) FROM terminy t WHERE t.osloveni_id = o.id AND t.hotovo = 0 AND t.zacatek >= date('now')) AS dalsi_termin,"
            " (SELECT count(*) FROM zadani d WHERE d.osloveni_id = o.id) AS zadani,"
            " (SELECT max(z.datum) FROM zpravy z WHERE z.osloveni_id = o.id AND z.smer = 'in') AS posledni_odpoved,"
            " (SELECT count(*) FROM zpravy z WHERE z.osloveni_id = o.id AND z.smer = 'in' AND z.potvrzeno = 0"
            "  AND (z.navrh_stavu IS NOT NULL OR z.kontrola IS NOT NULL)) AS k_potvrzeni"
            " FROM osloveni o JOIN firmy f USING (ico) WHERE (o.vyrazeno IS NOT NULL) = ? ORDER BY o.odeslano DESC, o.id DESC", (vyrazene,)))

    @app.get("/api/osloveni/{oid}", **api)
    def osloveni_detail(oid: int, c=Depends(conn)):
        o = c.execute("SELECT o.*, f.nazev FROM osloveni o JOIN firmy f USING (ico) WHERE o.id = ?", (oid,)).fetchone()
        if not o:
            raise HTTPException(404, "oslovení neexistuje")
        return {"osloveni": dict(o),
                "zpravy": radky(c.execute("SELECT * FROM zpravy WHERE osloveni_id = ? ORDER BY datum", (oid,))),
                "udalosti": radky(c.execute("SELECT * FROM udalosti WHERE osloveni_id = ? ORDER BY datum", (oid,))),
                "terminy": radky(c.execute("SELECT * FROM terminy WHERE osloveni_id = ? ORDER BY zacatek", (oid,))),
                "zadani": radky(c.execute("SELECT d.id, d.zprava_id, d.prilohy, d.souhrn, d.navrh, d.otazky, d.termin, d.stav, d.chyba,"
                                          " d.zpracovano, m.predmet FROM zadani d JOIN zpravy m ON m.id = d.zprava_id"
                                          " WHERE d.osloveni_id = ? ORDER BY d.id", (oid,)))}

    @app.post("/api/osloveni/{oid}/stav", **api)
    def zmen_stav(oid: int, stav: str = Body(...), text: str = Body(""), c=Depends(conn)):
        if stav not in STAVY:
            chyba("neznámý stav " + stav)
        konec = stav in ("nabidka", "zamitnuto", "bez_odpovedi")
        pred = c.execute("SELECT stav FROM osloveni WHERE id = ?", (oid,)).fetchone()
        nove_kolo = stav == "pohovor" and pred is not None and pred[0] != "pohovor"
        c.execute("UPDATE osloveni SET stav = ?, follow_up = CASE WHEN ? THEN NULL ELSE follow_up END,"
                  " kolo_pohovoru = kolo_pohovoru + ? WHERE id = ?", (stav, konec, 1 if nove_kolo else 0, oid))
        c.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, ?, ?)", (oid, stav, text or "ručně v CRM"))
        c.commit()
        return {"ok": True}

    @app.post("/api/osloveni/{oid}/vyradit", **api)
    def vyradit(oid: int, text: str = Body("", embed=True), c=Depends(conn)):
        c.execute("UPDATE osloveni SET vyrazeno = datetime('now'), follow_up = NULL WHERE id = ?", (oid,))
        c.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, 'vyrazeno', ?)", (oid, text or "lead vyřazen v CRM"))
        c.commit()
        return {"ok": True}

    @app.post("/api/osloveni/{oid}/obnovit", **api)
    def obnovit(oid: int, c=Depends(conn)):
        c.execute("UPDATE osloveni SET vyrazeno = NULL WHERE id = ?", (oid,))
        c.execute("INSERT INTO udalosti (osloveni_id, typ, text) VALUES (?, 'obnoveno', 'lead vrácen do přehledu')", (oid,))
        c.commit()
        return {"ok": True}

    @app.post("/api/zpravy/{zid}/odebrat", **api)
    def odebrat_zpravu(zid: int, c=Depends(conn)):
        c.execute("UPDATE zpravy SET osloveni_id = NULL, potvrzeno = 1 WHERE id = ?", (zid,))
        c.commit()
        return {"ok": True}

    @app.post("/api/osloveni/{oid}/kolo", **api)
    def kolo(oid: int, kolo: int = Body(..., embed=True), c=Depends(conn)):
        c.execute("UPDATE osloveni SET kolo_pohovoru = max(0, ?) WHERE id = ?", (kolo, oid))
        c.commit()
        return {"ok": True}

    @app.get("/api/kalendar", **api)
    def kalendar(od: str, do: str, c=Depends(conn)):
        return terminy.kalendar(c, od, do)

    @app.post("/api/terminy", **api)
    def novy_termin(osloveni_id: int | None = Body(None), typ: str = Body(...), nazev: str = Body(...),
                    zacatek: str = Body(...), konec: str | None = Body(None), odkaz: str | None = Body(None),
                    poznamka: str | None = Body(None), forma: str | None = Body(None), misto: str | None = Body(None),
                    c=Depends(conn)):
        if typ not in TYPY_TERMINU:
            chyba("neznámý typ termínu " + typ)
        if forma not in (None, "osobne", "online"):
            chyba("neznámá forma " + forma)
        cur = c.execute("INSERT INTO terminy (osloveni_id, typ, nazev, zacatek, konec, odkaz, poznamka, forma, misto)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (osloveni_id, typ, nazev.strip() or typ, zacatek, konec, odkaz, poznamka,
                         forma or (terminy.forma(odkaz) if typ == "pohovor" and odkaz else None), (misto or "").strip() or None))
        if osloveni_id and typ == "pohovor":
            terminy.prepocitej_kolo(c, osloveni_id)
        c.commit()
        return {"ok": True, "id": cur.lastrowid}

    @app.post("/api/terminy/{tid}", **api)
    def uprav_termin(tid: int, forma: str | None = Body(None), misto: str | None = Body(None), c=Depends(conn)):
        if forma not in (None, "osobne", "online"):
            chyba("neznámá forma " + forma)
        c.execute("UPDATE terminy SET forma = ?, misto = ? WHERE id = ?", (forma, (misto or "").strip() or None, tid))
        c.commit()
        return {"ok": True}

    @app.get("/api/terminy/{tid}/ics", **api)
    def termin_ics(tid: int, c=Depends(conn)):
        from fastapi.responses import Response
        t = c.execute("SELECT t.*, f.nazev AS firma FROM terminy t LEFT JOIN osloveni o ON o.id = t.osloveni_id"
                      " LEFT JOIN firmy f ON f.ico = o.ico WHERE t.id = ?", (tid,)).fetchone()
        if not t:
            raise HTTPException(404, "termín neexistuje")
        return Response(terminy.ics(dict(t), t["firma"]), media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="termin-{tid}.ics"'})

    @app.post("/api/terminy/{tid}/hotovo", **api)
    def termin_hotovo(tid: int, hotovo: int = Body(1, embed=True), c=Depends(conn)):
        c.execute("UPDATE terminy SET hotovo = ? WHERE id = ?", (hotovo, tid))
        c.commit()
        return {"ok": True}

    @app.delete("/api/terminy/{tid}", **api)
    def smaz_termin(tid: int, c=Depends(conn)):
        c.execute("DELETE FROM terminy WHERE id = ?", (tid,))
        c.commit()
        return {"ok": True}

    @app.post("/api/zpravy/{zid}/zadani", **api)
    def oznac_zadani(zid: int, c=Depends(conn)):
        z = c.execute("SELECT osloveni_id FROM zpravy WHERE id = ?", (zid,)).fetchone()
        if not z or not z[0]:
            raise HTTPException(404, "zpráva nepatří k žádnému leadu")
        terminy.zaloz_zadani(c, zid, z[0])
        c.commit()
        zid_ = c.execute("SELECT id FROM zadani WHERE zprava_id = ?", (zid,)).fetchone()[0]
        zadani.zpracuj_na_pozadi(db_path, [zid_])
        return {"ok": True, "id": zid_}

    @app.post("/api/zadani/{did}/zpracovat", **api)
    def zpracuj_zadani(did: int, c=Depends(conn)):
        c.execute("UPDATE zadani SET stav = 'ceka' WHERE id = ?", (did,))
        c.commit()
        zadani.zpracuj_na_pozadi(db_path, [did])
        return {"ok": True}

    @app.post("/api/osloveni/{oid}/follow-up", **api)
    def follow_up(oid: int, datum: str | None = Body(None, embed=True), c=Depends(conn)):
        c.execute("UPDATE osloveni SET follow_up = ? WHERE id = ?", (datum or None, oid))
        zahozeno = 0
        if not datum:  # zrušený follow-up: rozepsané návrhy follow-upu a rozloučení už nejsou potřeba
            zahozeno = c.execute("UPDATE navrhy SET stav = 'zahozeno', upraveno = datetime('now') WHERE osloveni_id = ?"
                                 " AND druh IN ('follow_up', 'rozlouceni') AND stav IN ('k_revizi', 'test', 'schvaleno')",
                                 (oid,)).rowcount
        c.commit()
        return {"ok": True, "zahozeno_navrhu": zahozeno}

    @app.post("/api/zpravy/{zid}/potvrdit", **api)
    def potvrdit(zid: int, prijmout: bool = Body(True, embed=True), c=Depends(conn)):
        z = c.execute("SELECT * FROM zpravy WHERE id = ?", (zid,)).fetchone()
        if not z:
            raise HTTPException(404, "zpráva neexistuje")
        if prijmout and z["navrh_stavu"]:
            zmen_stav(z["osloveni_id"], z["navrh_stavu"], "z odpovědi: " + (z["predmet"] or ""), c)
        c.execute("UPDATE zpravy SET potvrzeno = ? WHERE id = ?", (1 if prijmout else -1, zid))
        c.commit()
        return {"ok": True}

    @app.post("/api/posta/sync", **api)
    def sync(c=Depends(conn)):
        try:
            vysledek = posta.synchronizuj(c, **kw_run)
        except RuntimeError as e:
            chyba(e)
        if not run:
            zadani.zpracuj_na_pozadi(db_path, [r[0] for r in c.execute("SELECT id FROM zadani WHERE stav = 'ceka'")])
        return vysledek

    @app.post("/api/nove-firmy/zalozit", **api)
    def nova_firma(domena: str = Body(...), nazev: str | None = Body(None), c=Depends(conn)):
        try:
            oid = nove_firmy.zaloz_lead(c, domena, nazev)
        except ValueError as e:
            chyba(e)
        try:
            posta.synchronizuj(c, **kw_run)  # hned přiřadí maily z domény k novému leadu
        except RuntimeError:
            pass
        return {"ok": True, "osloveni_id": oid}

    @app.get("/api/nove-firmy/maily", **api)
    def maily_firmy(domena: str, c=Depends(conn)):
        return nove_firmy.maily(c, domena)

    @app.post("/api/nove-firmy/ignorovat", **api)
    def ignoruj_firmu(domena: str = Body(..., embed=True), c=Depends(conn)):
        nove_firmy.ignoruj(c, domena)
        return {"ok": True}

    @app.get("/api/profil", **api)
    def cti_profil():
        return profil.stav(profil_dir)

    @app.put("/api/profil", **api)
    def uloz_profil(text_profilu: str | None = Body(None, alias="profil"), cv_text: str | None = Body(None)):
        if text_profilu is not None:
            profil.uloz("profil", text_profilu, profil_dir)
        if cv_text is not None:
            profil.uloz("cv", cv_text, profil_dir)
        return profil.stav(profil_dir)

    @app.post("/api/profil/cv", **api)
    async def nahraj_cv(request: Request, jmeno: str = "zivotopis.pdf"):
        try:
            return profil.nahraj_cv(await request.body(), jmeno, profil_dir)
        except profil.Chyba as e:
            chyba(e)

    @app.get("/api/nastaveni", **api)
    def cti_nastaveni():
        return {"nastaveni": nastaveni.nacti(), "tajne": nastaveni.stav_tajnych()}

    @app.put("/api/nastaveni", **api)
    def uloz_nastaveni(zmeny: dict = Body(...)):
        try:
            return {"nastaveni": nastaveni.uloz(zmeny), "tajne": nastaveni.stav_tajnych()}
        except nastaveni.Chyba as e:
            chyba(e)

    @app.put("/api/nastaveni/tajne", **api)
    def uloz_tajne(zmeny: dict[str, str] = Body(...)):
        try:
            return {"tajne": nastaveni.uloz_tajne(zmeny)}
        except nastaveni.Chyba as e:
            chyba(e)

    @app.post("/api/nastaveni/test-modelu", **api)
    def test_modelu(skillset: str = Body("", embed=True)):
        return llm.otestuj(skillset)

    @app.post("/api/nastaveni/test-posty", **api)
    def test_posty():
        return posta_klient.otestuj()

    @app.get("/api/nastaveni/modely", **api)
    def seznam_modelu():
        return {"modely": llm.modely()}

    @app.get("/api/copywriter", **api)
    def copy_ukoly(c=Depends(conn)):
        return copywriter.seznam(c)  # návrhy píše pracovník na pozadí

    @app.post("/api/copywriter", **api)
    def copy_zadej(druh: str = Body(...), ico: str | None = Body(None), osloveni_id: int | None = Body(None),
                   zprava_id: int | None = Body(None), pokyn: str = Body(""), c=Depends(conn)):
        try:
            return {"ok": True, "id": copywriter.zadej(c, druh, ico, osloveni_id, zprava_id, pokyn,
                                                       slozka_profilu=profil_dir)}
        except copywriter.Chyba as e:
            chyba(e)

    @app.post("/api/navrhy/{nid}/pregenerovat", **api)
    def pregeneruj(nid: int, pokyn: str = Body("", embed=True), c=Depends(conn)):
        """Copywriter napíše návrh znovu; stará verze zůstane, dokud nová nedorazí, pak se zahodí."""
        try:
            n = navrhy.nacti(c, nid)
        except navrhy.Chyba as e:
            chyba(e)
        if n["stav"] not in ("k_revizi", "test", "schvaleno"):
            chyba("přegenerovat jde jen návrh, který ještě neodešel")
        if c.execute("SELECT 1 FROM copy_ukoly WHERE nahrazuje = ? AND stav IN ('ceka', 'bezi')", (nid,)).fetchone():
            chyba("nová verze se už píše")
        puvodni = (c.execute("SELECT pokyn FROM copy_ukoly WHERE navrh_id = ?", (nid,)).fetchone() or [""])[0] or ""
        zadani = "\n".join(x for x in (puvodni.strip(),
                 f"Napiš novou verzi, jinou než předchozí (předmět předchozí verze: „{n['predmet']}“).",
                 f"Pokyn uživatele: {pokyn.strip()}" if pokyn.strip() else "") if x)
        try:
            return {"ok": True, "id": copywriter.zadej(c, n["druh"] or "osloveni", n["ico"], n["osloveni_id"], None, zadani,
                                                       slozka_profilu=profil_dir, nahrazuje=nid)}
        except copywriter.Chyba as e:
            chyba(e)

    @app.get("/api/navrhy", **api)
    def seznam_navrhu(c=Depends(conn)):
        # Odkazy pro revizi: inzerát, na který návrh navazuje (jinak nejnovější inzerát firmy), kariérní stránka a web.
        zmena = profil.zmeneno(profil_dir)
        L = radky(c.execute(
            "SELECT n.*, f.nazev, f.web, f.url_kariera, f.formular_url, f.fit, i.url AS inzerat, i.pozice, i.portal,"
            " s.sumar, s.skore, s.sedi, s.chybi,"
            " (SELECT u.stav FROM copy_ukoly u WHERE u.nahrazuje = n.id AND u.stav IN ('ceka', 'bezi') LIMIT 1) AS pregeneruje"
            " FROM navrhy n LEFT JOIN firmy f USING (ico) LEFT JOIN firmy_sumar s USING (ico)"
            " LEFT JOIN inzeraty i ON i.url = coalesce(n.inzerat_url, (SELECT j.url FROM inzeraty j WHERE j.ico = n.ico AND j.vyrazeno IS NULL"
            "  ORDER BY j.naposledy_videno DESC LIMIT 1))"
            " WHERE n.stav NOT IN ('odeslano', 'zahozeno') ORDER BY n.id"))
        for n in L:
            n["upozorneni"] = navrhy.upozorneni(n, zmena)
        return L

    @app.post("/api/navrhy/hromadne", **api)
    def hromadne(ids: list[int] = Body(...), akce: str = Body(...), c=Depends(conn)):
        """Stránka posílá návrhy po jednom kvůli průběhu a souhrn pak uloží do notifikací (/api/notifikace/hromadne)."""
        if akce not in ("test", "odeslat", "zahodit"):
            chyba("akce musí být test, odeslat nebo zahodit")
        return {"vysledky": navrhy.hromadne(c, ids, akce, pauza=0 if len(ids) == 1 else 3.0, **kw_run)}

    @app.post("/api/notifikace/hromadne", **api)
    def hromadne_souhrn(akce: str = Body(...), ok: int = Body(...), celkem: int = Body(...), chyby: list[str] = Body([]),
                        c=Depends(conn)):
        slovo = {"test": "Testy odeslány", "odeslat": "Odesláno firmám", "zahodit": "Zahozeno"}.get(akce, akce)
        text = f"{slovo}: {ok} z {celkem}" + (f". Nepovedlo se: {'; '.join(chyby)[:400]}" if chyby else "")
        notifikace.zapis(c, "hromadne" if not chyby else "chyba", text, "navrhy")
        return {"ok": True}

    @app.get("/api/notifikace", **api)
    def seznam_notifikaci(c=Depends(conn)):
        return notifikace.seznam(c)

    @app.post("/api/notifikace/precteno", **api)
    def notifikace_prectene(c=Depends(conn)):
        notifikace.oznac_prectene(c)
        return {"ok": True}

    @app.put("/api/navrhy/{nid}", **api)
    def uprav_navrh(nid: int, komu: str | None = Body(None), predmet: str | None = Body(None),
                    telo: str | None = Body(None), c=Depends(conn)):
        try:
            navrhy.uprav(c, nid, komu=komu, predmet=predmet, telo=telo)
        except navrhy.Chyba as e:
            chyba(e)
        return {"ok": True}

    @app.post("/api/navrhy/{nid}/{akce}", **api)
    def akce_navrhu(nid: int, akce: str, c=Depends(conn)):
        try:
            if akce == "test":
                navrhy.posli_test(c, nid, **kw_run)
            elif akce == "schvalit":
                navrhy.schval(c, nid)
            elif akce == "odeslat":
                return {"ok": True, "osloveni_id": navrhy.odesli(c, nid, **kw_run)}
            elif akce == "zahodit":
                navrhy.zahod(c, nid)
            else:
                raise HTTPException(404, "neznámá akce")
        except navrhy.Chyba as e:
            chyba(e)
        return {"ok": True}

    @app.get("/api/sber", **api)
    def stav_sberu(c=Depends(conn)):
        return {"ulohy": ulohy.seznam(c), "davka": davka.aktualni(c), "skillsety": skillsety.seznam()}

    @app.post("/api/sber", **api)
    def sber(prah: int | None = Body(None, embed=True), c=Depends(conn)):
        # Po sběru se v pozadí spočítá shoda, dohledají e-maily a copywriter připraví návrhy.
        if prah is not None and not 0 <= prah <= 100:
            chyba("práh shody musí být 0 až 100")
        if c.execute("SELECT 1 FROM ulohy WHERE druh = 'sber' AND stav IN ('ceka', 'bezi')").fetchone():
            chyba("sběr už běží")
        did, uid = davka.spust_sber(c, prah)
        return {"davka": did, "uloha": uid}

    @app.post("/api/ulohy/{uid}/zrusit", **api)
    def zrusit(uid: int, c=Depends(conn)):
        return ulohy.zrus(c, uid)

    return app


def main():
    import uvicorn

    conn = db.init(db.connect())
    db.migrate(conn)
    conn.close()
    pracovnik = ulohy.Pracovnik(db.DEFAULT_PATH, cli.synchronizuj, lambda: 60 * nastaveni.hodnota("posta.interval_min"),
                                kazdy_krok=cli.krok)
    pracovnik.start()
    uvicorn.run(vytvor_app(), host=os.environ.get("JOBAGENT_HOST", "127.0.0.1"), port=int(os.environ.get("JOBAGENT_PORT", "8814")))
