# Postup

## Hotovo

- 2026-11-20 – M0: kostra repa, pravidla, plán, přehled zdrojů, návrh specifikace M1.
- 2026-11-20 – M1: Gumroad → SQLite. Napsáno, testy prošly (64), **ověřeno na skutečném prodeji** (zkušební nákup
  Vítka přes slevový kód): staženo 1, druhý běh 0 nových, `net` sedí se vzorcem poplatků.
  Na skutečných datech neověřeno: refund, stránkování (>100 prodejů).
- 2026-11-20 – M2: katalog produktů + párování (`catalog check`, `catalog match`, párování po `sync`). Napsáno,
  testy prošly (111), ověřeno na skutečných datech: Vítkův `data/private/katalog.yaml` (5 produktů vč. bundle) je
  bez chyb, jediný skutečný prodej (Gumroad) spárován. Názvy listingů Fab/Cosmos/CGTrader jsou od Vítka a neověřené,
  ukáže je `catalog check` po importu v M3/M4.
- 2026-11-21 – M3: import denního CSV reportu z Fabu (`import fab [soubor]`, bez cesty všechna CSV z
  `data/private/fab/`). Napsáno, testy prošly (157), **ověřeno na skutečném reportu** (1. 10. – 20. 11. 2026):
  součty `Net Sales` / `Net Units` sedí s CSV, druhý import 0 nových, všechny řádky spárovány s katalogem.
  Do modelu přibylo `quantity`.

- 2026-11-21/22 – M4a Cosmos: **agent v prohlížeči** `sync cosmos` (Playwright, vlastní profil, headless, zachytí
  JSON z API stránky). Testy prošly, **ověřeno na skutečném účtu**: všechny transakce, tržba i payout sedí na cent,
  druhý běh 0 nových (zastaví na 1. stránce). **Ruční kopie** `import cosmos` (záložní cesta), ověřeno na skutečném
  vzorku: transakce stejné jako z API (čas na minutu, částky na cent), jen odhad dělení u transakce se dvěma produkty
  ±2 ¢ (součet přesný); data z agenta nepřepíše.
- 2026-11-22 – M4b CGTrader: `import cgtrader` (CSV report z e-mailu, bez kupujícího a země; report stažení se
  přeskočí). **Ověřeno na skutečném reportu**: částky sedí s CSV, druhý import 0 nových, spárováno.
- 2026-11-22 – M5 denní agent: `run daily` (všechny zdroje, každý krok zvlášť, log v `data/private/logs/`), úloha
  v Plánovači (`scripts/install_task.ps1`, denně 8:00, zmeškaný běh po zapnutí PC). **Ranní souhrn e-mailem přes
  Resend každý den** (nové prodeje, refundy, měsíc, stav zdrojů). **Ověřeno:** e-mail dorazil do Vítkovy schránky,
  běh přes Plánovač bez okna konzole. Notifikace Windows (první verze) nepřišla, nahrazena e-mailem.
- 2026-11-22 – M5b (spec `docs/spec/M5b-tyden-meny-demo.md`): **týdenní shrnutí** v pondělním e-mailu (čísla od kódu,
  komentář Claude jen se zástupnými značkami, deterministická kontrola + eval v `tests/test_weekly.py`), **částky v Kč** kurzem ČNB ke dni
  prodeje, `exclude` pro zkušební prodeje, `demo` na vymyšlených datech, **CI** (GitHub Actions, Windows + Linux),
  README pro čtenáře. Testy prošly (339). Po nezávislé kontrole 2026-11-22 kontrola předělána na zástupné
  značky (dřív propouštěla přehozená čísla a vymyšlený směr), demo a souhrn vyčištěny (viz AI_CHYBY). **Ověřeno:** Kč sedí s ručním přepočtem; komentář Claude ze skutečného API
  (`--dry-run --with-claude`) prošel kontrolou napoprvé, i ve verzi se značkami. **Eval na skutečném modelu**
  (`scripts/eval_commentary.py`, 20 běhů na demo týdnu): 20× napoprvé, 0× po opakování, 0× vzdáno. Slabina je obsah:
  komentář opakoval skoro všechna čísla a špatná shoda („se prodalo 4 kusy“). Prompt v2 (vybrat 1–2 věci, neopakovat
  přehled, pozor na shodu): 20× napoprvé, značek s čísly 12,8 → 0,9, riziko shody 17 → 0 z 20 (`docs/eval/`).
- 2026-11-23 – M6 přehled (spec `docs/spec/M6-prehled.md`): `dashboard` (Streamlit, jen 127.0.0.1, bez statistik),
  čísla za tento / minulý měsíc / letos, graf po měsících podle marketplace, produkty napříč platformami, posledních
  20 prodejů, stav zdrojů, filtry období a marketplace; USD/EUR i Kč. Výpočty v `overview.py`, `demo --dashboard`,
  screenshot v README. Testy prošly (361). **Ověřeno na skutečných datech:** součty tohoto měsíce po marketplacech
  (kusy, měna, Kč) shodné s ranním e-mailem, kurzy ČNB pro starší dny doplněny bez chyby, stránka se vykreslí.
  Vítek přehled zkontroloval v prohlížeči (funguje). Doplněna historie: Fab report od začátku roku (součty sedí
  s CSV), CGTrader po měsících z reportů v e-mailu (report „Item downloads“ je jen stažení, import ho přeskočí).
- 2026-11-23 – M5c (spec `docs/spec/M5c-rucni-zdroje-mesic.md`): ranní e-mail ukazuje, do kdy sahají ruční reporty
  (Fab podle názvu souboru, varování po 7 dnech i v předmětu; CGTrader podle měsíců v reportech, varování po 10. dni
  bez reportu za minulý měsíc) a první e-mail měsíce má sekci „Minulý měsíc“ (jen čísla, stejné výpočty jako
  přehled). Testy prošly (376). Ověřeno na skutečných datech bez odeslání; ostrý e-mail s měsíční sekcí 1. 12.
- 2026-11-23 – M7 write-up `docs/writeup.md` (kontrola čísel v komentáři Claude), odkaz z README. Průzkum wishlistů
  v `ZDROJE.md`: prodejce je nikde nevidí přes API ani export, odloženo (rozhodnutí Vítka).

- 2026-12-01 – M4c Fab automaticky (spec `docs/spec/M4c-fab-agent.md`): portál prodejce má JSON se stejnými daty
  jako CSV, ale **spike neprošel**: v okně ovládaném agentem se kontrola Cloudflare při přihlášení zacyklila.
  Neobcházíme, Fab zůstává na ručním CSV s připomínkou v e-mailu.

- 2026-12-01 – M8 MCP server (spec `docs/spec/M8-mcp-server.md`): `mcp` (SDK 2.3, stdio, jen čtení), nástroje
  `sales_summary`, `product_breakdown`, `monthly_trend`, `list_sales`, `source_status` a prompt `weekly_review`
  nad `overview.py`; Kč jen z cache kurzů, sloupec `raw` se nečte. Testy prošly (403 celkem). Připojení do
  Claude Code přes `.mcp.json` ověřil Vítek. **Ověřeno na skutečných datech:** 5 odpovědí agenta sedí s nezávislým
  výpočtem z DB na haléř; agent přitom našel chybu „posledního prodeje“ u vyloučeného nákupu (opraveno, 404 testů).
  **Hotovo.**
- 2026-12-01 – M8b úpravy po review (zadání v HANDOFF): screenshot Claude Code nad demo serverem v README
  (`sales-tracker-demo` v `.mcp.json`, čísla ověřena proti demo datům), přesnější úvod README, veřejné
  `catalog.product_names`, `overview.month_start`, `daily.local_time` místo vnitřních funkcí, logy doby běhu
  nástrojů opravdu do stderr (test), sdílené parametry období (test schémat). Testy prošly (406), čísla MCP beze
  změny. Bod 6 (rozdělit `cli.py`) odložen.

- 2026-12-01 – M9 REST API (spec `docs/spec/M9-rest-api.md`): `api` (FastAPI, 127.0.0.1:8600, token `API_TOKEN`),
  `/v1/summary|products|months|sources|sales`, detail prodeje, zápis vyloučení s ETag/`If-Match` (412/428),
  problem+json, ETag/304, deprecovaný alias `/v1/totals` (Deprecation/Sunset/Link), OpenAPI 3.1 v
  `docs/api/openapi-v1.json` s testem kontraktu, Schemathesis, `docs/api/README.md` a CHANGELOG. Testy prošly (444),
  `api --demo` ověřeno přes HTTP. **Zbývá:** ověření na skutečných datech (Vítek).

## Rozpracováno


- M4b CGTrader přes API: čeká se na schválení přístupu (požádáno 2026-11-21). Starší měsíce se doplní až přes API.

## Čeká na Vítka



- Přečíst README (psané jeho hlasem) a write-up a potvrdit, že sedí.
- Úklid souborů se skutečnými daty mimo repo (viz HANDOFF).

## Otevřené otázky / neověřeno

- Ranní e-mail při vypršeném přihlášení do Cosmosu; doběhnutí po úplném vypnutí PC (po spánku ověřeno).
- Cosmos: formát refundu (`refund_details`) – zatím žádný nebyl; jak dlouho vydrží přihlášení.
- První ostrý e-mail s řádky ručních zdrojů (24. 11.) a s měsíční sekcí (1. 12.).
- Video do portfolia: zatím ne (rozhodnutí Vítka); wishlisty odloženy.

## Známé problémy

- HTTPS na Vítkově počítači jde přes certifikát, kterému věří jen úložiště Windows (antivirus/proxy). Řešeno: git → `http.sslBackend schannel`, Python → `ssl.create_default_context()`. Každý nový HTTP klient musí jet stejně.
  `uv add` potřebuje `--system-certs`.

## Rozhodnutí

- 2026-11-23 – **Ověřeno ostře:** PC v 8:00 spalo, po probuzení v 16:32 Plánovač úlohu sám doběhl v 16:38 (kód 0),
  odešel první pondělní e-mail s týdenním shrnutím a komentářem Claude (prošel kontrolou). Komentář obsahoval
  pravdivé, ale nekontrolované formulace mimo seznamy („po nulovém týdnu“, „všechno přišlo z Cosmosu“, „rozběhl“) –
  přesně hranice popsaná v README.
- 2026-11-22 – Měny: ukládá se původní měna, součty se převádí na Kč kurzem ČNB ke dni prodeje (spec M5b).
  Ověřeno na skutečných datech: částky v Kč sedí s ručním přepočtem kurzy ČNB.
- 2026-11-22 – Zkušební nákup z Gumroadu označen `exclude` (nepočítá se do součtů, v DB zůstává).

- 2026-11-22 – Historie gitu přepsána (git-filter-repo, spustil Vítek), aby v ní nebyly skutečné hodnoty z prodejů a katalogu.
  Ověřeno: žádná verze žádného souboru je neobsahuje, testy prochází i ve starých commitech. Záloha mimo repo.

- 2026-11-22 – CGTrader: z e-mailových reportů stačí jeden měsíc (říjen), zbytek až přes API.

- 2026-11-22 – Denní agent: denně 8:00, počítač nebudit, zmeškaný běh po zapnutí; upozornění na stáří stažení
  od 3 dnů. **Souhrn e-mailem každý den i bez prodejů** (místo notifikace Windows), přes Resend (zdarma, API);
  obsah: nové prodeje po kusech, součty za měsíc, stav zdrojů; později další sekce (wishlisty).
- 2026-11-21 – Cosmos agent = Playwright s vlastním profilem (pokus úspěšný); payout transakce s víc produkty se dělí
  podle skutečně zaplacených částek produktů (`items[].amount`), ne ceníku.
- 2026-11-21 – Cosmos: obě cesty (ruční kopie tabulky + agent v prohlížeči, jednou denně), společné jádro;
  Vítek souhlasí s automatizací prohlížeče (pravidlo 7). Transakce s víc produkty se dělí podle cen produktů.
  Virtual Credits se počítají jako USD.
- 2026-11-21 – Fab: refund = samostatný záporný záznam (`refunded`); `net = 88 % Net Sales`; `Day` v Europe/Prague;
  měna USD; společný model má `quantity`.
- 2026-11-20 – Katalog: produkt = 1 listing na marketplace (verze se neprodávají zvlášť); Fab bundle = samostatný produkt.
- 2026-11-20 – Párování jen přesně (ID, pak normalizovaný název); podobnost jen jako návrh.
- 2026-11-20 – Společný model má pole `status` (sold / refunded / partially_refunded / chargeback); refundy u všech marketplaces.
- 2026-11-20 – Gumroad sync bez `--since` stahuje posledních 30 dní (kvůli refundům).
- 2026-11-20 – Gumroad `net_cents = price − gumroad_fee` (fee obsahuje i processing; ověřeno v kódu Gumroadu).
- 2026-11-20 – Částky se ukládají v původní měně marketplace, bez převodu.
- 2026-11-20 – Struktura prodeje z Gumroadu se bere z dokumentace / zdrojového kódu; ověří se na prvním skutečném prodeji.
- 2026-11-20 – Cosmos `Date` je v místním čase Vítka (Europe/Prague, CET/CEST). Při importu převádět do UTC.

## Prostředí (poznámky)

- `git` používá `http.sslBackend schannel` (globálně nastavil Vítek 2026-11-20); s výchozím `openssl` padá na
  „unable to get local issuer certificate“.
- `uv` je v `%USERPROFILE%\.local\bin`, v uživatelském PATH je (2026-11-20). Terminál otevřený dřív ho nevidí,
  pomůže restart terminálu/aplikace.
