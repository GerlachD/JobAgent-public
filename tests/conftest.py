import pytest

from kariera import klasifikace, llm, nastaveni


@pytest.fixture(autouse=True)
def bez_modelu(monkeypatch):
    """Testy nesmí volat skutečný model: model je „obsazený“, klasifikace spadne na klíčová slova."""
    def obsazeny(prompt):
        raise llm.Busy("v testech model neběží")
    monkeypatch.setattr(klasifikace, "_chat", obsazeny)


@pytest.fixture(autouse=True)
def nastaveni_testu(tmp_path, monkeypatch):
    """Every test gets its own data folder with a sample identity."""
    monkeypatch.setenv("JOBAGENT_DATA", str(tmp_path / "jobagent-data"))
    nastaveni.uloz({"ja": {"jmeno": "Jana Novakova", "email": "jana@example.com", "test_email": "tester@example.com"},
                    "posta": {"himalaya_ucet": "test"}})
