import importlib.util
from pathlib import Path

SKRIPT = Path(__file__).resolve().parent.parent / "scripts" / "kontrola_osobnich_udaju.py"
spec = importlib.util.spec_from_file_location("kontrola", SKRIPT)
kontrola = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kontrola)


def test_najde_vzor(tmp_path):
    vzory = tmp_path / "vzory.txt"
    vzory.write_text("# komentář\nkontrola_osobnich\n", encoding="utf-8")
    assert any(n.startswith("scripts/kontrola_osobnich_udaju.py") for n in kontrola.najdi(["scripts"], vzory))


def test_bez_vzoru_nic(tmp_path):
    assert kontrola.najdi(["scripts"], tmp_path / "neni.txt") == []


def test_testy_jsou_bez_osobnich_udaju():
    assert kontrola.najdi(["tests"]) == []
