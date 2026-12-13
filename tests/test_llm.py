import json

import httpx
import pytest

from kariera import llm, nastaveni


def klient(zaznam, status=200, obsah="ok"):
    def handler(request):
        zaznam.append(request)
        if status != 200:
            return httpx.Response(status, text="error")
        return httpx.Response(200, json={"choices": [{"message": {"content": obsah}}]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_lokalni_model_podle_skillsetu():
    nastaveni.uloz({"modely": {"poskytovatel": "lokalni", "lokalni_url": "http://lokal:1234/v1/", "vychozi_model": "maly",
                               "skillsety": {"copywriter": "velky"}}})
    z = []
    assert llm.chat("ahoj", skillset="copywriter", client=klient(z)) == "ok"
    assert str(z[0].url) == "http://lokal:1234/v1/chat/completions"
    body = json.loads(z[0].content)
    assert body["model"] == "velky" and body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "authorization" not in z[0].headers
    llm.chat("ahoj", skillset="trideni-posty", json_mode=True, client=klient(z))
    body = json.loads(z[1].content)
    assert body["model"] == "maly" and body["response_format"] == {"type": "json_object"}


def test_openrouter_s_tokenem():
    nastaveni.uloz({"modely": {"poskytovatel": "openrouter", "vychozi_model": "anthropic/claude-x"}})
    with pytest.raises(llm.NeniNastaveno):
        llm.chat("ahoj")
    nastaveni.uloz_tajne({"openrouter_token": "sk-or-test"})
    z = []
    llm.chat("ahoj", client=klient(z))
    assert str(z[0].url) == "https://openrouter.ai/api/v1/chat/completions"
    assert z[0].headers["authorization"] == "Bearer sk-or-test" and z[0].headers["x-title"] == "JobAgent"
    assert "chat_template_kwargs" not in json.loads(z[0].content)


def test_bez_modelu_a_chyby_poskytovatele():
    with pytest.raises(llm.NeniNastaveno):
        llm.chat("ahoj")
    nastaveni.uloz({"modely": {"vychozi_model": "m"}})
    for status, chyba in ((429, llm.Busy), (503, llm.Busy), (401, llm.NeniNastaveno)):
        with pytest.raises(chyba):
            llm.chat("ahoj", client=klient([], status=status))
    assert issubclass(llm.NeniNastaveno, llm.Busy)


def test_zamek_jen_kdyz_je_nastaveny(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "YIELD_S", 0)
    zamek = tmp_path / "zamek"
    nastaveni.uloz({"modely": {"vychozi_model": "m", "zamek": str(zamek)}})
    zamek.mkdir()
    (zamek / "pid").write_text(str(__import__("os").getpid()))
    with pytest.raises(llm.Busy):
        llm.chat("ahoj", wait_s=0, client=klient([]))
    (zamek / "pid").unlink()
    zamek.rmdir()
    assert llm.chat("ahoj", client=klient([])) == "ok" and not zamek.exists()


def test_otestuj():
    assert llm.otestuj()["ok"] is False
    nastaveni.uloz({"modely": {"vychozi_model": "m"}})
    r = llm.otestuj(client=klient([]))
    assert r["ok"] is True and r["model"] == "m" and r["odpoved"] == "ok"


def test_seznam_modelu():
    nastaveni.uloz({"modely": {"lokalni_url": "http://lokal/v1"}})
    def handler(request):
        assert str(request.url) == "http://lokal/v1/models"
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})
    assert llm.modely(client=httpx.Client(transport=httpx.MockTransport(handler))) == ["a", "b"]
    assert llm.modely(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))) == []
