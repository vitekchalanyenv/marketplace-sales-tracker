# Specifikace M8: MCP server nad prodeji

**Stav:** schváleno Vítkem 2026-12-01 (body 1–4 i prompt `weekly_review`). SDK `mcp` ověřeno na PyPI: 2.3.0.
Napsáno, testy prošly (všech 5 nástrojů i prompt; shoda s `overview.py`, read-only, bez dat o kupujících, limity,
stdio jako samostatný proces). Připojení přes `.mcp.json` v Claude Code ověřil Vítek 2026-12-01. **Ověřeno na skutečných
datech 2026-12-01:** odpovědi agenta na 5 otázek (minulý měsíc, Fab letos, produkt na nejvíc platformách, nejlepší
měsíc za 12 měsíců, stav zdrojů) se shodují s nezávislým výpočtem přímo z DB a kurzů na haléř. Agent přitom našel
chybu ve stavu zdrojů (vyloučený zkušební nákup jako poslední prodej Gumroadu), opraveno, viz `AI_CHYBY.md`.
Pozorování: agent u Fabu odhadl, že listopad „bude nejspíš vyšší“, protože report končí 23. 11.; data to neříkají
(portál Fabu za listopad žádný prodej neukázal). Nástroj vrací jen to, do kdy data sahají, příčinu si agent domyslel.
Ukázka v README: screenshot Claude Code nad `sales-tracker-demo` (M8b). **M8 hotové.**

## Cíl

AI agent (Claude Code, Claude Desktop) se může zeptat na Vítkovy prodeje přímo, bez kopírování čísel:
„kolik jsem letos vydělal na Fabu?“, „který produkt se prodává na víc platformách?“, „kdy naposledy přišel report
z CGTraderu?“. Agent dostane **stejná čísla jako přehled a ranní e-mail**, protože server volá stejný kód
(`overview.py`), nic nepočítá po svém.

Proč teď: je to praktická ukázka návrhu rozhraní pro AI agenty (nástroje, oprávnění, bezpečnost), na kterou se ptají
pozice typu integrační / AI architekt. Zároveň užitečné pro Vítka.

## Rozhodnutí k potvrzení (Vítek)

1. **Jen čtení.** Server nic nemění: žádné `sync`, `import`, `exclude`. Agent prodeje nevidí jinak než přehled.
2. **Jen lokálně přes stdio.** Server spouští Claude Code / Claude Desktop jako proces na Vítkově PC, žádný port,
   žádný internet. (Vzdálený HTTP server s přihlášením je mimo M8.)
3. **Oficiální Python SDK `mcp`.** Podle PyPI je aktuální stabilní řada 2.x (1.x je údržbová). Přesné importy, dekorátory
   a spouštění ověřím v dokumentaci v2, než napíšu první řádek (zlaté pravidlo 3). Alternativa je samostatný balík
   `fastmcp`; doporučuju oficiální SDK, je to jedna závislost méně a kandidát to pak umí vysvětlit.
4. **Kč jen z cache.** Server sám nestahuje kurzy z ČNB (žádný síťový přístup během dotazu). Když kurz v cache chybí,
   odpověď to řekne stejně jako přehled („Kč neúplné“).

## Nástroje (tools)

Názvy anglicky, popisy pro agenta anglicky a stručně (popis je to, podle čeho agent nástroj vybírá).

| Nástroj | Vstup | Vrací |
|---|---|---|
| `sales_summary` | `period` (this_month / last_month / this_year / last_12_months / all / vlastní `from`–`to`), volitelně `marketplaces` | celkem a po marketplacech: kusy, čistý příjem v původních měnách (nesčítané přes měny), Kč + příznak úplnosti |
| `product_breakdown` | `period`, volitelně `marketplaces` | řádek na produkt z katalogu: kusy, Kč, měny, na kterých marketplacech (kusy u každého); nespárované zvlášť |
| `monthly_trend` | `months` (1–36, výchozí 12) | čistý příjem v Kč po měsících a marketplacech |
| `list_sales` | `period`, volitelně `marketplaces`, `product`, `limit` (1–100, výchozí 20) | jednotlivé prodeje: datum (místní), produkt, marketplace, kusy, čistě v měně a v Kč |
| `source_status` | nic | u každého marketplace: poslední prodej v DB, poslední úspěšná aktualizace, zda je zastaralá (stejná pravidla jako e-mail) |

Výstup každého nástroje: **strukturovaná data (JSON)** plus krátký text. Peníze vždy jako celé číslo v centech /
haléřích **a** měna (zlaté pravidlo 5), k tomu naformátovaný text („45,90 USD“), aby agent nemusel nic přepočítávat.

Volitelně (rozhodne Vítek): **prompt** `weekly_review`, který agentovi předá postup „zavolej `sales_summary` za minulý
týden a `source_status`, napiš 3 věty“. Ukazuje i třetí typ MCP primitiv vedle nástrojů.

## Bezpečnost a soukromí

- Databáze se otevře **jen pro čtení** (SQLite URI `mode=ro`). I chyba v kódu tak nemůže nic přepsat.
- **Žádná data o kupujících.** Sloupec `raw` (u Gumroadu obsahuje e-mail kupujícího) se nikdy nevrací ani
  nečte. Ve výstupu nejsou jména, země ani licenční klíče.
- Vyloučené prodeje (`exclude`) se nepočítají nikde, stejně jako v přehledu.
- Limity: `list_sales` max 100 řádků; období max od prvního prodeje. Neplatný vstup = srozumitelná chyba pro agenta
  („unknown marketplace 'fabb', expected one of: gumroad, fab, cgtrader, cosmos“), ne traceback.
- Logy jdou do stderr (u stdio je stdout vyhrazený pro protokol, ověřím v dokumentaci SDK) a neobsahují částky
  ani názvy produktů, jen název nástroje a dobu běhu.
- Server čte jen `data/private/sales.db`, katalog a cache kurzů. Žádné tokeny z `.env` nepotřebuje.

## Spuštění

- `uv run python -m sales_tracker mcp` spustí server (stdio). Ručně se nespouští, spouští ho klient.
- `uv run python -m sales_tracker mcp --demo` totéž nad vymyšlenými daty z `data/sample/` (dočasná DB). Pro ukázku na
  pohovoru a do README.
- Připojení do Claude Code a Claude Desktop: přesný příkaz / konfiguraci ověřím v jejich dokumentaci a zapíšu do
  `docs/USAGE.md` (Windows, cesta k `uv`).

## Testy

- Každý nástroj volaný přímo jako funkce na demo datech: čísla **shodná s `overview.py`** (stejná období, filtry,
  vyloučené prodeje, vrácení, víc měn, chybějící kurz).
- Bezpečnost: zápis do DB přes otevřené spojení selže; výstup žádného nástroje neobsahuje `raw` ani e-mail
  (test hledá „@“ a klíče z `raw` ve výstupu na demo datech, kde vymyšlený kupující e-mail má).
- Neplatné vstupy (neznámý marketplace, `limit` 0 / 500, `from` po `to`) → chyba se srozumitelnou zprávou.
- Protokol: test, který server spustí přes klienta ze SDK (pokud v2 umí klienta v paměti nebo přes stdio, ověřím),
  vypíše seznam nástrojů a zavolá `sales_summary`. Tím se ověří schémata vstupů, ne jen Python funkce.
- `mcp --demo` nesáhne na `data/private/`.

## Ověření na skutečných datech

1. Vítek připojí server do Claude Code a zeptá se na 5 otázek (seznam připravím, např. „kolik jsem vydělal minulý
   měsíc v Kč“, „který produkt se prodal na nejvíc platformách“, „je něco zastaralé“).
2. Odpovědi porovná s přehledem (`dashboard`). **Hotovo, když všech 5 sedí** a agent nic nedopočítal sám mimo
   nástroje (podle záznamu volání).
3. Výsledek zapíšu do PROGRESS přesně: napsáno / testy prošly / ověřeno na skutečných datech.

## Co M8 nedělá

- Žádný zápis (sync, import, exclude), žádné spouštění denního agenta.
- Žádný vzdálený server, OAuth ani sdílení s jinými lidmi.
- Žádná nová čísla, která neumí přehled (jen jiný přístup ke stejným výpočtům).
- Výkon: každé volání načte všechny prodeje do paměti a počítá v Pythonu (pro stovky řádků stačí, výpočet je
  jeden pro přehled, e-mail i MCP). Pro víc dat by se agregovalo v SQL.
- Vzdálený přístup by znamenal HTTP transport, OAuth a oprávnění po nástrojích; mimo rozsah.

## Pořadí prací

1. Ověřit SDK v2 v dokumentaci, přidat závislost, minimální server s jedním nástrojem, připojit do Claude Code
   (důkaz, že cesta funguje na Windows).
2. Nástroje nad `overview.py` + testy.
3. Bezpečnost: read-only spojení, testy na `raw` a e-maily, limity a chyby.
4. `mcp --demo`, záznam ukázky (GIF nebo krátké video) do README, odstavec v README a `docs/USAGE.md`.
5. Ověření na skutečných datech (Vítek, 5 otázek).
