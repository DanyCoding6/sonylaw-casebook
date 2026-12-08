"""Foreign money into pounds, at OANDA rates (the rates the Home Office uses for financial requirements).

Every conversion is stored with its rate, date and where the rate came from, so a figure in a letter
or form can always be traced. Where the rate can't be fetched automatically, staff type in the rate shown
on OANDA's converter and Vellum keeps that too.

Sources tried, in order:
  1. A rate already saved for that currency and date (by Vellum or by a person).
  2. OANDA's Exchange Rates API, if the firm has a key (Settings > OANDA key; a paid OANDA product).
  3. The public feed behind OANDA's own currency converter page. It isn't a documented API, so it may stop
     working; if it does, Vellum asks for the rate instead of guessing.
"""
import datetime
import json
import os
import urllib.parse
import urllib.request

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS fx_rates (
  id INTEGER PRIMARY KEY, currency TEXT NOT NULL, rate_date TEXT NOT NULL, gbp_per_unit REAL NOT NULL,
  source TEXT, entered_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(currency, rate_date)
);
"""

NAMES = {"BDT": "Bangladeshi taka", "PKR": "Pakistani rupee", "INR": "Indian rupee", "NGN": "Nigerian naira",
         "GHS": "Ghanaian cedi", "USD": "US dollar", "EUR": "Euro", "AED": "UAE dirham", "SAR": "Saudi riyal",
         "TRY": "Turkish lira", "LKR": "Sri Lankan rupee", "NPR": "Nepalese rupee", "PHP": "Philippine peso",
         "CNY": "Chinese yuan", "KES": "Kenyan shilling", "ZAR": "South African rand", "ERN": "Eritrean nakfa",
         "ETB": "Ethiopian birr", "IRR": "Iranian rial", "AFN": "Afghan afghani", "IQD": "Iraqi dinar",
         "EGP": "Egyptian pound", "MAD": "Moroccan dirham", "CAD": "Canadian dollar", "AUD": "Australian dollar"}


def init():
    with db.tx() as c:
        c.executescript(SCHEMA)


def converter_link(currency: str, on: str) -> str:
    return ("https://www.oanda.com/currency-converter/en/?" +
            urllib.parse.urlencode({"from": currency.upper(), "to": "GBP", "amount": 1, "date": on}))


def _get_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Vellum", **(headers or {})})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode())


def _fetch(currency: str, on: str):
    """(gbp_per_unit, source) or None."""
    day = datetime.date.fromisoformat(on)
    start = (day - datetime.timedelta(days=4)).isoformat()
    key = db.setting("oanda_api_key") or os.environ.get("OANDA_API_KEY", "")
    if key:
        try:
            j = _get_json("https://exchange-rates.oanda.com/v2/rates/spot.json?" + urllib.parse.urlencode(
                {"base": currency, "quote": "GBP", "date_time": on}), {"Authorization": f"Bearer {key}"})
            q = (j.get("quotes") or [])[0]
            mid = (float(q["bid"]) + float(q["ask"])) / 2 if q.get("bid") and q.get("ask") else float(q["midpoint"])
            return mid, "OANDA Exchange Rates API"
        except Exception:
            pass
    try:
        j = _get_json("https://fxds-public-exchange-rates-api.oanda.com/cc-api/currencies?" + urllib.parse.urlencode(
            {"base": currency, "quote": "GBP", "data_type": "general_currency_pair", "start_date": start, "end_date": on}))
        rows = [r for r in j.get("response", []) if r.get("close_time", "")[:10] <= on]
        if rows:
            r = max(rows, key=lambda r: r["close_time"])
            mid = (float(r["average_bid"]) + float(r["average_ask"])) / 2
            return mid, f"OANDA converter, average rate for {r['close_time'][:10]}"
    except Exception:
        pass
    return None


def rate(currency: str, on: str | None = None, user: str = "Vellum"):
    """Returns {currency, date, gbp_per_unit, source} or {currency, date, needed: True, link} if unknown."""
    currency = currency.upper().strip()
    on = on or datetime.date.today().isoformat()
    if currency == "GBP":
        return {"currency": "GBP", "date": on, "gbp_per_unit": 1.0, "source": "pounds"}
    r = db.one("SELECT * FROM fx_rates WHERE currency=? AND rate_date=?", currency, on)
    if r:
        return {"currency": currency, "date": on, "gbp_per_unit": r["gbp_per_unit"], "source": r["source"]}
    got = _fetch(currency, on)
    if got:
        db.run("INSERT OR IGNORE INTO fx_rates(currency, rate_date, gbp_per_unit, source, entered_by) VALUES (?,?,?,?,?)",
               currency, on, got[0], got[1], user)
        return {"currency": currency, "date": on, "gbp_per_unit": got[0], "source": got[1]}
    return {"currency": currency, "date": on, "needed": True, "link": converter_link(currency, on)}


def save_rate(currency: str, on: str, gbp_per_unit: float, user: str):
    if gbp_per_unit <= 0:
        raise ValueError("Enter the rate shown on OANDA")
    db.run("""INSERT INTO fx_rates(currency, rate_date, gbp_per_unit, source, entered_by) VALUES (?,?,?,?,?)
              ON CONFLICT(currency, rate_date) DO UPDATE SET gbp_per_unit=excluded.gbp_per_unit,
              source=excluded.source, entered_by=excluded.entered_by""",
           currency.upper(), on, gbp_per_unit, f"OANDA converter, typed in by {user}", user)


def convert(amount: float, currency: str, on: str | None = None, user: str = "Vellum"):
    r = rate(currency, on, user)
    if r.get("needed"):
        return r
    gbp = round(amount * r["gbp_per_unit"], 2)
    return {**r, "amount": amount, "gbp": gbp,
            "text": f"{amount:,.2f} {r['currency']} = £{gbp:,.2f} (OANDA rate {r['gbp_per_unit']:.6f} £ per {r['currency']} "
                    f"on {r['date']}; {r['source']})"}


RULE = """Money in other currencies: always give the amount in pounds as well. Use the OANDA rate (the rate the Home
Office uses), for the date that matters: normally the date of the application, or today if it hasn't been made.
Use the convert_currency tool where you have it; never use another source or a remembered rate. Show the original
amount, the rate, its date and source, and the pounds figure, e.g. "৳1,250,000 BDT = £8,412.50 (OANDA, 8 Dec 2026)".
If no rate is available, write [CHECK: OANDA rate for <currency> on <date>] instead of guessing."""
