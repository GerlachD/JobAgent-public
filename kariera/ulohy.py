"""Queue of long jobs (portal collection, contact lookup) and the background worker of the web app.

A job is a list of commands run one after another as subprocesses; the first failing command
ends it. One job runs at a time. The worker thread also runs the periodic sync (mail, drafts,
batches) every `posta.interval_min` minutes, so the app works without cron or launchd.
"""
import json
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

SKRIPTY = Path(__file__).resolve().parent.parent / "sber"
LIMIT_S = 3 * 3600  # one command at most; the ARES lookup can take half an hour
VYSTUP = 4000  # characters of output kept per job

SCHEMA = """
CREATE TABLE IF NOT EXISTS ulohy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    druh TEXT NOT NULL,
    prikazy TEXT NOT NULL,
    stav TEXT NOT NULL DEFAULT 'ceka' CHECK (stav IN ('ceka', 'bezi', 'hotovo', 'chyba', 'zruseno')),
    vystup TEXT,
    chyba TEXT,
    vytvoreno TEXT NOT NULL DEFAULT (datetime('now')),
    zacato TEXT,
    dokonceno TEXT
);
"""
POPISY = {"sber": "Sběr inzerátů z portálů a firem z ARES", "kontakty": "Dohledání e-mailů a kontaktů firem"}


def migrate(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def skript(jmeno, *argumenty):
    """Command running one bundled collection script with this Python."""
    return [sys.executable, str(SKRIPTY / jmeno), *map(str, argumenty)]


def zaloz(conn, druh, prikazy):
    cur = conn.execute("INSERT INTO ulohy (druh, prikazy) VALUES (?, ?)", (druh, json.dumps(prikazy)))
    conn.commit()
    return cur.lastrowid


def stav(conn, uid):
    """State of a job: ceka, bezi, hotovo, chyba, zruseno; None when it does not exist."""
    r = conn.execute("SELECT stav FROM ulohy WHERE id = ?", (uid,)).fetchone() if uid else None
    return r[0] if r else None


def zrus(conn, uid):
    """Cancel a waiting job. A running one finishes its current command and is then marked cancelled."""
    n = conn.execute("UPDATE ulohy SET stav = 'zruseno', dokonceno = datetime('now') WHERE id = ? AND stav IN ('ceka', 'bezi')",
                     (uid,)).rowcount
    conn.commit()
    return {"ok": bool(n)}


def seznam(conn, limit=20):
    return [dict(r, popis=POPISY.get(r["druh"], r["druh"])) for r in conn.execute(
        "SELECT id, druh, stav, chyba, vytvoreno, zacato, dokonceno, substr(vystup, -600) AS vystup"
        " FROM ulohy ORDER BY id DESC LIMIT ?", (limit,))]


def spust_dalsi(conn, run=subprocess.run, limit_s=LIMIT_S):
    """Run the oldest waiting job to the end. Returns its id, or None when nothing waits."""
    # A job left 'bezi' by a crashed process will never finish.
    conn.execute("UPDATE ulohy SET stav = 'chyba', chyba = 'přerušeno (aplikace skončila)' WHERE stav = 'bezi'"
                 " AND zacato < datetime('now', ?)", (f"-{limit_s * 2} seconds",))
    u = conn.execute("SELECT * FROM ulohy WHERE stav = 'ceka' ORDER BY id LIMIT 1").fetchone()
    if not u or conn.execute("UPDATE ulohy SET stav = 'bezi', zacato = datetime('now') WHERE id = ? AND stav = 'ceka'",
                             (u["id"],)).rowcount == 0:
        conn.commit()
        return None
    conn.commit()
    vystup, chyba = "", None
    for prikaz in json.loads(u["prikazy"]):
        try:
            r = run(prikaz, capture_output=True, text=True, timeout=limit_s)
        except subprocess.TimeoutExpired:
            chyba = f"překročen limit {limit_s // 60} min: {Path(prikaz[1]).name if len(prikaz) > 1 else prikaz[0]}"
            break
        except OSError as e:
            chyba = str(e)
            break
        vystup += (r.stdout or "") + (r.stderr or "")
        if r.returncode != 0:
            chyba = f"{Path(prikaz[1]).name if len(prikaz) > 1 else prikaz[0]} skončil kódem {r.returncode}"
            break
        if stav(conn, u["id"]) == "zruseno":
            break
    conn.execute("UPDATE ulohy SET stav = CASE WHEN stav = 'zruseno' THEN stav WHEN ? IS NULL THEN 'hotovo' ELSE 'chyba' END,"
                 " chyba = ?, vystup = ?, dokonceno = datetime('now') WHERE id = ?", (chyba, chyba, vystup[-VYSTUP:], u["id"]))
    conn.commit()
    return u["id"]


class Pracovnik(threading.Thread):
    """Background thread: runs queued jobs, `kazdy_krok(conn)` and, every `interval_s()` seconds, `sync(conn)`."""

    def __init__(self, db_path, sync, interval_s, krok_s=5, kazdy_krok=None):
        super().__init__(daemon=True, name="jobagent-pracovnik")
        self.db_path, self.sync, self.interval_s, self.krok_s = db_path, sync, interval_s, krok_s
        self.kazdy_krok = kazdy_krok  # cheap work for every step, e.g. one waiting draft
        self.konec = threading.Event()
        self.posledni_sync = float("-inf")  # první sync hned, i krátce po startu systému
        self.posledni_chyba = None

    def krok(self, conn):
        spust_dalsi(conn)
        if self.kazdy_krok:
            self.kazdy_krok(conn)
        if time.monotonic() - self.posledni_sync >= self.interval_s():
            self.posledni_sync = time.monotonic()
            self.sync(conn)

    def run(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        while not self.konec.is_set():
            try:
                self.krok(conn)
                self.posledni_chyba = None
            except Exception as e:  # noqa: BLE001 - the worker must survive one bad sync
                self.posledni_chyba = f"{type(e).__name__}: {e}"[:300]
            self.konec.wait(self.krok_s)
        conn.close()
