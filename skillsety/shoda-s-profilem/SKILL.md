---
name: shoda-s-profilem
description: Ohodnotí, jak dobře se uchazeč hodí do firem z nového sběru (shoda 0 až 100 %).
model: shoda-s-profilem
---

# Shoda s profilem

**Kdy běží:** v dávce po sběru firem, krok `hodnoceni`, po deseti firmách na jedno volání modelu.

**Vstupy:** profil uchazeče (`Profil a CV`: profil a text životopisu, nejvýš 3 500 znaků) a seznam firem
s obory, velikostí a inzerovanými pozicemi.

**Výstup:** jeden řádek `IČO: číslo` na firmu. Firmy nad prahem shody (Nastavení → Hledání) dostanou
návrh prvního oslovení.

**Pravidla:** hodnotí se jen podle zadaných údajů; když je model obsazený nebo nenastavený, dávka počká
na další synchronizaci.

## Prompt
Jsi kariérní poradce. Ohodnoť, jak dobře se uchazeč hodí do každé z firem níže, podle jejích
otevřených pozic, oboru a velikosti. Shoda je 0 až 100: 90+ výborná, 75 dobrá, 50 hraniční, pod 30 mimo obor.

Profil uchazeče:
{profil}

Firmy:
{firmy}

Odpověz jen řádky ve tvaru „IČO: číslo“, jeden řádek na firmu, nic dalšího.
