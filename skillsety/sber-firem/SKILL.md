---
name: sber-firem
description: Najde inzeráty na kariérních portálech a firmy v rejstříku ARES podle parametrů hledání.
---

# Sběr firem

Nevolá model: jsou to skripty `sber/portaly.py` a `sber/firmy.py`,
které aplikace spustí jako úlohu ve frontě (záložka Sběr → Spustit sběr).

**Vstupy:** Nastavení → Hledání, které aplikace zapíše do `hledani.json` ve složce dávky:
- `klicova_slova`: co hledat na portálech s vyhledáváním (jobs.cz, prace.cz, Profesia, LinkedIn, Jobstack);
- `portaly`: které portály projít (prázdné = všechny);
- `pozice_ano`, `pozice_ne`: kořeny slov, podle kterých se pozice berou nebo vyřazují;
- `lokality`: kde má práce být (práce na dálku projde vždy);
- `obory`: kódy CZ-NACE pro firmy z ARES, které teď nic neinzerují.

Prázdný seznam znamená výchozí hodnoty skriptů: analytické, projektové, produktové a AI pozice v Praze.

**Výstup:** `inzeraty.jsonl` (čisté a sloučené inzeráty), `vyrazene.jsonl` s důvodem, `cisteni.json`
se souhrnem a `kandidati.jsonl` (firmy s IČO, oborem a velikostí z ARES). Dávka je pak načte do evidence.

**Pravidla:** portál, který neodpoví nebo změnil stránku, se přeskočí. Personální agentury, stáže a
pozice mimo lokalitu vyřadí čištění (`sber/cisteni.py`). Nic se nikam neposílá.

**Omezení:** portály s vyhledáváním zatím hledají v Praze; `lokality` filtruje výsledky, adresu hledání
nemění.
