# Specifikace M4c: Fab automaticky – agent v prohlížeči

**Stav:** schváleno Vítkem 2026-12-01. **Zastaveno po kroku 0:** při přihlášení v okně ovládaném agentem se
kontrola Cloudflare zacyklila (Cloudflare pozná automatizaci). Podle bodu 2 níže se nic neobchází a Fab zůstává na
ručním CSV. Kód se nepsal; spike je v `spikes/fab_playwright.py`.

## Cíl

Report z Fabu se nebude stahovat ručně. `sync fab` jednou denně otevře ve vlastním přihlášeném profilu Chromu stránku
reportu prodejů a převezme JSON, který si stránka načte sama. Stejný postup jako u Cosmosu (M4a). Ruční CSV
(`import fab`, M3) zůstává jako záložní cesta.

```
Playwright: zachycený JSON z portálu ─► from_api() ─┐
                                                    ├─► Sale (stejný klíč) ─► DB ─► párování
ruční CSV ─► parse_report() (M3) ───────────────────┘
```

## Co víme o Fabu (podrobně `docs/ZDROJE.md`, ověřeno 2026-12-01 ve Vítkově Chromu)

- Stránka `https://www.fab.com/portal/analytics/reports/sales` se s přihlášením otevřela bez kontroly Cloudflare.
- Po „Submit“ načte `GET /i/portal/sales/reports?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD&group_by=day`.
- Odpověď: pole řádků `{createdAt "YYYY-MM-DD", listingId, listingTitle, licenseId, offerId, basePrice, netUnits,
  netSales, totalTax, totalVat}`, čísla s max. 2 desetinnými místy, refund jako záporný řádek, prázdné období `[]`.
- Název licence je zvlášť v `GET /i/taxonomy/licenses` (stránka ho načítá sama), řádek má jen `licenseId`.
- Report má jen prodeje starší než 24 hodin a rozsah nejvýš 12 měsíců.

## Jak to poběží

- **`sync fab --login`** (jednou, a když vyprší přihlášení): otevře okno Chromu s profilem
  `data/private/browser/fab/`, Vítek se přihlásí sám (Epic účet, 2FA, případně captcha). Agent počká, až stránka
  reportu načte data, a okno zavře. Heslo ani kód agent nikdy nevidí.
- **`sync fab`** (denně v ranním běhu, místo `import fab`): headless otevře stránku reportu s obdobím
  **posledních 30 dní** (do včerejška) a zachytí odpověď. První běh: od 1. 1. letošního roku (rozsah do 12 měsíců).
  Jedna návštěva denně, jeden dotaz, nic se neklikne mimo zobrazení reportu.
- Agent **nevolá adresu sám** (žádné kopírování cookies do Pythonu): jen otevře stránku jako člověk a přečte, co si
  načetla. Adresu stránky s obdobím v URL nebo vyplněním formuláře ověří spike (krok 0).
- Proč 30 dní: Fab řádky sčítá po dnech a refund přijde později jako záporný řádek. Opakované čtení zachytí změny
  (upsert je idempotentní, změněný den se jen aktualizuje).

## Stejný klíč jako CSV (nesmí vzniknout duplicity)

V databázi už jsou prodeje z CSV s klíčem `den|Source|Listing Title|License|Base Price v centech`. JSON musí dát
**přesně stejný klíč**, jinak by se každý prodej započítal dvakrát:
- `Source` v JSON není. V CSV je zatím vždy `Fab`, takže se doplní `Fab`.
- `License` = název z `taxonomy/licenses` podle `licenseId` (`Personal` / `Professional`).
- Ostatní 1:1 (`createdAt`, `listingTitle`, `basePrice`, `netUnits`, `netSales`), podíl tvůrce 88 % jako v M3.
- `listingId`, `licenseId` a `offerId` se uloží do `raw` (pro budoucí párování podle ID).

**Ověření před ostrým během:** pro období, které už je v DB z CSV, se z JSON spočítají klíče a částky a porovnají
se s databází. Musí sedět řádek po řádku (klíč, kusy, částka). Když nesedí, nic se neuloží a řekne se proč.

## Ranní e-mail a přehled

- Fab se přesune mezi automatické zdroje: stav „ok“ podle posledního úspěšného běhu (jako Gumroad/Cosmos),
  řádek z M5c „data do …“ zůstane, ale počítá se z běhu agenta (data do včerejška).
- **Vypršené přihlášení:** krok Fab selže s „přihlas se: `sync fab --login`“, stejně jako u Cosmosu. Ostatní kroky
  běží dál.
- **Kontrola proti botům** (stránka Cloudflare, captcha, cokoli místo reportu): krok selže se screenshotem do
  `data/private/fab/` a hláškou „Fab chce ověření, stáhni report ručně“. **Agent ji nikdy nezkouší obejít** (žádné
  skrývání headless režimu, jiný user-agent apod.). Když se to bude opakovat, vrátíme Fab na ruční CSV.
- Ruční `import fab` funguje dál; CSV i agent dají stejné klíče, takže se nepřekážejí.

## Krok 0: spike (s vědomím Vítka)

Než se napíše kód: Vítek se přihlásí v novém profilu (`--login`), pak jeden headless běh. Zjistí se:
1. jestli headless dostane report bez kontroly (když ne → konec, zůstává ruční CSV, zapíše se do `ZDROJE.md`),
2. jak zadat období (URL parametry, nebo vyplnit datumy a kliknout „Submit“),
3. že klíče z JSON sedí s CSV v DB (viz výše).
Jak dlouho vydrží přihlášení, ukáže až provoz (zapíše se do `ZDROJE.md`).

## Testy (bez sítě a prohlížeče)

- Převod JSON → `Sale` na vymyšlených řádcích: klíč shodný s CSV pro stejný řádek, refund, víc kusů, chybějící
  licence v číselníku → řádek přeskočen s důvodem, nečíselná částka → přeskočeno.
- Idempotence: stejný JSON dvakrát → 0 nových; CSV a pak JSON za stejné období → 0 nových.
- Období: posledních 30 dní do včerejška, první běh od 1. 1., nikdy přes 12 měsíců.
- Denní běh: vypršené přihlášení a kontrola proti botům → srozumitelná chyba v e-mailu, ostatní zdroje proběhnou.
- Prázdná odpověď `[]` → 0 prodejů, žádná chyba.

## K rozhodnutí Vítka

1. Schvaluješ postup (spike → kód), 30 dní zpětně a první běh od 1. 1.?
2. Když headless narazí na ověření, vrátíme se k ručnímu CSV. Přepnout na viditelné okno jen proto, aby kontrola
   nepoznala agenta, by bylo obcházení ochrany, takže to nenavrhuju.
