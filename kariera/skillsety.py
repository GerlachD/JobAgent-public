"""Skillsets: the roles the app plays (collect, score, write, sort mail...), as editable SKILL.md files.

Each skillset is skillsety/<name>/SKILL.md: front matter (name, description, model), the role, its
inputs, output and rules, and for the ones that call a model a final "## Prompt" section with the
exact template the app fills in (str.format placeholders in braces). A copy in
<data>/skillsety/<name>/SKILL.md overrides the bundled one, so prompts can be tuned without code.
"""
from pathlib import Path

from kariera import nastaveni

VESTAVENE = Path(__file__).resolve().parent.parent / "skillsety"
ZNACKA = "\n## Prompt\n"


def soubor(jmeno):
    vlastni = nastaveni.slozka() / "skillsety" / jmeno / "SKILL.md"
    return vlastni if vlastni.is_file() else VESTAVENE / jmeno / "SKILL.md"


def nacti(jmeno):
    """(front matter as a dict, body text) of one skillset."""
    text = soubor(jmeno).read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}, text
    hlava, _, telo = text[4:].partition("\n---\n")
    meta = {}
    for radek in hlava.splitlines():
        k, _, v = radek.partition(":")
        if v.strip():
            meta[k.strip()] = v.strip()
    return meta, telo


def prompt(jmeno):
    """The prompt template: everything after the "## Prompt" heading."""
    _, telo = nacti(jmeno)
    i = telo.find(ZNACKA)
    if i < 0:
        raise ValueError(f"skillset {jmeno} has no '## Prompt' section")
    return telo[i + len(ZNACKA):].strip("\n")


def seznam():
    """All bundled skillsets: description, model key, the model it uses now and whether the user overrides it."""
    modely = nastaveni.nacti()["modely"]
    vysledek = []
    for d in sorted(p for p in VESTAVENE.iterdir() if (p / "SKILL.md").is_file()):
        meta, _ = nacti(d.name)
        klic = meta.get("model", "")
        vysledek.append({"jmeno": d.name, "popis": meta.get("description", ""), "model": klic,
                         "pouziva": (modely["skillsety"].get(klic) or modely["vychozi_model"]).strip() if klic else "",
                         "vlastni": soubor(d.name) != d / "SKILL.md"})
    return vysledek
