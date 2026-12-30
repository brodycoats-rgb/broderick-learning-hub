#!/usr/bin/env python3
"""Collects free official market figures for the Trading Desk Academy.

Runs from .github/workflows/market-data.yml. Uses only free sources that need
no password. If one source fails, the last good number is kept with its date.
Usage: market-update.py OUT.json [PREVIOUS.json]
"""
import csv, io, json, os, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone

UA = "BroderickLearningHub/1.0 (+https://github.com/brodycoats-rgb/broderick-learning-hub)"
LIMITS = {"spx": (500, 100000), "ma": (500, 100000), "off": (0, 95), "vix": (5, 150),
          "y10": (0, 25), "y2": (0, 25), "hy": (1, 40), "mort": (1, 25), "power": (0.05, 2)}


def get(url, data=None, tries=2, timeout=40):
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if data is not None:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
                return r.read().decode("utf-8-sig", "replace")
        except Exception:
            if n == tries - 1:
                raise
            time.sleep(4)


def us(d):
    return datetime.strptime(d.strip(), "%m/%d/%Y").date()


def cboe(name):
    rows = list(csv.reader(io.StringIO(get("https://cdn.cboe.com/api/global/us_indices/daily_prices/%s_History.csv" % name))))
    out = []
    for r in rows[1:]:
        try:
            out.append((us(r[0]), float(r[-1])))
        except (ValueError, IndexError):
            pass
    return sorted(out)


def yahoo(sym):
    u = "https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=1d&range=2y" % urllib.parse.quote(sym)
    r = json.loads(get(u))["chart"]["result"][0]
    pairs = zip(r["timestamp"], r["indicators"]["quote"][0]["close"])
    return sorted({datetime.fromtimestamp(t, timezone.utc).date(): float(c) for t, c in pairs if c is not None}.items())


def series(name, sym):
    """Newest of the two sources, so one stale file does not hold us back."""
    best = []
    for fn, arg in ((cboe, name), (yahoo, sym)):
        try:
            s = fn(arg)
            if len(s) > 210 and (not best or s[-1][0] > best[-1][0]):
                best = s
        except Exception as e:
            print("source failed:", fn.__name__, arg, repr(e)[:120], file=sys.stderr)
    if not best:
        raise RuntimeError("no source for " + name)
    return best


def point(s, i=-1):
    return {"v": round(s[i][1], 2), "d": s[i][0].isoformat()}


def with_week(s):
    p = point(s)
    old = [x for x in s if x[0] <= s[-1][0] - timedelta(days=7)]
    if old:
        p["w"] = round(old[-1][1], 2)
    return p


def stocks(v, prev):
    s = series("SPX", "^GSPC")
    v["spx"] = with_week(s)
    v["ma"] = {"v": round(sum(x[1] for x in s[-200:]) / 200, 2), "d": s[-1][0].isoformat()}
    high = max([x[1] for x in s] + [prev.get("high", {}).get("v", 0)])
    v["high"] = {"v": round(high, 2), "d": s[-1][0].isoformat()}
    v["off"] = {"v": round((1 - s[-1][1] / high) * 100, 1), "d": s[-1][0].isoformat()}


def fear(v, prev):
    v["vix"] = with_week(series("VIX", "^VIX"))


def treasury(v, prev):
    rows = []
    y = date.today().year
    for yr in (y, y - 1):
        u = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
             "%d/all?type=daily_treasury_yield_curve&field_tdr_date_value=%d&page&_format=csv" % (yr, yr))
        try:
            rows += list(csv.DictReader(io.StringIO(get(u))))
        except Exception as e:
            print("treasury year failed:", yr, repr(e)[:120], file=sys.stderr)
        if len(rows) > 10:
            break
    for key, col in (("y10", "10 Yr"), ("y2", "2 Yr")):
        s = sorted((us(r["Date"]), float(r[col])) for r in rows if r.get("Date") and r.get(col))
        v[key] = with_week(s)


def mortgage(v, prev):
    s = []
    for r in csv.DictReader(io.StringIO(get("https://www.freddiemac.com/pmms/docs/PMMS_history.csv"))):
        try:
            s.append((us(r["date"]), float(r["pmms30"])))
        except (ValueError, KeyError, TypeError):
            pass
    s.sort()
    v["mort"] = with_week(s)
    old = [x for x in s if x[0] <= s[-1][0] - timedelta(days=360)]
    if old:
        v["mort"]["y"] = old[-1][1]


CPI = {"CUUR0000SETB01": "Gasoline", "CUUR0000SA0E": "All energy", "CUUR0000SEHF01": "Electricity",
       "CUUR0000SAH1": "Shelter", "CUUR0000SA0": "Everything", "CUUR0000SEHF02": "Piped gas"}
POWER = "APU000072610"


def prices(v, prev):
    y = date.today().year
    r = json.loads(get("https://api.bls.gov/publicAPI/v1/timeseries/data/",
                       {"seriesid": list(CPI) + [POWER], "startyear": str(y - 2), "endyear": str(y)}))
    if r.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError(str(r.get("message"))[:150])
    got = {}
    for s in r["Results"]["series"]:
        got[s["seriesID"]] = {(int(x["year"]), int(x["period"][1:])): float(x["value"]) for x in s["data"]
                              if x["period"][0] == "M" and x["period"] != "M13" and x["value"].replace(".", "", 1).isdigit()}
    last = max(k for k in got["CUUR0000SA0"])
    ago = (last[0] - 1, last[1])
    out = {name: round((got[i][last] / got[i][ago] - 1) * 100, 1) for i, name in CPI.items()
           if last in got.get(i, {}) and ago in got.get(i, {})}
    if "Everything" in out and "Electricity" in out:
        v["cpi"] = {"v": out, "d": "%d-%02d-01" % last}
    p = got.get(POWER)
    if p:
        k = max(p)
        v["power"] = {"v": round(p[k], 3), "d": "%d-%02d-01" % k}


def credit(v, prev):
    """The St. Louis Fed often blocks this download. A free key fixes that, but is optional."""
    key, start = os.environ.get("FRED_API_KEY", "").strip(), (date.today() - timedelta(days=40)).isoformat()
    if key:
        q = urllib.parse.urlencode({"series_id": "BAMLH0A0HYM2", "api_key": key, "file_type": "json", "observation_start": start})
        try:
            obs = json.loads(get("https://api.stlouisfed.org/fred/series/observations?" + q))["observations"]
        except Exception:
            raise RuntimeError("the St. Louis Fed did not accept the request")  # never print the key
        rows = [(o["date"], o["value"]) for o in obs]
    else:
        rows = [r for r in csv.reader(io.StringIO(get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2&cosd=" + start, tries=1, timeout=25)))][1:]
    v["hy"] = with_week(sorted((date.fromisoformat(d), float(x)) for d, x in rows if x not in (".", "")))


def main(out, prev_path=None):
    try:
        prev = json.load(open(prev_path)).get("v", {}) if prev_path else {}
    except Exception:
        prev = {}
    v, ok, bad = {}, [], []
    for fn in (stocks, fear, treasury, mortgage, prices, credit):
        got = {}
        try:
            fn(got, prev)
            for k, x in got.items():
                if k in LIMITS and not LIMITS[k][0] <= x["v"] <= LIMITS[k][1]:
                    raise ValueError("%s looks wrong: %s" % (k, x["v"]))
            v.update({k: x for k, x in got.items() if x["d"] >= prev.get(k, {}).get("d", "")})
            ok.append(fn.__name__)
        except Exception as e:
            bad.append(fn.__name__)
            print("kept old numbers for", fn.__name__, "-", repr(e)[:200], file=sys.stderr)
    if not ok:
        sys.exit("Nothing could be fetched. The last good file stays in place.")
    json.dump({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "missed": bad, "v": {**prev, **v}},
              open(out, "w"), indent=1)
    print("updated:", ", ".join(ok), "| kept old:", ", ".join(bad) or "none")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
