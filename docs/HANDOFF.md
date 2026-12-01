# Předání

**Relace:** 2026-11-23 (ověřený pondělní e-mail, M6 přehled, doplněná historie Fab/CGTrader, M7 write-up,
průzkum wishlistů, M5c ruční zdroje a měsíční shrnutí)

> **2026-12-01 – M8, M8b a M9 hotové (napsáno, testy prošly; M9 čeká na ověření Vítkem na skutečných datech: `api`, `/docs`, 3 dotazy proti přehledu). Bod 6 M8b (`cli.py`) odložen.** Review udělal Claude mimo
> Claude Code (Vítkova kontrola repa). Spec není potřeba, jsou to úpravy bez nové funkce; testy musí dál projít
> (404) a čísla MCP se nesmí změnit. Každý bod zvlášť commit `M8b: …`.

## Zadání M9: REST API (po M8b)

**Spec `docs/spec/M9-rest-api.md` je schválená Vítkem 2026-12-01.** Rozhodnutí:

1. **FastAPI** – ano. Verzi a verzi OpenAPI (3.0/3.1), kterou generuje, ověřit v dokumentaci před prvním řádkem.
2. **Zápis vyloučení prodeje** – ano: `PUT`/`DELETE /v1/sales/{marketplace}/{external_id}/exclusion`,
   idempotentní, ETag + `If-Match` (bez něj 428, starý ETag 412). Stejná logika jako příkaz `exclude`, ne
   druhá kopie.
3. **Ukázka deprecace** – ano: jeden starý alias s hlavičkami `Deprecation` (RFC 9745), `Sunset` (RFC 8594) a
   `Link: rel="deprecation"`, ve specifikaci `deprecated: true`, záznam v `docs/api/CHANGELOG.md`.

Postup: spec → testy → kód podle „Pořadí prací“ ve spec, malé commity `M9: …`. Kontext: ukázka návrhu API pro
pozice typu API / integrační architekt. Časté slabiny API (časy bez posunu, peníze jako float, žádná idempotence
u zápisu, PUT bez If-Match, žádná pravidla verzování) má M9 vyřešit vědomě a v `docs/api/README.md` vysvětlit
proč. **Repo je veřejné: žádnou konkrétní firmu ani její API v něm nejmenovat**, psát obecně.

## Zadání M8b: úpravy po review (2026-12-01)

1. **Ukázka MCP v README** (nejdůležitější, kvůli přihláškám). Na demo datech (`mcp --demo` v
   `.mcp.json`, nebo dočasná kopie konfigurace) zaznamenat v Claude Code jeden dotaz → volání nástroje → odpověď
   (2 screenshoty nebo GIF do 20 s) do `docs/img/` a vložit do sekce „Ask Claude about the sales (MCP)“.
   Jen vymyšlená data, žádný skutečný výstup. Nahrávání obrazovky dělá Vítek, ty připravíš dotaz a místo v README.
2. **První odstavec README zpřesnit:** „Every morning at 8:00 it pulls sales from all four“ neplatí – Fab a
   CGTrader nahrává Vítek ručně. Napsat přesně (dva zdroje stahuje sám, dva ruční hlídá).
3. **Žádné cizí soukromé funkce v `mcp_server.py`.** Teď volá `dashboard._product_names` (importuje modul
   dashboardu kvůli funkci, která patří do katalogu), `overview._month_start` a `daily._local`. Přesunout /
   zveřejnit: `catalog.product_names(path)`, `overview.month_start(day, back)`, `daily.local(dt)`; dashboard a
   ostatní moduly přepnout na nové názvy. Chování beze změny.
4. **Měření doby běhu nástrojů:** `timed()` loguje na INFO, ale server běží s `log_level="WARNING"`, takže se
   nic nezapíše a slib ze spec M8 („logy s dobou běhu“) neplatí. Buď logger `sales_tracker.mcp` nastavit tak,
   aby INFO do stderr šlo (ověřit, že stdout zůstane čistý – test se samostatným procesem to hlídá), nebo
   `timed()` odstranit a opravit spec. Doporučení: zapnout, je to podklad pro otázku „jak byste to monitorovali“.
5. **Společné parametry nástrojů:** `period`, `date_from`, `date_to`, `marketplaces` se opakují ve třech
   nástrojích. Sdílené `Annotated` aliasy (jeden popis na jednom místě). Ověřit, že schéma v `list_tools` je
   stejné jako předtím (test).
6. (Nízká priorita, jen když zbude čas) `cli.py` má ~600 řádků – rozdělit po příkazech, beze změny chování.

Mimo M8b (jen poznámka do spec M8, sekce „Co M8 nedělá“): každé volání načte všechny řádky do paměti; pro
víc dat by se agregovalo v SQL. Vzdálený přístup = HTTP transport + OAuth + oprávnění po nástrojích.

## Kde jsme

- **M1–M6 hotové, M5c hotové** (podrobně `docs/PROGRESS.md`). Zdroje:
  - Gumroad: API.
  - Cosmos: agent v prohlížeči, záložně ruční kopie. Data za celý rok.
  - Fab: CSV report (od začátku roku) v `data/private/fab/`, nahrává Vítek ručně.
  - CGTrader: měsíční CSV reporty z e-mailu v `data/private/cgtrader/`; report „Item downloads“ se přeskočí.
    API čeká na schválení.
- **Denní agent:** Plánovač úloh `marketplace-sales-tracker`, denně 8:00, zmeškaný běh doběhne po probuzení
  (ověřeno ostře 23. 11.). Ranní e-mail přes Resend každý den:
  - nové prodeje, refundy, měsíc v USD/EUR i Kč (ČNB), stav zdrojů;
  - **nově (M5c):** u Fabu „ok – data do …“, varování po 7 dnech i v předmětu; u CGTraderu „ok – reporty do …“,
    varování po 10. dni bez reportu za minulý měsíc (jen v sekci; měsíc bez prodeje taky varuje);
  - **nově (M5c):** první e-mail měsíce má sekci „Minulý měsíc“ (jen čísla, žádný Claude), stav
    `monthly_sent_for` v `agent_state.json`;
  - v pondělí „Minulý týden“ s komentářem Claude přes zástupné značky a kontrolu (beze změn).
- **Přehled (M6):** `uv run python -m sales_tracker dashboard` (Streamlit, jen 127.0.0.1, headless, prohlížeč
  otevře sám). Data se drží 10 min, tlačítko „Načíst znovu“. Demo: `... demo --dashboard`. Výpočty `overview.py`
  sdílí i měsíční sekce e-mailu.
- **Portfolio:** README (s přehledem a screenshotem), `docs/writeup.md` o kontrole čísel v komentáři Claude.
- Testy **376 passed**, ruff čistý (2026-11-23).

## Co udělat dál

1. **Zkontrolovat zítřejší e-mail (24. 11.)**: řádky Fab/CGTrader ve stavu zdrojů.
2. **1. 12. zkontrolovat měsíční sekci** za listopad. Do 10. 12. stáhnout CGTrader report za listopad, jinak přijde
   varování (11. 12.). Fab report obnovovat aspoň jednou týdně.
3. **CGTrader API**, až ho schválí: spec a stahování. Nahradí ruční reporty i odhad „chybí report“.
4. Možné dál (nic zadáno): záloha databáze, další sekce e-mailu. Wishlisty a video jsou odložené (Vítek).

## Otevřené otázky / neověřeno

- E-mail při vypršeném přihlášení do Cosmosu a doběhnutí po úplném vypnutí PC (po spánku ověřeno).
- Cosmos: formát refundu neznámý, nevíme, jak dlouho vydrží přihlášení.
- README a write-up: Vítek je má přečíst a potvrdit.

## Pozor

- HTTPS jen přes úložiště certifikátů Windows: Python `ssl.create_default_context()`, git `schannel`,
  `uv add --system-certs`.
- **Do repa nikdy skutečné hodnoty**, ani v „příkladech“ ve spec: částky, ID, slugy, názvy produktů, časy ani počty.
  Ukázky vymýšlet od nuly. Před commitem grep diffu. Klasifikátor commit s únikem zastaví.
- Testy nikdy nesahají na `data/private/`, síť, prohlížeč ani skutečné API.
- Ostré volání Claude stojí peníze, jen s vědomím Vítka (`run daily --dry-run --with-claude`).
- Streamlit vždy `--server.headless true` (jinak první běh čeká na e-mail na stdin).
- Kurz ČNB na dnešek se neukládá do mezipaměti.
- Mazání souborů mimo repo a přepis historie dělá Vítek.
- V Git Bash není `python`, spouštět přes `uv run python`.

## Úklid u Vítka

- Smazat zálohu repa před přepisem (scratchpad `backup-before-rewrite.git`) a `data/private/history-replacements.txt`.
- Ve Stažených smazat kopie reportů: `sales_report*.csv`, `cg_trader_12monthsback.csv`, `item_downloads_report.csv`
  a Fab CSV (originály jsou v `data/private/`).

## Jak pracovat

- `/navazani` na začátku, `/predani` na konci.
