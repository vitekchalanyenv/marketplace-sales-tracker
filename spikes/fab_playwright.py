"""Spike (M4c, step 0): can Playwright read Fab sales through the page's own JSON call?

Not production code. Questions it answers (docs/spec/M4c-fab-agent.md):
  1. Does a dedicated Chrome profile keep the Fab (Epic) login between runs?
  2. Does a headless run get the report without a Cloudflare / captcha check?
  3. Can the period be set in the page URL, or does the form have to be filled in?
  4. Do keys built from the JSON match the Fab rows already in the database from the CSV?

The script never reads, prints or stores the password or 2FA code: Vítek logs in himself in the opened
window. Captured JSON goes to data/private/fab/ only; the console shows structure, counts and
match results, never amounts, titles or IDs. If anything other than the report shows up (a check
page, a captcha), the script stops with a screenshot: it never tries to get around it.

Usage:
  uv run python spikes/fab_playwright.py login
  uv run python spikes/fab_playwright.py fetch --headless
  uv run python spikes/fab_playwright.py compare
"""

import argparse
import json
import sqlite3
import sys
import time
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import Response, sync_playwright

PROFILE_DIR = Path("data/private/browser/fab")
OUT_DIR = Path("data/private/fab/spike")
DB_PATH = Path("data/private/sales.db")
PAGE = "https://www.fab.com/portal/analytics/reports/sales"
REPORT_API = "https://www.fab.com/i/portal/sales/reports"
LICENSES_API = "https://www.fab.com/i/taxonomy/licenses"
LOGIN_TIMEOUT_S = 600
START, END = "2026-01-01", "2026-11-22"  # covered by the CSV already in the database


def shape(value, depth=0):
    if isinstance(value, dict) and depth < 6:
        return {k: shape(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return {"list": len(value), "item": shape(value[0], depth + 1) if value else None}
    return type(value).__name__


def open_context(p, headless: bool):
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(PROFILE_DIR), channel="chrome", headless=headless, viewport={"width": 1400, "height": 900}
    )


def visit(page, url: str, timeout_s: float, submit: bool) -> dict:
    """Open the report page, optionally click Submit, return what the page loaded by itself."""
    seen: dict[str, list[Response]] = {"report": [], "licenses": []}

    def on_response(r: Response) -> None:
        if r.url.startswith(REPORT_API):
            seen["report"].append(r)
        elif r.url.startswith(LICENSES_API):
            seen["licenses"].append(r)

    page.on("response", on_response)
    page.goto(url, wait_until="domcontentloaded")
    deadline = time.monotonic() + timeout_s
    clicked = False
    while time.monotonic() < deadline:
        if submit and not clicked and "/portal/analytics/reports/sales" in page.url:
            button = page.get_by_role("button", name="Submit")
            if button.count() and button.first.is_enabled():
                button.first.click()
                clicked = True
        if any(r.status == 200 for r in seen["report"]) and any(r.status == 200 for r in seen["licenses"]):
            break
        page.wait_for_timeout(500)
    page.remove_listener("response", on_response)
    report = next((r for r in seen["report"] if r.status == 200), None)
    licenses = next((r for r in seen["licenses"] if r.status == 200), None)
    return {
        "final_url": page.url.split("?")[0],
        "title": page.title(),
        "report_url": report.url.replace(REPORT_API, "") if report else None,
        "report": report.json() if report else None,
        "licenses": licenses.json() if licenses else None,
        "statuses": sorted({r.status for r in seen["report"]}),
    }


def screenshot(page, name: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{name}.png"
    page.screenshot(path=str(path))
    return path


def cmd_login() -> int:
    with sync_playwright() as p:
        context = open_context(p, headless=False)
        page = context.pages[0] if context.pages else context.new_page()
        print(f"Okno Chromu je otevřené. Přihlas se na Fab (máš {LOGIN_TIMEOUT_S // 60} minut).")
        print("Až se ukáže stránka Reports, skript klikne na Submit, pozná data a okno zavře.")
        try:
            result = visit(page, PAGE, LOGIN_TIMEOUT_S, submit=True)
        except Exception as exc:  # window closed by hand, or the login flow closed the tab
            if "closed" not in str(exc):
                raise
            print("Okno (nebo karta) se zavřelo dřív, než se načetl report. Zkus to znovu a okno nech otevřené;")
            print("skript ho zavře sám.")
            return 1
        context.close()
    ok = result["report"] is not None
    print("Přihlášení OK, report se načetl." if ok else f"Nepodařilo se, stránka skončila na {result['final_url']}.")
    return 0 if ok else 1


def cmd_fetch(headless: bool) -> int:
    mode = "headless" if headless else "s oknem"
    started = time.monotonic()
    with sync_playwright() as p:
        context = open_context(p, headless=headless)
        page = context.pages[0] if context.pages else context.new_page()
        # question 3: does the page take the period from its URL?
        url = f"{PAGE}?start_date={START}&end_date={END}&group_by=day"
        result = visit(page, url, 45, submit=True)
        if result["report"] is None:
            shot = screenshot(page, f"fetch_{'headless' if headless else 'headed'}")
            context.close()
            print(f"[{mode}] Report nezachycen. Stránka: {result['final_url']} ({result['title']!r}),")
            print(f"  statusy API: {result['statuses']}. Screenshot: {shot}")
            return 1
        context.close()
    elapsed = time.monotonic() - started
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "report.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    period_from_url = f"start_date={START}" in result["report_url"] and f"end_date={END}" in result["report_url"]
    print(f"[{mode}] OK za {elapsed:.1f} s, uloženo do {out}")
    print(f"  období z URL stránky převzato: {'ano' if period_from_url else 'ne'}")
    print(f"  řádků reportu: {len(result['report'])}")
    print("  report:", json.dumps(shape(result["report"])))
    print("  licence:", json.dumps(shape(result["licenses"])))
    return 0


def cmd_compare() -> int:
    data = json.loads((OUT_DIR / "report.json").read_text(encoding="utf-8"))
    results = data["licenses"]["results"]
    keys = sorted(results[0].keys()) if results else []
    print("klíče licence:", keys)
    id_field = next((k for k in ("uid", "id", "licenseId") if k in keys), None)
    name_field = next((k for k in ("name", "title", "label") if k in keys), None)
    if not id_field or not name_field:
        print("Nevím, které pole je ID a které název licence; doplnit podle klíčů výše.")
        return 1
    names = {r[id_field]: r[name_field] for r in results}

    rows = data["report"]
    period = rows and data["report_url"] and f"start_date={START}" in data["report_url"]
    if not period:
        print("Report není za období START–END, porovnání by nemělo smysl.")
        return 1
    from_json: dict[str, tuple[int, int]] = {}
    unknown_license = 0
    for row in rows:
        license_name = names.get(row["licenseId"])
        if license_name is None:
            unknown_license += 1
            continue
        base = int(Decimal(str(row["basePrice"])) * 100)
        key = f"{row['createdAt']}|Fab|{row['listingTitle']}|{license_name}|{base}"
        from_json[key] = (int(row["netUnits"]), int(Decimal(str(row["netSales"])) * 100))

    conn = sqlite3.connect(DB_PATH)
    in_db = {
        ext: (qty, gross)
        for ext, qty, gross in conn.execute(
            "SELECT external_id, quantity, gross_cents FROM sales WHERE marketplace = 'fab'"
        )
        if START <= ext[:10] <= END
    }
    only_json = from_json.keys() - in_db.keys()
    only_db = in_db.keys() - from_json.keys()
    both = from_json.keys() & in_db.keys()
    differ = [k for k in both if from_json[k] != in_db[k]]
    print(f"řádků JSON {len(from_json)} (neznámá licence {unknown_license}), v DB z CSV {len(in_db)}")
    print(f"shodný klíč {len(both)}, z toho jiné kusy/částka {len(differ)}")
    print(f"jen v JSON {len(only_json)}, jen v DB {len(only_db)}")
    for k in sorted(only_json)[:5]:
        print("  jen v JSON, tvar klíče:", k.split("|")[0], "| licence", k.split("|")[3])
    for k in sorted(only_db)[:5]:
        print("  jen v DB, tvar klíče:", k.split("|")[0], "| licence", k.split("|")[3])
    ok = not only_json and not only_db and not differ and not unknown_license
    print("VÝSLEDEK:", "klíče sedí 1:1" if ok else "NESEDÍ")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["login", "fetch", "compare"])
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    if args.command == "login":
        return cmd_login()
    if args.command == "fetch":
        return cmd_fetch(args.headless)
    return cmd_compare()


if __name__ == "__main__":
    sys.exit(main())
