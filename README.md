# JobAgent

JobAgent je osobní CRM pro hledání práce, které běží u vás na počítači. Najde inzeráty a firmy, ohodnotí,
jak sedí k vašemu profilu, a dohledá kontakty. Napíše návrhy motivačních mailů a follow-upů, které před
odesláním zkontrolujete. Hlídá odpovědi ve vaší poště a zapíše termíny pohovorů do kalendáře.

Všechno běží lokálně: databáze SQLite, nastavení a hesla jsou ve složce dat na vašem disku. Texty píše
jazykový model podle vaší volby. Buď lokální model s rozhraním kompatibilním s OpenAI (Ollama, LM Studio,
oMLX, vLLM, …), nebo [OpenRouter](https://openrouter.ai) s vaším tokenem.

![Přehled: leady podle stavu, nejbližší pohovory a follow-upy](docs/screenshots/prehled.png)

## Co umí

- **Sběr:** inzeráty z jobs.cz, prace.cz, Profesia, LinkedIn (veřejné výsledky) a Jobstack.it a firmy
  z registru ARES podle klíčových slov, pozic a oborů z nastavení. Pak čištění, hodnocení shody
  s profilem 0–100 % a dohledání e-mailů z webů firem.
- **Návrhy mailů:** první oslovení, follow-up, rozloučení a odpověď na mail firmy. Mail se nikdy
  neodešle sám, každý návrh schvalujete v záložce Návrhy.
- **Pravidlo tří mailů:** když firma neodpoví, aplikace po nastaveném počtu dní připraví follow-up
  a pak rozloučení.
- **Pošta přes IMAP/SMTP:** třídění příchozích mailů (pozvánka, odmítnutí, zadání úkolu, …),
  rozbor zadání case study z příloh (PDF, DOCX, ODT, PPTX, RTF, HTML) a termíny pohovorů.
- **Skillsety:** každá role (copywriter, shoda s profilem, třídění pošty, …) má vlastní prompt
  v `skillsety/<jméno>/SKILL.md` a v nastavení si pro ni vyberete model.
- **Upozornění** v aplikaci, volitelně i na Telegram.

Aplikace je zatím česky a portály jsou české a slovenské. Vyhledávání na portálech a v ARES zatím
míří na Prahu; nastavené lokality jen filtrují výsledky.

## Jak to funguje

Hledání práce prochází čtyřmi kroky. Model pracuje jen tam, kde je v grafu uvedený skillset,
ostatní kroky dělají skripty bez modelu. Žádný mail neodejde bez vašeho schválení.

```mermaid
flowchart TD
    subgraph sber["1. Sběr (tlačítko Spustit sběr)"]
        P["Portály a ARES<br/>sber/portaly.py, sber/firmy.py"] --> C["Čištění podle Nastavení → Hledání<br/>sber/cisteni.py"]
        C --> S["Shoda s profilem 0–100 %<br/>skillset shoda-s-profilem"]
        S -->|nad prahem shody| K["Dohledání e-mailů z webů firem<br/>sber/kontakty.py"]
    end
    subgraph navrhy["2. Návrhy"]
        K --> W["Návrh prvního oslovení<br/>skillset copywriter"]
        W --> R{"Vaše revize<br/>záložka Návrhy"}
        R -->|úprava nebo přegenerování| W
        R -->|Poslat test| T["Vaše testovací adresa"]
        R -->|Odeslat| O["SMTP → firma, CV v příloze"]
    end
    subgraph posta["3. Pošta (na pozadí, každých N minut)"]
        I["IMAP: nové maily"] --> Tr["Třídění: pozvánka, odmítnutí, zadání, …<br/>skillset trideni-posty"]
        Tr --> St["Stav leadu a termíny v kalendáři"]
        Tr --> Z["Rozbor zadání case study<br/>skillset rozbor-zadani"]
        Tr -->|odpověď firmy| W
    end
    subgraph sekvence["4. Pravidlo tří mailů"]
        O --> F["Bez odpovědi po N dnech: follow-up,<br/>pak rozloučení (copywriter)"]
        F --> R
    end
```

Celá aplikace je jeden proces: webový server a pracovník na pozadí nad jednou databází SQLite.

```mermaid
flowchart LR
    B["Prohlížeč<br/>127.0.0.1:8814"] -->|token| W["kariera-web<br/>FastAPI"]
    W --- D[("Složka dat<br/>kariera.db, profil, CV,<br/>nastaveni.json, tajne.json")]
    W --- Q["Pracovník na pozadí<br/>fronta úloh, pošta, návrhy"]
    Q -->|skripty sber/| N["Portály, ARES, weby firem"]
    Q -->|IMAP / SMTP| M["Vaše schránka"]
    W & Q -->|OpenAI-kompatibilní API| L["Lokální model<br/>nebo OpenRouter"]
    Q -.->|volitelně| TG["Telegram"]
```

## Ukázka

Screenshoty jsou z ukázkových dat (`scripts/ukazkova_data.py`), všechny firmy a lidé jsou smyšlení.

| | |
|---|---|
| ![Návrhy k revizi seřazené podle shody](docs/screenshots/navrhy.png) | ![Úprava návrhu mailu před odesláním](docs/screenshots/navrh-editor.png) |
| **Návrhy:** mail čeká na vaši revizi, seřazeno podle shody s profilem. | **Úprava návrhu:** text, přegenerování s pokynem, test a odeslání. |
| ![Firmy s hodnocením shody](docs/screenshots/firmy.png) | ![Detail firmy](docs/screenshots/firma-detail.png) |
| **Firmy:** stav oslovení, inzeráty a kontakty. | **Detail firmy:** poznámky, leady, pozice a termíny. |
| ![Kalendář pohovorů a úkolů](docs/screenshots/kalendar.png) | ![Sběr, fronta úloh a skillsety](docs/screenshots/sber.png) |
| **Kalendář:** pohovory, úkoly a follow-upy, export do kalendáře. | **Sběr a úlohy:** dávka po sběru, fronta úloh, skillsety a jejich modely. |

![Nastavení modelu: lokální model nebo OpenRouter, model pro každý skillset](docs/screenshots/nastaveni-modely.png)

Ukázková data si můžete pustit sami, do samostatné složky:

```bash
JOBAGENT_DATA=/tmp/jobagent-ukazka uv run python scripts/ukazkova_data.py
JOBAGENT_DATA=/tmp/jobagent-ukazka uv run kariera-web
```

## Instalace

Potřebujete Python 3.13 a [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/<uživatel>/JobAgent-public.git jobagent
cd jobagent
uv sync
uv run kariera init
```

`kariera init` založí složku `data/` s databází, přístupovým tokenem a ukázkovým profilem.
Existující soubory nepřepisuje. Složku dat jde přesunout proměnnou `JOBAGENT_DATA`.

## Spuštění

```bash
uv run kariera-web
```

Aplikace běží na <http://127.0.0.1:8814>. Pro přihlášení zadejte token, který vypíše:

```bash
uv run kariera token
```

Adresu a port mění proměnné `JOBAGENT_HOST` a `JOBAGENT_PORT`, token jde zadat i přes `JOBAGENT_TOKEN`.
Webová aplikace sama na pozadí stahuje poštu, píše čekající návrhy a spouští úlohy sběru.
Bez webu to dělá `uv run kariera sync`, například z cronu.

## První nastavení

V aplikaci otevřete **Nastavení**:

1. **Já:** jméno, e-mail, podpis, forma spolupráce (HPP, IČO) a adresa pro zkušební odeslání.
2. **Modely:** poskytovatel (lokální nebo OpenRouter), adresa a klíč nebo token, výchozí model
   a případně jiný model pro jednotlivé skillsety. Tlačítko Otestovat model ověří spojení.
3. **Pošta:** IMAP a SMTP server, uživatel a heslo (u Gmailu, Seznamu a dalších heslo pro aplikace).
   Tlačítko Otestovat připojení se přihlásí, nic neodešle.
4. **Hledání:** klíčová slova, lokality, portály, žádané a nechtěné pozice, vyloučené firmy, obory
   pro ARES a práh shody. Prázdné seznamy znamenají výchozí hodnoty skriptů v `sber/`.
5. **Oslovení:** jazyk mailů, rozestup follow-upů a vaše pravidla stylu.
6. **Upozornění:** jen v aplikaci, nebo i Telegram (token bota a chat id).

Pak v záložce **Profil a CV** přepište ukázkový profil a nahrajte životopis v PDF. Profil čte copywriter
i hodnocení shody, takže na něm nejvíc záleží kvalita návrhů.

Sběr spustíte tlačítkem v horní liště nebo v záložce **Sběr a úlohy**.

## Vlastní prompty

Výchozí prompty jsou v `skillsety/`. Když chcete prompt upravit, zkopírujte `SKILL.md` do složky dat
(`data/skillsety/<jméno>/SKILL.md`) a upravte kopii. Aplikace ji použije místo výchozí a aktualizace
repozitáře ji nepřepíše.

## Docker

```bash
docker build -t jobagent .
docker run -d -p 127.0.0.1:8814:8814 -v jobagent-data:/data --name jobagent jobagent
docker exec jobagent uv run kariera token
```

Lokální model běžící na hostiteli je z kontejneru na adrese `http://host.docker.internal:<port>/v1`.
Na Linuxu k tomu přidejte `--add-host=host.docker.internal:host-gateway`.

## Data a soukromí

- Složka dat (`data/` nebo `$JOBAGENT_DATA`) obsahuje databázi, profil, životopis, nastavení
  (`nastaveni.json`) a hesla a tokeny (`tajne.json`, práva 600). Do gitu nepatří, `.gitignore` ji vynechává.
- API aplikace hesla a tokeny nikdy nevrací, v nastavení je jde jen přepsat.
- S OpenRouterem odchází text profilu, inzerátů a mailů k vybranému poskytovateli modelu.
  S lokálním modelem neodchází nic.

## Vývoj

```bash
uv run pytest -q
```


## Licence

[MIT](LICENSE).
