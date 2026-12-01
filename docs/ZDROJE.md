# Zdroje dat

Co víme o každém marketplace. Doplňuj, když se něco ověří.

## Gumroad – API ✅

- REST API `https://api.gumroad.com/v2/`, autentizace access tokenem (hlavička `Authorization: Bearer …`).
- Token pro vlastní účet: Settings → Advanced → Applications → vytvořit aplikaci (Redirect URI libovolné,
  např. `http://localhost:8000/callback`) → **Generate access token**. Token nevyprší, dokud se nezruší.
- Produkty: `GET /v2/products`.
- Výplaty: bankovní účet (IBAN) přes Gumroad, **výplata v CZK**. Prodeje a poplatky jsou ale v USD;
  převod na CZK dělá Gumroad při výplatě (kurz v API prodejů není).
- **Ověřeno 2026-11-20 (skutečné requesty):**
  - Hlavička `Authorization: Bearer <token>` funguje (HTTP 200). Dokumentace v příkladech posílá `access_token` jako parametr.
  - `GET /v2/sales` do 2026-11-20 vracel prázdný seznam (žádný prodej).
    Bez dalších stránek v odpovědi `next_page_url` / `next_page_key` vůbec nejsou.
  - `GET /v2/products`: 1 produkt, `price` je celé číslo v centech (`1499`), `currency` malými písmeny (`"usd"`),
    `sales_count` int, `sales_usd_cents` je **float** (do DB ne jako float).

### Ověřeno na skutečném (zkušebním) prodeji 2026-11-20

Vítek koupil vlastní produkt přes slevový kód (platba v CZK). Vzorek odpovědi: `data/private/gumroad_sample.json`.

- Struktura odpovídá dokumentaci níže: `price` int (150), `gumroad_fee` int, `created_at` `YYYY-MM-DDTHH:MM:SSZ`,
  `currency` `"usd"`, `refunded` / `partially_refunded` / `chargedback` jsou přítomné (bool).
- **Poplatek sedí se vzorcem** přímého prodeje: round(150 × 12,9 %) + 80 = **99** centů.
- `tax_cents` (32) je DPH navíc a **není v `price`**; Vítkův příjem se z ní nepočítá.
- Kupující platil v CZK → přišel `buyer_presentment` (`currency: "czk"`, `total_cents` včetně DPH, `fx_rate` jako text).
  Částky v USD (`price`, `gumroad_fee`) zůstávají kanonické.
- Navíc oproti ukázce v dokumentaci: `offer_code` (`code`, `name`, `displayed_amount_off`), `invoice_url`, `url_params`,
  `state`, `is_bundle_purchase`… – pro nás nepodstatné, zůstávají v `raw`.
- `product_id` prodeje = `id` produktu z `/v2/products` → vhodné jako `ref` v katalogu (M2).
- Bez dalších stránek `next_page_key` v odpovědi není (stránkování na skutečných datech zatím neověřeno – 1 prodej).
- Refund zatím neověřen.

### `GET /v2/sales` – podle dokumentace a zdrojového kódu

Vyžaduje scope `view_sales`.

Zdroj: Gumroad je open source (`github.com/antiwork/gumroad`, větev `main`, staženo 2026-11-20).
Stránka `gumroad.com/api` se skládá JavaScriptem a bez prohlížeče se nedá přečíst, proto jsme četli přímo zdroj:
`app/javascript/components/ApiDocumentation/Endpoints/Sales.tsx` + `responseFieldDefinitions.ts` (dokumentace)
a `app/controllers/api/v2/sales_controller.rb` + `Purchase#as_json` v `app/models/purchase.rb` (co se opravdu posílá).

- **Parametry:** `after`, `before` (`YYYY-MM-DD`; v kódu `created_at >= after`, `created_at < before`),
  `product_id`, `email`, `order_id`, `name`, `license_key`, `page_key`. Parametr `page` je zastaralý.
- **Stránkování:** max. **100** prodejů na stránku, od nejnovějšího. Když je další stránka, odpověď obsahuje
  `next_page_key` (např. `"20230119081040000000-123456"`) a `next_page_url`. Další stránka = stejný request + `page_key`.
  Na poslední stránce tato pole chybí.
- **Vrací jen „úspěšné“ prodeje** (popis endpointu). Jestli jsou mezi nimi i refundované, z kódu přímo nevyplývá
  (scope `for_sales_api`) → ověřit na prvním skutečném refundu.
- **Pole prodeje, která potřebujeme:**

| Pole | Typ | Význam |
|---|---|---|
| `id` | string | ID prodeje (např. `"B28UKN-dvxYabdavG97Y-Q=="`) → `external_id` |
| `order_id` | number | číselné ID objednávky |
| `created_at` | string | ISO 8601 v UTC (`"2021-01-05T19:38:56Z"`) → `sold_at` |
| `daystamp`, `timestamp` | string | jen pro zobrazení (čas v zóně prodejce, „about 2 months ago“) – **nepoužívat** |
| `product_id`, `product_permalink`, `product_name` | string | produkt |
| `price` | int | zaplaceno, **centy v USD** (kód: `price_cents`; dokumentace: „canonical fields like `price` keep their USD accounting meaning“) |
| `gumroad_fee` | int | poplatek Gumroadu v centech (USD) |
| `tax_cents`, `shipping_cents`, `tip_cents` | int | daň, doprava, spropitné v centech |
| `processor_fee_cents`, `processor_fee_currency` | int, string | jen u Stripe Connect / PayPal marketplace |
| `currency` | string | ISO kód měny, ve které je produkt **vypsaný** (`"usd"`) – malými písmeny |
| `currency_symbol`, `formatted_display_price`, `formatted_total_price` | string | texty pro zobrazení |
| `quantity` | int | počet kusů |
| `refunded` | bool | celý refund (**v ukázce v dokumentaci chybí, ale kód ho posílá**) |
| `partially_refunded` | bool | částečný refund |
| `amount_refundable_in_currency` | string | kolik ještě jde vrátit, **formátovaný text** v měně produktu (např. `"0"`, `"10"`) |
| `chargedback`, `disputed`, `dispute_won` | bool | chargeback / spor |
| `affiliate` | object | `{email, amount}`, `amount` je text (`"$2.50"`); chybí, když nebyl affiliate |
| `buyer_presentment` | object | jen když zákazník platil ve své měně (`currency`, `price_cents`, `total_cents`, `fx_rate` jako text, `refunded_cents`) – **není** to Vítkův příjem |
| `email`, `purchase_email`, `full_name`, `zip_code`, `country`… | | osobní údaje kupujícího – **neukládat mimo `raw`, nevypisovat** |

- **Pozor:** `Purchase#as_json` maže pole s hodnotou `null` (`delete_if { |_, v| v.nil? }`). Pole tedy může v odpovědi
  **úplně chybět**, ne být `null`. Parser musí počítat s chybějícími klíči.
- Částka refundu v centech v odpovědi přímo není. Dá se spočítat jako `price` − `amount_refundable_in_currency` (převedené
  na centy), ale jen u USD produktů. Pro M1 stačí `refunded` / `partially_refunded`.

## Fab – denní CSV report 🟠

- Veřejné API není. Report se stahuje ručně v sekci prodejce za libovolné období.
- **Ověřeno na skutečném souboru 2026-11-20** (leží v `data/private/fab/`, tady jen formát):
  - název `<od>_<do>_fab_daily_sales_report.csv`, UTF-8 bez BOM, čárka, CRLF, hlavička na 1. řádku,
  - přesně 9 sloupců: `Day, Source, Listing Title, License, Base Price, Total VAT, Total Tax, Net Units, Net Sales`,
  - `Day` = `YYYY-MM-DD` bez času a zóny (rozhodnutí Vítka: místní čas Europe/Prague),
  - částky s tečkou, bez pevného počtu desetin (`7.5`, `12.0`), max. 2 desetinná místa, bez měny,
  - `Net Sales = Base Price × Net Units`; `Net Units` může být > 1,
  - **refund = samostatný záporný řádek** v den refundu (`Net Units -1`, `Net Sales` záporné),
  - stejný listing má v různé dny různé `Base Price` (slevy),
  - `Source` zatím jen `Fab`, `License` `Personal` / `Professional`,
  - `Total VAT`, `Total Tax` jsou daně navíc, nejsou v `Net Sales`,
  - **poplatek Fabu v reportu není** (`Net Sales` je před poplatkem).
- Report je **agregovaný po dnech** (`Day`, `Net Units`), ne po transakcích. Klíč řádku: den + source + listing +
  licence + cena (návrh M3).
- Měna USD a podíl tvůrce 88 % potvrdil Vítek (2026-11-21); v reportu samotném nejsou.
- **Neověřeno:** jestli Fab zpětně mění už vydané dny (import by to zachytil jako `aktualizovaných`).
- **Automatické stahování – průzkum 2026-12-01:**
  - Veřejné API ani plánovaný e-mail s reportem Fab nemá. Prodejci o ně na fóru Epicu žádají a píšou, že kvůli
    stažení jednoho souboru musí projít kontrolou Cloudflare a 2FA. Odpověď Epicu jsme nenašli.
  - **Ověřeno ve Vítkově přihlášeném Chrome:** stránka `https://www.fab.com/portal/analytics/reports/sales`
    (stará adresa `/portal/reports/sales` přesměruje) se otevřela bez kontroly Cloudflare. Po „Submit“ si načte
    **JSON** `GET /i/portal/sales/reports?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD&group_by=day` (s cookies
    přihlášení). Odpověď je pole řádků
    `{createdAt "YYYY-MM-DD", listingId, listingTitle, licenseId, offerId, basePrice, netUnits, netSales, totalTax, totalVat}`,
    čísla jako JSON number s max. 2 desetinnými místy, refund jako záporné `netSales`. Prázdné období → `[]`.
    Stejná data jako CSV, navíc stabilní `listingId` a `licenseId` (CSV má jen název a licenci textem).
  - Stránka píše, že report obsahuje jen prodeje starší než 24 hodin, a rozsah max. 12 měsíců.
  - Stránka načítá skript hCaptcha. Kdy se ukáže (přihlášení? podezřelý provoz?), nevíme.
  - **Nezjištěno:** jak dlouho přihlášení vydrží a jestli headless prohlížeč nedostane kontrolu Cloudflare/hCaptcha.
    To ukáže až zkušební běh agenta. Kdyby kontrolu dostal, automatizace nepřipadá v úvahu: kontrolu proti botům
    obcházet nebudeme. Pak zůstává ruční stažení.
  - **Výsledek spike 2026-12-01: nejde.** V okně Chromu ovládaném Playwrightem (vlastní profil, ani ne headless)
    ukázal Epic při přihlášení kontrolu Cloudflare „One more step“ a po zaškrtnutí se zacyklila. Cloudflare pozná
    automatizaci. Podle pravidel ji neobcházíme, **Fab zůstává na ručním CSV** (M3 + připomínka z M5c).
    Znovu zkusit, až Fab nabídne API nebo plánovaný e-mail s reportem.

## Cosmos (Leartes) – jen webová tabulka 🟠

- Publisher portál `https://publisher.leartesstudios.com/`, sekce Reports → Sales (`/sales`, stránky `?page=N`).
- **Prozkoumáno 2026-11-21 v prohlížeči (jen čtení, Vítkův účet):**
  - Tabulka „Latest Sales“: `Transaction ID` (`#` + číslo), `Products`, `Amount`, `Payout`, `Date`.
  - **Jedna transakce může obsahovat víc produktů** (víc štítků v buňce Products). `Amount` a `Payout` jsou ale jen
    za celou transakci → rozpočítání na produkty z tabulky nejde.
  - U produktu je název **a slug** (např. `sample-medieval-village`, vymyšlený příklad). Názvy na Cosmosu se můžou lišit od Fabu
    (u jednoho produktu je navíc „Environment“) → v katalogu párovat podle **slugu** (`ref`).
  - `Amount` / `Payout` jako `"<číslo> USD"`. Výjimka: prodej za **Virtual Credits** – `Amount` bez měny, `Payout`
    = text `Virtual Credits` (bez částky v USD).
  - Podíl prodejce kolísá (Payout / Amount není konstantní) → `net` brát z `Payout`.
  - `Date` = `YYYY-MM-DD HH:MM`, místní čas Vítka (Europe/Prague, rozhodnuto 2026-11-20).
  - Stránkování 10 / stránka (jiná velikost na výběr není), celkový počet dole. Filtr podle data, vyhledávání.
    **Žádný export.**
  - **Neveřejné JSON API** (opraveno 2026-11-21, nejdřív jsem ho přehlédl): stránka je Next.js, HTML je jen kostra
    a tabulku plní `GET https://api.publisher.leartesstudios.com/sales?page=1&perPage=10`. Autentizace **tokenem
    z `localStorage`** (ne cookie), bez něj `401`. Strukturu odpovědi s daty jsem neověřil.
  - Přihlášení má reCAPTCHA. Před webem je Cloudflare.
  - Text tabulky (jak ho vidí prohlížeč): na každý prodej řádek `#<ID>`, pak pro každý produkt dva řádky
    (název, slug) a nakonec řádek `<Amount> USD <Payout> USD <YYYY-MM-DD HH:MM>`. U Virtual Credits
    `<Amount> Virtual Credits <datum>`. Přesný tvar **ručně zkopírovaného** textu ověří vzorek od Vítka.
  - Ceny produktů nejsou v publisher portálu, ale na veřejné stránce produktu
    `cosmos.leartesstudios.com/environments/<slug>`. Licence `Individual` / `Studio` / `Enterprise`
    a slevové akce, takže zaplacená částka se od ceníkové liší.
  - **Refund Requests** (`/refund-requests`): sloupce `ID, Customer, Products, Reason, Status, Date, Actions`.
    Zatím žádný požadavek, takže jak se refund projeví v Sales, nevíme.
- Možnosti automatizace a **ověřená struktura API** (pokus 2026-11-21): `docs/spec/M4-prohlizec-moznosti.md`.
  API vrací částku za každý produkt (`items[].amount`), slug (`sku`), licenci a `created_at` v UTC.

## CGTrader – web (My Sales) + API na žádost 🟡

- API přes OAuth 2.0, přístupový klíč se žádá formulářem na cgtrader.com/developers. **Vítek požádal 2026-11-21**,
  čeká se. Jestli API vrací prodeje prodejce, zatím nevíme.
- **Prozkoumáno 2026-11-21 v prohlížeči (jen čtení, Vítkův účet):**
  - `cgtrader.com/profile/sales` → Overview: měsíční souhrn (Sales $, Avg. Earning Rate, Earnings, Subscription
    earnings, Donations, Final Earnings) a „View details“ u každého měsíce.
  - Detail měsíce = **jednotlivé prodeje**: `OID`, `Date` (`YYYY-MM-DD`), `Product`, `Buyer` (uživatelské jméno),
    `Price for payout calculation` ($), `Final earnings` ($), `Status` (např. Paid). Volitelné sloupce přes „Columns“:
    `Country`, `Original price`, `Sold for`, `Payment processing`, `After tax`, `Earning rate` (a další, neprohlédnuto).
    Stránkování 10 / 40 na stránku.
  - Tlačítko **„Generate report“** v detailu měsíce: **report přijde e-mailem** („Report will be sent to your email
    shortly!“, vyzkoušeno 2026-11-21 pro jeden měsíc). Odkaz v e-mailu vede na
    `cgtrader.com/profile/reports/sales/download-latest` (vždy poslední report, jen přihlášený prohlížeč) a soubor
    se rovnou stáhne. **Formát CSV ověřen 2026-11-22**, viz `docs/spec/M4b-cgtrader.md`.
  - Stránka bere data z **interního JSON API** (bez dokumentace, může se změnit):
    `GET /api/internal/profile/sales?resource=sales&page=1&per_page=40&month=YYYY-MM` a
    `GET /api/internal/profile/sales?resource=available_months`. Přihlášení cookie z prohlížeče.
  - **Podíl prodejce je proměnlivý** (payout rate podle objemu prodejů za období, mění se), takže `net` se nedá počítat
    pevnou sazbou jako u Fabu – bere se `Final earnings`.

## Wishlisty (průzkum 2026-11-23, jen veřejné zdroje, nic nepřihlášeno)

- **Gumroad:** wishlisty jsou funkce kupujících (veřejné seznamy, sledující). V API ani v otevřeném zdrojovém kódu
  (`app/models/wishlist.rb`, `wishlist_product.rb`) jsme nenašli počet na produkt ani upozornění prodejci.
  Dokumentaci API se nepodařilo načíst celou, takže neověřeno úplně.
- **Fab:** wishlisty kupujících od 25. 2. 2025. Podle prodejců na fóru Epicu (listopad 2025) prodejce počet
  wishlistů nevidí. Veřejné API pro prodejce není.
- **CGTrader:** v dokumentaci API (`api.cgtrader.com/docs`) není nic o oblíbených, lajcích ani zobrazeních. Placený
  program Analytics (závazek 12 měsíců) nabízí zobrazení a konverze, wishlisty nezmiňuje. Co skutečně vrací
  `GET /v1/models/:id`, se ověří jedním requestem, až bude API schválené.
- **Cosmos:** na veřejném webu žádná funkce wishlistu ani statistiky pro prodejce. Rozhodne až pohled do účtu.
