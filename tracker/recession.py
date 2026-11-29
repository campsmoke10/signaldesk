"""Economic health check: indicators read like vital signs, each Clear / Watch / Warning.

Every rule is written out here and shown on the page. Nothing is a forecast; each light says
"this measure is in the zone that has come before past downturns, go look", or not.

Data (all free, official or openly licensed):
  FRED, St. Louis Fed (CSV, no key)    VIX, Treasury yield spreads, CPI, consumer sentiment,
                                       Sahm rule, jobless claims, info-processing investment,
                                       S&P 500 / Nasdaq / Dow daily closes (used only to compute
                                       RSI, MACD and Bollinger readings; index levels are not shown)
  US Census Bureau, construction       private data center construction spending (xlsx)
  The Economist, Big Mac index         currency valuation (CC BY 4.0), shown as context only
"""
from __future__ import annotations

import csv
import io
import os
import json
from datetime import date, datetime, timedelta

from .fetch import FetchError, Fetcher

CLEAR, WATCH, WARN, CONTEXT = "clear", "watch", "warning", "context"


# ── data access ────────────────────────────────────────────────────────────

def fred(fetcher: Fetcher, series: str, now: datetime, years: float) -> list[tuple[str, float]]:
    start = (now - timedelta(days=int(365 * years))).date().isoformat()
    try:
        text = fetcher.get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}").text
        rows = list(csv.reader(io.StringIO(text)))[1:]
        pts = [(r[0], float(r[1])) for r in rows if len(r) > 1 and r[1] not in ("", ".")]
    except Exception:
        key = os.environ.get("FRED_API_KEY", "").strip()
        if not key:
            raise
        try:
            d = json.loads(fetcher.get(f"https://api.stlouisfed.org/fred/series/observations?series_id={series}"
                                       f"&api_key={key}&file_type=json&observation_start={start}").text)
        except FetchError as e:
            raise FetchError(e.kind, e.detail.replace(key, "***"))
        pts = [(o["date"], float(o["value"])) for o in d["observations"] if o["value"] not in ("", ".")]
    if not pts:
        raise ValueError(f"{series}: no observations")
    return pts


def spark(pts: list, n: int = 120) -> list:
    """Thin a series to about n points for the little chart."""
    step = max(1, -(-len(pts) // n))     # ceiling division
    out = pts[::step]
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return [[d, round(v, 3)] for d, v in out]


def yoy(pts: list, lag: int = 12) -> list:
    return [(pts[i][0], (pts[i][1] / pts[i - lag][1] - 1) * 100) for i in range(lag, len(pts)) if pts[i - lag][1]]


def weekly(pts: list) -> list:
    """Last close of each ISO week."""
    out = {}
    for d, v in pts:
        y, w, _ = date.fromisoformat(d).isocalendar()
        out[(y, w)] = (d, v)
    return [out[k] for k in sorted(out)]


def ema(vals: list[float], n: int) -> list[float]:
    k, out = 2 / (n + 1), []
    for v in vals:
        out.append(v if not out else v * k + out[-1] * (1 - k))
    return out


def rsi(vals: list[float], n: int = 14) -> list[float]:
    """Wilder's RSI."""
    gains = [max(0, b - a) for a, b in zip(vals, vals[1:])]
    losses = [max(0, a - b) for a, b in zip(vals, vals[1:])]
    if len(gains) < n:
        return []
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out = [100 - 100 / (1 + ag / al) if al else 100.0]
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out.append(100 - 100 / (1 + ag / al) if al else 100.0)
    return out


# ── the indicators ─────────────────────────────────────────────────────────

def ind(id_, label, status, value, unit, reading, rule, why, source, src_url, as_of, chart=None, extra=None):
    d = {"id": id_, "label": label, "status": status, "value": value, "unit": unit, "reading": reading,
         "rule": rule, "why": why, "source": source, "source_url": src_url, "as_of": as_of}
    if chart:
        d["chart"] = chart
    if extra:
        d.update(extra)
    return d


def vix(f, now):
    p = fred(f, "VIXCLS", now, 1.2)
    v = p[-1][1]
    st = WARN if v >= 30 else WATCH if v >= 20 else CLEAR
    return ind("vix", "VIX (fear gauge)", st, round(v, 1), "", f"{v:.1f}: " +
               ("high fear" if st == WARN else "elevated nerves" if st == WATCH else "calm market"),
               "Clear under 20 · Watch 20–30 · Warning 30+",
               "Expected 30-day swings in the S&P 500, priced from options. Spikes come with selloffs; it spent long "
               "stretches above 30 during the 2008 and 2020 recessions.",
               "CBOE via FRED", "https://fred.stlouisfed.org/series/VIXCLS", p[-1][0],
               {"points": spark(p), "bands": [20, 30], "fmt": ".1f"})


def curve(f, now, series, label):
    p = fred(f, series, now, 3)
    v = p[-1][1]
    two_years = [x for d, x in p if d >= (now - timedelta(days=730)).date().isoformat()]
    inverted_days = sum(1 for x in two_years if x < 0)
    if v < 0:
        st, txt = WARN, f"{v:+.2f} pts: inverted (short rates above long)"
    elif inverted_days > 40:
        st, txt = WATCH, f"{v:+.2f} pts: back above zero after {inverted_days} trading days inverted in 2 years"
    else:
        st, txt = CLEAR, f"{v:+.2f} pts: normal slope"
    return ind(series.lower(), label, st, round(v, 2), "pts", txt,
               "Warning below 0 · Watch if positive again after a long inversion (recessions have often started "
               "after the curve un-inverts) · Clear otherwise",
               "When the 10-year Treasury pays less than shorter bonds, lenders expect rate cuts ahead, usually "
               "because they expect a slowdown. The 10y–3m curve inverted before each of the 8 "
               "recessions since 1968, but the lead time has run from months to about two years, so it says "
               "'conditions are ripe', not 'when'.",
               "US Treasury via FRED", f"https://fred.stlouisfed.org/series/{series}", p[-1][0],
               {"points": spark(p), "bands": [0], "fmt": ".2f"})


def cpi(f, now):
    head, core = fred(f, "CPIAUCSL", now, 4), fred(f, "CPILFESL", now, 4)
    h, c = yoy(head), yoy(core)
    v, cv = h[-1][1], c[-1][1]
    st = WARN if v > 4 or v < 0 else WATCH if v > 3 or v < 1 else CLEAR
    return ind("cpi", "Inflation (CPI, year over year)", st, round(v, 1), "%",
               f"{v:.1f}% headline, {cv:.1f}% core (no food or energy)",
               "Clear 1–3% · Watch 3–4% or under 1% · Warning above 4% or below 0 (falling prices)",
               "High inflation forces the Fed to keep rates high, which squeezes borrowers; falling prices usually "
               "mean demand is collapsing. The Fed targets about 2%.",
               "BLS via FRED", "https://fred.stlouisfed.org/series/CPIAUCSL", h[-1][0],
               {"points": spark(h), "bands": [1, 3, 4], "fmt": ".1f"})


def sentiment(f, now):
    p = fred(f, "UMCSENT", now, 6)
    v = p[-1][1]
    st = WARN if v < 60 else WATCH if v < 80 else CLEAR
    return ind("sentiment", "Consumer sentiment (U. Michigan)", st, round(v, 1), "",
               f"{v:.1f} (long-run average is about 85)",
               "Clear 80+ · Watch 60–80 · Warning under 60",
               "How households feel about their finances and the economy. Consumer spending is about two-thirds of "
               "GDP. Sentiment can stay low for long stretches without a recession (2022 was a record low), so read it "
               "with the job numbers. The Conference Board's Consumer Confidence Index is paid data, so this free "
               "Michigan survey stands in for it; FRED posts it about a month late.",
               "University of Michigan via FRED", "https://fred.stlouisfed.org/series/UMCSENT", p[-1][0],
               {"points": spark(p), "bands": [60, 80], "fmt": ".0f"})


def sahm(f, now):
    p = fred(f, "SAHMREALTIME", now, 4)
    v = p[-1][1]
    st = WARN if v >= 0.5 else WATCH if v >= 0.3 else CLEAR
    return ind("sahm", "Sahm rule (unemployment trigger)", st, round(v, 2), "pts",
               f"{v:.2f}: unemployment's 3-month average is {v:.2f} pts above its 12-month low",
               "Clear under 0.30 · Watch 0.30–0.49 · Warning 0.50+",
               "Added by me, not on your list: it is one of the best-tested real-time recession signals. It has hit "
               "0.50 early in every US recession since 1970; it also tripped in August 2024 without a recession "
               "following at the time, which is why it is one light among several.",
               "Claudia Sahm / BLS via FRED", "https://fred.stlouisfed.org/series/SAHMREALTIME", p[-1][0],
               {"points": spark(p), "bands": [0.3, 0.5], "fmt": ".2f"})


def claims(f, now):
    p = fred(f, "ICSA", now, 2)
    avg = [(p[i][0], sum(x for _, x in p[i - 3:i + 1]) / 4) for i in range(3, len(p))]
    v = avg[-1][1]
    low = min(x for _, x in avg[-52:])
    rise = (v / low - 1) * 100
    st = WARN if rise >= 30 else WATCH if rise >= 15 else CLEAR
    return ind("claims", "Jobless claims (4-week average)", st, round(v / 1000), "k",
               f"{v / 1000:.0f}k a week, {rise:+.0f}% vs. its 52-week low",
               "Clear under +15% from the year's low · Watch +15–30% · Warning +30%",
               "Added by me: the fastest-moving layoff gauge, weekly. A steady climb off the low tends to show up "
               "before the unemployment rate turns.",
               "Dept. of Labor via FRED", "https://fred.stlouisfed.org/series/ICSA", avg[-1][0],
               {"points": spark(avg), "fmt": ".0f"})


def ai_capex(f, now):
    p = fred(f, "A679RC1Q027SBEA", now, 6)
    g = yoy(p, 4)
    v = g[-1][1]
    prev_peak = max(x for _, x in g[-8:])
    if v < 0:
        st, txt = WARN, f"{v:+.1f}% a year: business tech investment is shrinking"
    elif v >= 15:
        st, txt = WATCH, f"{v:+.1f}% a year: boom pace"
    elif prev_peak >= 15 and v < prev_peak - 10:
        st, txt = WATCH, f"{v:+.1f}% a year: cooling fast from a {prev_peak:.0f}% peak"
    else:
        st, txt = CLEAR, f"{v:+.1f}% a year"
    return ind("ai_capex", "Business tech investment (AI build-out)", st, round(v, 1), "%", txt,
               "Watch at 15%+ growth (boom pace) or a drop of 10+ pts from a boom · Warning below 0",
               "Your AI-overbuild question. Private spending on computers, software and other information processing "
               "equipment, from GDP data, quarterly. A boom is not a warning by itself; the 2001 recession came as the "
               "dot-com era's tech spending boom reversed. So watch both the pace and a sudden slowdown.",
               "BEA via FRED", "https://fred.stlouisfed.org/series/A679RC1Q027SBEA", g[-1][0],
               {"points": spark(g), "bands": [0, 15], "fmt": ".1f"})


def datacenters(f, now, url):
    """Census private construction, seasonally adjusted, 'Data center' column."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(f.get_bytes(url)), read_only=True, data_only=True)
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    hdr_i, col = next(((i, j) for i, r in enumerate(rows[:40]) for j, c in enumerate(r)
                       if isinstance(c, str) and "data cent" in c.lower()), (None, None))
    if col is None:
        raise ValueError("no 'Data center' column (Census changed the file)")
    pts = []
    for r in rows[hdr_i + 1:]:
        d, v = r[0], r[col] if col < len(r) else None
        if isinstance(d, datetime) and isinstance(v, (int, float)):
            pts.append((d.date().isoformat(), float(v)))
        elif isinstance(d, str) and isinstance(v, (int, float)):
            try:
                pts.append((datetime.strptime(d.strip().rstrip("prp ").strip()[:8], "%b-%y").date().isoformat(), float(v)))
            except ValueError:
                pass
    pts.sort()
    if len(pts) < 14:
        raise ValueError("too few data center rows")
    g = yoy(pts)
    v, growth = pts[-1][1], g[-1][1]
    st = WARN if growth < 0 else WATCH if growth >= 40 else CLEAR
    return ind("datacenters", "Data center construction", st, round(v / 1000, 1), "$B/yr",
               f"${v / 1000:.1f}B annual rate, {growth:+.0f}% vs. a year ago",
               "Watch at 40%+ growth (froth) · Warning when it starts shrinking · Clear otherwise",
               "Added for the AI-overbuild question: the buildings only (servers and chips are not counted). When "
               "spending this concentrated turns down, the contractors, power and equipment makers that grew with it "
               "feel it first.",
               "US Census Bureau, construction spending", "https://www.census.gov/construction/c30/historical_data.html",
               pts[-1][0], {"points": spark(pts), "fmt": ".0f", "scale": 0.001})


def technicals(f, now, series, label):
    """Weekly RSI(14), MACD(12,26,9), Bollinger(20, 2σ) from daily closes. Levels are not published."""
    w = weekly(fred(f, series, now, 4))
    closes = [v for _, v in w]
    if len(closes) < 60:
        raise ValueError("not enough weeks")
    r = rsi(closes)
    macd = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    sig = ema(macd, 9)
    hist = [m - s for m, s in zip(macd, sig)]
    mid = sum(closes[-20:]) / 20
    sd = (sum((c - mid) ** 2 for c in closes[-20:]) / 20) ** 0.5
    pct_b = (closes[-1] - (mid - 2 * sd)) / (4 * sd) if sd else 0.5
    widths = []
    for i in range(20, len(closes) + 1):
        win = closes[i - 20:i]
        m = sum(win) / 20
        s = (sum((c - m) ** 2 for c in win) / 20) ** 0.5
        widths.append(4 * s / m * 100)
    width, squeeze = widths[-1], widths[-1] <= sorted(widths[-104:])[max(0, len(widths[-104:]) // 10 - 1)]
    cross_down = any(hist[-k - 1] > 0 >= hist[-k] for k in range(1, 5))
    flags = []
    rv = r[-1]
    if rv < 30:
        flags.append((WARN, f"RSI {rv:.0f}: oversold, a steep selloff is under way"))
    elif rv > 70:
        flags.append((WATCH, f"RSI {rv:.0f}: overbought, stretched after a strong run"))
    if macd[-1] < 0 and hist[-1] < 0:
        flags.append((WARN, "MACD below zero and below its signal: weekly downtrend"))
    elif cross_down:
        flags.append((WATCH, "MACD crossed below its signal in the last 4 weeks: momentum turning down"))
    if pct_b < 0:
        flags.append((WARN, "Closed below the lower Bollinger band"))
    elif pct_b > 1:
        flags.append((WATCH, "Closed above the upper Bollinger band: stretched"))
    if squeeze:
        flags.append((WATCH, "Bollinger bands at their narrowest in 2 years: a big move often follows"))
    st = WARN if any(s == WARN for s, _ in flags) else WATCH if flags else CLEAR
    since = len(w) - len(r)
    return ind(f"tech_{series.lower()}", f"{label}: weekly RSI · MACD · Bollinger", st, round(rv), "RSI",
               "; ".join(t for _, t in flags) or f"RSI {rv:.0f}, MACD {'above' if hist[-1] > 0 else 'below'} signal, "
               "inside the bands: no stress",
               "Warning: RSI under 30, MACD below zero and below signal, or a close under the lower band · "
               "Watch: RSI over 70, a fresh MACD cross down, a close over the upper band, or a 2-year band squeeze",
               "Chart signals of momentum and volatility for the whole index, weekly so daily noise drops out. "
               "They show what the market is doing, not why, and they flip often; use them to time a closer look, "
               "not to call a recession.",
               "FRED daily closes (computed here)", f"https://fred.stlouisfed.org/series/{series}", w[-1][0],
               {"points": [[w[since + i][0], round(x, 1)] for i, x in enumerate(r)][-104:], "bands": [30, 70],
                "fmt": ".0f"},
               {"detail": {"rsi": round(rv, 1), "macd_above_signal": hist[-1] > 0, "macd_above_zero": macd[-1] > 0,
                           "percent_b": round(pct_b, 2), "band_width_pct": round(width, 1), "squeeze": squeeze}})


def bigmac(f, now, url):
    rows = list(csv.DictReader(io.StringIO(f.get(url).text)))
    latest = max(r["date"] for r in rows)
    cur = {r["iso_a3"]: r for r in rows if r["date"] == latest}
    picks = [("EUZ", "Euro area"), ("CHN", "China"), ("JPN", "Japan"), ("GBR", "Britain"), ("MEX", "Mexico"),
             ("CAN", "Canada"), ("IND", "India"), ("BRA", "Brazil")]
    out = []
    for iso, name in picks:
        r = cur.get(iso)
        if r and r.get("USD_raw"):
            out.append({"country": name, "dollar_price": round(float(r["dollar_price"]), 2),
                        "vs_usd_pct": round(float(r["USD_raw"]) * 100)})
    us = cur.get("USA")
    return ind("bigmac", "Big Mac index (currency check)", CONTEXT,
               round(float(us["dollar_price"]), 2) if us else None, "$ US Big Mac",
               (f"A US Big Mac costs ${float(us['dollar_price']):.2f}; " +
                f"{sum(1 for o in out if o['vs_usd_pct'] < 0)} of {len(out)} big currencies look undervalued vs. the dollar")
               if us else "latest survey", "Context only, no light",
               "Pushback on this one: the Big Mac index measures whether currencies are over- or undervalued "
               "(burger-priced purchasing power parity), not recession risk. A dollar that buys far more burgers "
               "abroad than at home is strong, which helps importers and hurts US exporters. Published twice a year.",
               "The Economist Big Mac index, CC BY 4.0", "https://github.com/TheEconomist/big-mac-data", latest,
               None, {"table": out})


def collect(fetcher: Fetcher, cfg: dict, previous: dict, now: datetime) -> tuple[dict, dict]:
    jobs = [
        ("vix", lambda: vix(fetcher, now)),
        ("t10y3m", lambda: curve(fetcher, now, "T10Y3M", "Yield curve: 10-year minus 3-month")),
        ("t10y2y", lambda: curve(fetcher, now, "T10Y2Y", "Yield curve: 10-year minus 2-year")),
        ("cpi", lambda: cpi(fetcher, now)),
        ("sentiment", lambda: sentiment(fetcher, now)),
        ("sahm", lambda: sahm(fetcher, now)),
        ("claims", lambda: claims(fetcher, now)),
        ("ai_capex", lambda: ai_capex(fetcher, now)),
        ("datacenters", lambda: datacenters(fetcher, now, cfg.get("census_datacenter_url",
                                            "https://www.census.gov/construction/c30/xlsx/privsatime.xlsx"))),
        ("tech_sp500", lambda: technicals(fetcher, now, "SP500", "S&P 500")),
        ("tech_nasdaqcom", lambda: technicals(fetcher, now, "NASDAQCOM", "Nasdaq")),
        ("tech_djia", lambda: technicals(fetcher, now, "DJIA", "Dow")),
        ("bigmac", lambda: bigmac(fetcher, now, cfg.get("bigmac_url",
                                  "https://raw.githubusercontent.com/TheEconomist/big-mac-data/master/output-data/big-mac-full-index.csv"))),
    ]
    old = {i["id"]: i for i in previous.get("indicators", [])}
    out, errors = [], []
    for jid, fn in jobs:
        if jid in cfg.get("disable", []):
            continue
        try:
            out.append(fn())
        except Exception as e:      # keep yesterday's reading, marked stale
            errors.append(f"{jid}: {str(e)[:80]}")
            if jid in old:
                o = dict(old[jid])
                o["stale"] = True
                out.append(o)
    lit = [i for i in out if i["status"] != CONTEXT]
    counts = {s: sum(1 for i in lit if i["status"] == s) for s in (CLEAR, WATCH, WARN)}
    overall = WARN if counts[WARN] >= 3 else WATCH if counts[WARN] or counts[WATCH] >= 3 else CLEAR
    data = {"updated": now.isoformat(timespec="seconds"), "overall": overall, "counts": counts,
            "overall_rule": "Warning when 3+ lights are red · Watch when any light is red or 3+ are yellow · "
                            "otherwise Clear. Counting lights is a rule of thumb, not a model.",
            "indicators": out, "errors": errors}
    status = "ok" if not errors else ("degraded" if out else "failing")
    health = {"id": "recession", "name": "Economic health indicators", "group": "markets", "status": status,
              "strategy": "fred_csv+census+economist", "items_found": len(out), "new_items": 0,
              "message": f"{len(out)} indicators, {counts[WARN]} red / {counts[WATCH]} yellow" +
                         (f"; errors: {'; '.join(errors)[:200]}" if errors else ""),
              "last_checked": now.isoformat(timespec="seconds")}
    return data, health
