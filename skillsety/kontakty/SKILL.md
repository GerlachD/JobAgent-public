---
name: kontakty
description: Dohledá firmám nad prahem shody e-mail, kontaktní osobu a odkaz na formulář.
---

# Kontakty

Nevolá model: skript `sber/kontakty.py` spustí dávka
jako úlohu ve frontě, když firmy nad prahem shody nemají e-mail.

**Vstupy:** `vybrane.json` ve složce dávky (IČO, název, web a adresy inzerátů každé firmy).

**Postup:** inzeráty (kontaktní osoba, odkaz na reakci, e-maily v textu), pak web firmy (zadaný, z profilu
firmy na portálu, nebo z vyhledávání) a na něm stránky kontaktů, kariéry a o nás.

**Výstup:** `kontakty.json`. Aplikace vybere jednu adresu: přednost má HR a kariéra, pak osobní adresy,
nikdy adresy portálů, GDPR a podatelny, a jen z domény, která k firmě sedí. Texty webu a inzerátů uloží
pro sumář firmy a copywritera.
