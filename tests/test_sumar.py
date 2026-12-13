from kariera import db, llm, sumar


def _conn(tmp_path):
    c = db.migrate(db.connect(tmp_path / "k.db"))
    c.execute("INSERT INTO firmy (ico, nazev, fit) VALUES ('1', 'Banka', 90), ('2', 'Pekárna', 80)")
    c.execute("INSERT INTO navrhy (ico, komu, predmet, telo) VALUES ('1', '', 'P', 'T'), ('2', '', 'P', 'T')")
    c.execute("INSERT INTO firmy_texty (ico, web_text, inzerat_text) VALUES ('1', 'Banka pro firmy', 'Hledáme analytika')")
    c.commit()
    return c


def test_sumar_z_modelu(tmp_path):
    c = _conn(tmp_path)
    prompty = []

    def chat(p, max_tokens=0):
        prompty.append(p)
        return 'Tady: {"sumar": "Banka.", "skore": "8/10", "sedi": ["analýza", "SQL"], "chybi": ""}' if "Banka" in p else "nevím"
    assert sumar.doplnit(c, chat=chat, slozka_profilu=tmp_path) == 2
    assert "Hledáme analytika" in prompty[0]
    s = {r["ico"]: dict(r) for r in c.execute("SELECT * FROM firmy_sumar")}
    assert (s["1"]["sumar"], s["1"]["skore"], s["1"]["sedi"]) == ("Banka.", 8, "analýza; SQL")
    assert s["2"]["skore"] is None and "nevrátil" in s["2"]["chybi"]
    assert sumar.doplnit(c, chat=chat, slozka_profilu=tmp_path) == 0  # hotové se nepočítají znovu


def test_busy_nechá_na_příště(tmp_path):
    c = _conn(tmp_path)

    def busy(p, max_tokens=0):
        raise llm.Busy("zámek")
    assert sumar.doplnit(c, chat=busy, slozka_profilu=tmp_path) == 0
    assert c.execute("SELECT count(*) FROM firmy_sumar").fetchone()[0] == 0


def test_agentura_bez_modelu(tmp_path):
    c = db.migrate(db.connect(tmp_path / "k.db"))
    c.execute("INSERT INTO firmy (ico, nazev, nace) VALUES ('7', 'ManpowerGroup s.r.o.', '7810')")
    c.execute("INSERT INTO navrhy (ico, komu, predmet, telo) VALUES ('7', '', 'P', 'T')")
    c.commit()

    def chat(p, max_tokens=0):
        raise AssertionError("agentura nejde k modelu")
    assert sumar.doplnit(c, chat=chat, slozka_profilu=tmp_path) == 1
    assert c.execute("SELECT skore FROM firmy_sumar").fetchone()[0] == 1
