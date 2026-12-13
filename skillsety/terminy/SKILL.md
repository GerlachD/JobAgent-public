---
name: terminy
description: Převede pozvánky z pošty na termíny v kalendáři a zadání úkolů na úkoly s termínem.
---

# Termíny

Nevolá model, pokud nejde o rozbor zadání (ten dělá skillset `rozbor-zadani`).

**Kdy běží:** při synchronizaci pošty u zpráv s pozvánkou nebo zadáním.

**Vstupy:** pozvánky iCalendar v mailech (i s názvy pásem Windows z Outlooku a Teams),
termín potvrzený v textu zprávy, termín z rozboru zadání.

**Výstup:** termíny v záložce Kalendář a soubor `.ics` ke stažení. Časy jsou v pásmu Europe/Prague.
