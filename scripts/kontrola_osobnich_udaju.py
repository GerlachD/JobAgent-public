"""Najde v souborech repozitáře osobní údaje autora (jméno, e-mail, telefon...).

Vzory jsou v souboru mimo git (výchozí data/osobni_vzory.txt, jeden regulární výraz na řádek,
# komentář), aby se samy nedostaly do veřejného repozitáře. Bez souboru vzorů kontrola nic nehledá.
Použití: python3 scripts/kontrola_osobnich_udaju.py [cesta ...]   (výchozí: celé repo)
Návratový kód 1, když něco najde.
"""
import re
import subprocess
import sys
from pathlib import Path

KOREN = Path(__file__).resolve().parent.parent
VZORY = KOREN / "data" / "osobni_vzory.txt"


def vzory(soubor=VZORY):
    if not Path(soubor).exists():
        return []
    radky = Path(soubor).read_text(encoding="utf-8").splitlines()
    return [re.compile(r, re.I) for r in (x.strip() for x in radky) if r and not r.startswith("#")]


def soubory(cesty=()):
    r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", *cesty],
                       cwd=KOREN, capture_output=True, text=True, check=True)
    return [KOREN / p for p in r.stdout.splitlines() if p]


def najdi(cesty=(), soubor_vzoru=VZORY):
    nalezy = []
    seznam = vzory(soubor_vzoru)
    for f in soubory(cesty):
        if not seznam or not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for i, radek in enumerate(text.splitlines(), 1):
            if any(v.search(radek) for v in seznam):
                nalezy.append(f"{f.relative_to(KOREN)}:{i}")
    return nalezy


if __name__ == "__main__":
    n = najdi(sys.argv[1:])
    print("\n".join(n) or "bez nálezů")
    sys.exit(1 if n else 0)
