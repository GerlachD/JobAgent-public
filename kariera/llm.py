"""Calls to the language model chosen in the settings.

Two providers, both with the OpenAI-compatible /chat/completions API:
  lokalni     any local server (Ollama, LM Studio, llama.cpp, oMLX...) at modely.lokalni_url
  openrouter  https://openrouter.ai with the user's token
The model comes from modely.skillsety[<skillset>], else modely.vychozi_model.
If modely.zamek names a lock directory, every call waits for it (a mkdir lock with a pid file),
so several programs can share one local GPU; without it calls are not serialised.
Busy means "try again on the next run": the lock or the model is busy, the provider is
rate limited or down, or the model is not configured yet (NeniNastaveno).
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path

import httpx

from kariera import nastaveni

WAIT_S = 600.0
POLL_S = 2.0
YIELD_S = 3.0
CALL_TIMEOUT_S = 600.0


class Busy(RuntimeError):
    """The lock or the model is busy, or the provider refused for now; try again later."""


class NeniNastaveno(Busy):
    """The provider, model or token is missing in the settings."""


def konfigurace(skillset: str = "") -> dict:
    """URL, model, key and lock for one skillset, from the settings."""
    m = nastaveni.nacti()["modely"]
    tajne = nastaveni.tajne()
    model = (m["skillsety"].get(skillset) or "").strip() or m["vychozi_model"].strip()
    if not model:
        raise NeniNastaveno(f"pro skillset {skillset or '(výchozí)'} není nastavený model")
    if m["poskytovatel"] == "openrouter":
        if not tajne["openrouter_token"]:
            raise NeniNastaveno("není nastavený token OpenRouteru")
        return {"poskytovatel": "openrouter", "url": m["openrouter_url"].rstrip("/"), "model": model,
                "klic": tajne["openrouter_token"], "zamek": None}
    if not m["lokalni_url"].strip():
        raise NeniNastaveno("není nastavená adresa lokálního modelu")
    return {"poskytovatel": "lokalni", "url": m["lokalni_url"].rstrip("/"), "model": model,
            "klic": tajne["lokalni_klic"], "zamek": Path(m["zamek"]) if m["zamek"].strip() else None}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _acquire(lock: Path) -> bool:
    try:
        lock.mkdir()
    except FileExistsError:
        try:
            owner = int((lock / "pid").read_text().strip())
        except (OSError, ValueError):
            return False
        if not _alive(owner):
            (lock / "pid").unlink(missing_ok=True)
            try:
                lock.rmdir()
            except OSError:
                pass
        return False
    (lock / "pid").write_text(str(os.getpid()))
    return True


def _release(lock: Path) -> None:
    try:
        if int((lock / "pid").read_text().strip()) != os.getpid():
            return
    except (OSError, ValueError):
        return
    (lock / "pid").unlink(missing_ok=True)
    try:
        lock.rmdir()
    except OSError:
        pass


@contextmanager
def admission(lock: Path, wait_s: float = WAIT_S, poll_s: float = POLL_S):
    deadline = time.monotonic() + wait_s
    while not _acquire(lock):
        if time.monotonic() >= deadline:
            raise Busy(f"model je obsazený déle než {wait_s:.0f} s")
        time.sleep(poll_s)
    try:
        yield
    finally:
        _release(lock)


def chat(prompt: str, max_tokens: int = 2000, skillset: str = "", json_mode: bool = False,
         wait_s: float = WAIT_S, client: httpx.Client | None = None) -> str:
    """One answer of the configured model, temperature 0."""
    cfg = konfigurace(skillset)
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": max_tokens}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if cfg["poskytovatel"] == "lokalni":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return _answer(body, cfg, client, wait_s)


def _headers(cfg: dict) -> dict:
    h = {"Content-Type": "application/json"}
    if cfg["klic"]:
        h["Authorization"] = f"Bearer {cfg['klic']}"
    if cfg["poskytovatel"] == "openrouter":
        h["HTTP-Referer"] = "https://github.com/jobagent"
        h["X-Title"] = "JobAgent"
    return h


def _answer(body: dict, cfg: dict, client: httpx.Client | None, wait_s: float = WAIT_S) -> str:
    zamek = admission(cfg["zamek"], wait_s=wait_s) if cfg["zamek"] else nullcontext()
    with zamek:
        http = client or httpx.Client(timeout=CALL_TIMEOUT_S)
        try:
            # httpx timeouts apply per read, not per call: a server that keeps the connection open
            # without answering would hold the lock forever. Hence a hard deadline for the whole call.
            deadline = time.monotonic() + CALL_TIMEOUT_S
            try:
                with http.stream("POST", cfg["url"] + "/chat/completions", json=body, headers=_headers(cfg)) as response:
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        raw += chunk
                        if time.monotonic() > deadline:
                            raise Busy(f"volání modelu trvalo déle než {CALL_TIMEOUT_S:.0f} s")
            except httpx.TransportError as e:
                raise Busy(f"server modelu je nedostupný: {e}") from e
            text = raw.decode("utf-8", "replace")
            if response.status_code in (400, 507) and "memory" in text.lower():
                raise Busy(f"model odmítl volání kvůli paměti ({response.status_code})")
            if response.status_code == 429 or response.status_code >= 500:
                raise Busy(f"poskytovatel modelu odpověděl {response.status_code}")
            if response.status_code in (401, 403):
                raise NeniNastaveno(f"poskytovatel modelu odmítl klíč ({response.status_code})")
            response.raise_for_status()
            choices = json.loads(text).get("choices")
            if not choices:
                raise Busy("model vrátil prázdnou odpověď")
            answer = choices[0]["message"]["content"] or ""
        finally:
            if client is None:
                http.close()
    if cfg["zamek"]:
        time.sleep(YIELD_S)
    return answer


def modely(client: httpx.Client | None = None) -> list[str]:
    """Model ids the configured provider offers (GET /models), for the settings page; [] when unavailable."""
    m = nastaveni.nacti()["modely"]
    tajne = nastaveni.tajne()
    openrouter = m["poskytovatel"] == "openrouter"
    cfg = {"poskytovatel": m["poskytovatel"], "klic": tajne["openrouter_token"] if openrouter else tajne["lokalni_klic"]}
    url = (m["openrouter_url"] if openrouter else m["lokalni_url"]).rstrip("/") + "/models"
    http = client or httpx.Client(timeout=15)
    try:
        r = http.get(url, headers=_headers(cfg))
        r.raise_for_status()
        return sorted(x["id"] for x in r.json().get("data", []) if x.get("id"))
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return []
    finally:
        if client is None:
            http.close()


def otestuj(skillset: str = "", client: httpx.Client | None = None) -> dict:
    """Short test call for the settings page: ok, model and answer or error, and time in ms."""
    start = time.monotonic()
    try:
        model = konfigurace(skillset)["model"]
        odpoved = chat("Reply with the single word: ok", max_tokens=10, skillset=skillset, wait_s=30, client=client)
        return {"ok": True, "model": model, "odpoved": odpoved.strip()[:200], "ms": int((time.monotonic() - start) * 1000)}
    except (Busy, httpx.HTTPError, ValueError) as e:
        return {"ok": False, "chyba": str(e)[:300], "ms": int((time.monotonic() - start) * 1000)}
