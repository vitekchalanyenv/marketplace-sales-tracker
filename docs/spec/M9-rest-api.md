# Specifikace M9: REST API nad prodeji (OpenAPI, verzování, dokumentace)

**Stav:** schváleno Vítkem 2026-12-01 (FastAPI ano, zápis vyloučení ano, ukázka deprecace ano).
Napsáno, testy prošly (FastAPI 0.165 → OpenAPI 3.1.0, Schemathesis 4.34; 444 testů celkem). Skutečné spuštění
`api --demo` přes uvicorn ověřeno (401 bez tokenu, souhrn, `/docs`, hlavičky deprecace). **Zbývá ověření na
skutečných datech (Vítek, 3 dotazy).**

Odchylky a upřesnění při implementaci:
- `GET /v1/sales` vrací prodeje, které se počítají do součtů (stejně jako přehled); detail prodeje podle klíče vrátí
  i vyloučený nebo vrácený.
- Opakovaný PUT se starým `If-Match` vrátí 200, když je změna už provedená (RFC 9110 13.1.1), jinak by retry
  nebyl idempotentní. DELETE `If-Match` nevyžaduje (jak spec), ale když přijde, kontroluje ho.
- Schemathesis našel 4 problémy (viz `docs/api/README.md`), opraveno: neznámý parametr dotazu = 422, datum jen
  `YYYY-MM-DD`, úplná hlavička `Allow` u 405, pravidla mezi parametry (400) zdokumentovaná a v
  `schemathesis.toml`.
- Sdílené čtení dat pro MCP i API je v `readonly.py` (MCP server na něj přepojen, jeho testy beze změny).

## Cíl

Lokální REST API nad stejnými čísly jako přehled a MCP server, navržené tak, jak se dělá veřejné API pro cizí
vývojáře: **OpenAPI specifikace v repu, verze v URL, pravidla zpětné kompatibility, deprecace, jednotné chyby,
dokumentace a kontraktní testy**. Prakticky: tabulka nebo skript si může vzít prodeje přes HTTP místo čtení SQLite.

Proč: M8 ukazuje rozhraní pro AI agenty, M9 ukazuje rozhraní pro vývojáře (návrh endpointů a OpenAPI
specifikace, verzování, zpětná kompatibilita, dokumentace). Časté slabiny veřejných API – chybějící idempotence
u zápisu, časy bez zóny, peníze jako float, PUT bez ochrany proti souběžné úpravě, žádná pravidla verzování –
má M9 vyřešit vědomě a popsat proč.

## Rozhodnutí Vítka (2026-12-01)

1. **Framework: FastAPI** (generuje OpenAPI z typů, Pydantic už máme přes MCP SDK). Verzi, výstupní verzi OpenAPI
   (3.0 vs 3.1) a přesné API ověřím v dokumentaci, než napíšu první řádek (zlaté pravidlo 3).
2. **Kód první, ale spec je smlouva:** vygenerovaná specifikace se ukládá do repa (`docs/api/openapi-v1.json`)
   a test spadne, když se změní, aniž by se změnil soubor ve stejném commitu. Každá změna API je tak vidět v diffu
   a v `docs/api/CHANGELOG.md`.
3. **Jen lokálně** (127.0.0.1) a **bearer token z `.env`** (`API_TOKEN`). Žádný OAuth (mimo M9, viz konec).
4. **Zápis jen jeden a malý** (schváleno): vyloučení prodeje, které dnes dělá příkaz `exclude`.
   Slouží jako ukázka správné sémantiky zápisu (PUT/DELETE, ETag + If-Match).
5. **Ukázka deprecace** (schváleno): jeden starý alias s hlavičkami `Deprecation` (RFC 9745) a `Sunset`
   (RFC 8594).

## Konvence (platí pro všechny endpointy, popsané v `docs/api/README.md`)

| Téma | Pravidlo | Proč (častá slabina, kterou to řeší) |
|---|---|---|
| Verze | v cestě: `/v1/...`. Přidat pole nebo endpoint = kompatibilní změna v rámci v1. Odebrat, přejmenovat, změnit typ nebo význam = nová hlavní verze; stará žije s hlavičkami `Deprecation` a `Sunset` aspoň 6 měsíců (u nás symbolicky). | API často mají jedinou verzi a žádná pravidla změn. |
| Čas | ISO 8601 **s posunem**: `sold_at` v UTC (`2026-01-19T08:15:00Z`), k tomu `local_date` (Europe/Prague) pro lidi. Fab a CGTrader mají jen datum, tak `sold_at` je `null` a `local_date` vyplněné, s vysvětlením ve spec. | Místní čas bez posunu je při změně času dvojznačný. |
| Peníze | celé číslo v nejmenší jednotce + měna: `{"amount_minor": 4590, "currency": "USD"}`; Kč zvlášť a s příznakem úplnosti. Nikdy float. | Float u peněz dává zaokrouhlovací chyby. |
| Chyby | `application/problem+json` (RFC 9457): `type`, `title`, `status`, `detail`, u validace seznam polí. Stejný tvar pro 400, 401, 404, 409, 412, 422. | Jednotný tvar, aby klient nemusel hádat. |
| Stránkování | `limit` (1–100, výchozí 20) + `offset`, v odpovědi `total`. Řazení `sort` s pevným seznamem polí. | Nejběžnější a nejsrozumitelnější tvar. |
| Klíč prodeje | `/{marketplace}/{external_id}`, tedy stejný přirozený klíč jako v databázi (zlaté pravidlo 3). | Integrátor ví, jak se vyhnout duplicitám. |
| Cache | GET vrací `ETag`; `If-None-Match` → 304. | Šetří přenos u velkých seznamů. |
| Soukromí | sloupec `raw` se nečte nikdy (jako v M8), žádná data kupujících. Test hledá e-maily ve všech odpovědích. | — |

## Endpointy v1

| Metoda a cesta | Co vrací |
|---|---|
| `GET /v1/sales` | prodeje, nejnovější první; filtry `from`, `to` (místní data), `marketplace` (víc hodnot), `product`; stránkování |
| `GET /v1/sales/{marketplace}/{external_id}` | jeden prodej; 404 jako problem+json |
| `GET /v1/summary` | souhrn za období (`period` jako v M8 nebo `from`/`to`): kusy, čistě po měnách, Kč, po marketplacech |
| `GET /v1/products` | produkty z katalogu napříč platformami (jako přehled a `product_breakdown`) |
| `GET /v1/months` | příjem v Kč po měsících a marketplacech |
| `GET /v1/sources` | stav zdrojů (poslední prodej, poslední aktualizace, zastaralé) |
| `GET /v1/openapi.json`, `/docs` | specifikace a interaktivní dokumentace (co FastAPI nabízí, ověřím) |

Zápis (rozhodnutí 4):

| Metoda a cesta | Chování |
|---|---|
| `PUT /v1/sales/{marketplace}/{external_id}/exclusion` | vyloučí prodej z výpočtů. **Idempotentní** (druhé volání nic nezmění, vrátí totéž). Vyžaduje `If-Match` s ETagem prodeje → jinak 428, při nesouladu 412 (ochrana proti souběžné úpravě). Tělo: `{"reason": "..."}`. |
| `DELETE /v1/sales/{marketplace}/{external_id}/exclusion` | zruší vyloučení. Idempotentní, 204. |

Pozn.: hlavička `Idempotency-Key` pro POST je zatím jen návrh standardu IETF (draft vypršel v dubnu 2026), proto
zápis stojí na PUT/DELETE, které jsou idempotentní z definice HTTP. Do `docs/api/README.md` napíšu, jak bych
idempotenci řešil u POST (např. odeslání účtu z pokladny): klíč od klienta, uložení odpovědi, 409/422 při
stejném klíči s jiným tělem.

## Testy

- **Čísla:** každý endpoint na demo datech dává totéž co `overview.py` (stejně jako testy M8).
- **Kontrakt:** test spadne, když se vygenerovaná specifikace liší od `docs/api/openapi-v1.json`.
- **Generované testy ze specifikace:** Schemathesis (property-based testy z OpenAPI, umí testovat aplikaci
  přímo v procesu) ověří, že žádný vstup nevrátí 5xx a odpovědi odpovídají schématu. Přesné API knihovny
  (verze 4.x) ověřím v dokumentaci.
- **Čas a peníze:** všechny časy v odpovědích mají posun; žádné desetinné číslo v penězích (test projde schéma).
  Prodej v hodině změny času (25. 10. 02:30 místně) dává jednoznačný `sold_at`.
- **Chyby:** 401 bez tokenu, 404 neznámý prodej, 400/422 špatné filtry, vše problem+json.
- **ETag:** druhý GET s `If-None-Match` → 304.
- **Deprecace:** starý alias vrací stejná data jako nový endpoint a navíc hlavičky `Deprecation`, `Sunset` a
  `Link` (rel="deprecation") na `docs/api/README.md`; ve specifikaci je operace označená `deprecated: true`.
- **Zápis:** PUT dvakrát = jeden stav; bez `If-Match` 428; se starým ETagem 412; po vyloučení
  `summary` prodej nepočítá; DELETE vrátí stav.
- **Soukromí:** žádná odpověď neobsahuje e-mail ani klíče z `raw`.
- `api --demo` nesáhne na `data/private/`.

## Spuštění

- `uv run python -m sales_tracker api` spustí server na 127.0.0.1 (port z `.env`, výchozí ověřím, ať nekoliduje se
  Streamlitem). Token z `API_TOKEN`; bez tokenu server odmítne start (žádné API bez přihlášení).
- `uv run python -m sales_tracker api --demo` na vymyšlených datech, token `demo`.

## Ověření na skutečných datech

1. Vítek pustí API a v prohlížeči otevře `/docs`.
2. Tři dotazy (souhrn za minulý měsíc, prodeje jednoho produktu, stav zdrojů) porovná s přehledem.
3. Hotovo, když sedí a `/docs` ukazuje popsané konvence (příklady s posunem času a penězi v centech).

## Výstupy do portfolia

- `docs/api/README.md`: konvence a **proč** (tabulka výš), pravidla verzování a deprecace, jak by vypadala
  idempotence pro POST, co by bylo potřeba pro veřejné nasazení.
- `docs/api/CHANGELOG.md`: první záznam „v1.0“.
- Odstavec v README s odkazem.

## Co M9 nedělá

- Žádné nasazení na internet, OAuth, víc uživatelů, rate limiting. (Do `docs/api/README.md` jen popis: OAuth 2
  client credentials pro systémy, authorization code pro lidi; MCP přes HTTP počítá s OAuth.)
- Žádný import ani sync přes API (zůstávají příkazy).
- Žádná nová čísla oproti přehledu.

## Pořadí prací

1. Ověřit FastAPI a Schemathesis v dokumentaci, přidat závislosti, kostra s `GET /v1/sources`, token, problem+json.
2. Ostatní GET endpointy nad `overview.py` + testy čísel.
3. Konvence: čas s posunem, peníze v centech, ETag, stránkování + testy.
4. Snapshot specifikace + test kontraktu + Schemathesis v CI.
5. Zápis vyloučení s ETag/If-Match, ukázka deprecace (starý alias).
6. `docs/api/README.md`, CHANGELOG, odstavec v README, `api --demo`.
7. Ověření na skutečných datech (Vítek).
