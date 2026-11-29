"""Economic health check: indicators read like vital signs, each Clear / Watch / Warning.

Every rule is written out here and shown on the page. Nothing is a forecast; each light says
"this measure is in the zone that has come before past downturns, go look", or not.

Data (all free, official or openly licensed):
  FRED, St. Louis Fed (CSV, no key)    VIX, Treasury yield spreads, CPI, consumer sentiment,
                                       Sahm rule, jobless claims, info-processing investment,
                                       S&P 500 / Nasdaq / Dow daily closes (used only to compute
                                       RSI, MACD and Bollinger readings; index levels are not shown)
  US Census Bureau, construction       private data center construction spending (xlsx)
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
               {"points": spark(p), "bands": [0], "fmt": ".2f"}, {"m": {"inverted_days_2y": inverted_days}})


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
               {"points": spark(avg), "fmt": ".0f"}, {"m": {"rise_pct": round(rise, 1)}})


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
               {"points": spark(g), "bands": [0, 15], "fmt": ".1f"}, {"m": {"peak_2y": round(prev_peak, 1)}})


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
               pts[-1][0], {"points": spark(pts), "fmt": ".0f", "scale": 0.001},
               {"m": {"growth": round(growth, 1), "peak_growth_2y": round(max(x for _, x in g[-24:]), 1)}})


def housing(f, now):
    p = fred(f, "HOUST", now, 4)
    g = yoy(p)
    v = g[-1][1]
    st = WARN if v <= -20 else WATCH if v <= -10 else CLEAR
    return ind("housing", "Housing starts", st, round(p[-1][1]), "k/yr",
               f"{p[-1][1]:.0f}k a year, {v:+.0f}% vs. a year ago",
               "Clear above -10% a year · Watch -10% to -20% · Warning -20% or worse",
               "Added by me. Housing is the most rate-sensitive part of the economy, so it usually turns down first "
               "when borrowing gets expensive. Steep drops came before the 1990 and 2008 recessions; a 2022–23 drop "
               "did not lead to one, so it is an early warning, not proof.",
               "Census via FRED", "https://fred.stlouisfed.org/series/HOUST", g[-1][0],
               {"points": spark(g), "bands": [-20, -10], "fmt": ".0f"}, {"m": {"yoy": round(v, 1)}})


def temp_help(f, now):
    p = fred(f, "TEMPHELPS", now, 4)
    g = yoy(p)
    v = g[-1][1]
    st = WARN if v <= -8 else WATCH if v <= -3 else CLEAR
    return ind("temp_help", "Temp-agency jobs", st, round(p[-1][1] / 1000, 2), "M jobs",
               f"{p[-1][1] / 1000:.2f}M jobs, {v:+.1f}% vs. a year ago",
               "Clear above -3% a year · Watch -3% to -8% · Warning -8% or worse",
               "Added by me. Temp workers are the cheapest to let go, so companies cut them before permanent staff. "
               "Temp jobs have usually started falling well before recessions. They have also been sliding since 2022 "
               "partly for structural reasons, which weakens the signal now.",
               "BLS via FRED", "https://fred.stlouisfed.org/series/TEMPHELPS", g[-1][0],
               {"points": spark(g), "bands": [-8, -3], "fmt": ".1f"}, {"m": {"yoy": round(v, 1)}})


def fed_direction(f, now):
    p = fred(f, "DFF", now, 1.2)
    v = p[-1][1]
    ago = next(x for d, x in reversed(p) if d <= (now - timedelta(days=182)).date().isoformat())
    chg = v - ago
    word = "cutting" if chg <= -0.2 else "hiking" if chg >= 0.2 else "on hold"
    return ind("fed", "Fed funds rate (direction)", CONTEXT, round(v, 2), "%",
               f"{v:.2f}%, {chg:+.2f} pts in 6 months: {word}", "Context only; feeds the if-then rules",
               "The Fed's overnight rate, which sets the floor for most borrowing costs.",
               "Federal Reserve via FRED", "https://fred.stlouisfed.org/series/DFF", p[-1][0],
               {"points": spark(p), "fmt": ".2f"}, {"m": {"chg_6m": round(chg, 2), "trend": word}})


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



# ── if-then inferences ─────────────────────────────────────────────────────
# Each rule: a plain IF built from the lights above, a THEN, the history it rests on, and its weak spot.
# "on" = the IF is true today, "near" = one step away, "off" = not true, "no_data" = an input is missing.

def _rule(id_, if_, then, history, caveat, state, evidence):
    return {"id": id_, "if": if_, "then": then, "history": history, "caveat": caveat, "state": state,
            "evidence": evidence}


def inferences(by: dict) -> list[dict]:
    def g(i, k=None):
        x = by.get(i)
        if not x or x.get("stale"):
            return None
        return x["value"] if k is None else x.get("m", {}).get(k)

    out = []
    c3m, inv = g("t10y3m"), g("t10y3m", "inverted_days_2y")
    trend = g("fed", "trend")
    if c3m is None:
        out.append(_rule("curve_cuts", "", "", "", "", "no_data", "yield curve missing"))
    else:
        state = "on" if c3m < 0 else "near" if c3m < 0.25 else "off"
        out.append(_rule(
            "curve_cuts", "IF the 10-year Treasury yields less than the 3-month bill (inverted)",
            "THEN bond traders are betting on Fed rate cuts ahead, and the Fed has usually started cutting "
            "within about two years.",
            "First cut after the 10y–3m curve first inverted: about 6 months (mid-2000 → Jan 2001), "
            "about 20 months (Jan 2006 → Sep 2007), about 4 months (Mar 2019 → Jul 2019), about 23 months "
            "(Oct 2022 → Sep 2024).",
            "The curve shows what traders expect, not what the Fed must do. If inflation stays high the Fed can "
            "hold rates up anyway, as it did through 2023.",
            state, f"10y–3m is {c3m:+.2f} pts" + (f"; the Fed is {trend}" if trend else "")))
        state = "on" if c3m > 0 and (inv or 0) > 40 else "off"
        out.append(_rule(
            "uninversion", "IF the curve turns positive again after a long inversion",
            "THEN the recession-risk window is open: historically the downturn arrived soon after the "
            "un-inversion, not during the inversion.",
            "Bianco Research measured an average of 334 days from first inversion to recession, but only about "
            "66 days from un-inversion to recession (2001, 2007 and 2020 all followed this pattern).",
            "This cycle the curve first un-inverted in late 2024 and no recession had been declared as of "
            "mid-2026, so the 66-day average has already failed once this cycle.",
            state, f"positive at {c3m:+.2f} pts after {inv or 0} trading days inverted in the last 2 years"))

    cap, peak = g("ai_capex"), g("ai_capex", "peak_2y")
    dc, dcpeak = g("datacenters", "growth"), g("datacenters", "peak_growth_2y")
    if cap is None and dc is None:
        out.append(_rule("ai_bust", "", "", "", "", "no_data", "AI investment data missing"))
    else:
        falling = (cap is not None and cap < 0) or (dc is not None and dc < 0)
        slowing = (cap is not None and peak is not None and peak >= 15 and cap < peak - 10) or \
                  (dc is not None and dcpeak is not None and dcpeak >= 40 and dc < dcpeak / 2)
        state = "on" if falling else "near" if slowing else "off"
        out.append(_rule(
            "ai_bust", "IF AI build-out spending (tech investment or data center construction) stops growing "
                       "and starts shrinking",
            "THEN \"party over\" risk: the sectors that grew with it (chips, power, construction, equipment) lose "
            "their biggest customer, and with consumer sentiment already weak there may be little else carrying "
            "growth.",
            "The 2001 recession came as the late-1990s tech and telecom investment boom reversed; business "
            "investment fell while consumers kept spending.",
            "A slowdown from +90% to +20% is still growth. The warning is shrinking, not slowing; companies can "
            "also shift spending to chips and servers, which the construction number does not count.",
            state, "; ".join(x for x in [f"tech investment {cap:+.1f}%/yr (2-yr peak {peak:+.0f}%)" if cap is not None else "",
                                         f"data centers {dc:+.0f}%/yr (2-yr peak {dcpeak:+.0f}%)" if dc is not None else ""] if x)))

    sahm_v, claims_r = g("sahm"), g("claims", "rise_pct")
    if sahm_v is not None:
        state = "on" if sahm_v >= 0.5 else "near" if sahm_v >= 0.3 or (claims_r or 0) >= 15 else "off"
        out.append(_rule(
            "jobs_crack", "IF the Sahm rule hits 0.50 (and layoff claims are climbing)",
            "THEN a recession has probably already started; this signal confirms, it does not predict far ahead.",
            "The Sahm rule reached 0.50 early in every US recession since 1970.",
            "It tripped in August 2024 with no recession following at the time, partly because more people "
            "were joining the workforce, not because of layoffs.",
            state, f"Sahm {sahm_v:.2f}" + (f"; claims {claims_r:+.0f}% off their 52-week low" if claims_r is not None else "")))

    infl, sent = g("cpi"), g("sentiment")
    if infl is not None:
        hot = infl > 4
        state = "on" if hot and c3m is not None and c3m < 0.5 and trend != "hiking" else "near" if infl > 3 else "off"
        out.append(_rule(
            "fed_boxed", "IF inflation is above 4% while the curve is flat or inverted",
            "THEN the Fed is boxed in: cutting risks more inflation, holding risks a slowdown. Expect fewer or "
            "slower cuts than the curve alone suggests.",
            "1970s stop-go policy, and 2022–23, when the Fed kept hiking despite an inverted curve.",
            "Core inflation (no food or energy) matters more to the Fed; a spike in energy prices alone often "
            "fades.",
            state, f"CPI {infl:.1f}%" + (f", curve {c3m:+.2f} pts" if c3m is not None else "")))
        if sent is not None:
            state = "on" if infl > 4 and sent < 60 else "near" if infl > 3 and sent < 70 else "off"
            out.append(_rule(
                "stagflation", "IF prices are rising fast (CPI over 4%) AND households feel poor (sentiment under 60)",
                "THEN stagflation risk: people cut spending because their money buys less, which slows growth "
                "while prices stay high, the worst mix for stocks and bonds at once.",
                "1974–75 and 1980 combined high inflation and collapsing sentiment with recessions.",
                "Sentiment has been very low since 2022 without a recession; people complain about prices but "
                "keep spending while they have jobs. Watch jobless claims to see if mood becomes behavior.",
                state, f"CPI {infl:.1f}%, sentiment {sent:.0f}"))

    hs, th = g("housing", "yoy"), g("temp_help", "yoy")
    if hs is not None and th is not None:
        n = (hs <= -10) + (th <= -3)
        out.append(_rule(
            "early_movers", "IF housing starts AND temp-agency jobs are both falling",
            "THEN the rate-sensitive and easiest-to-cut corners of the economy are already contracting; the "
            "broader job market tends to follow within months.",
            "Both turned down ahead of the 1990, 2001 and 2008 recessions.",
            "Both also fell in 2022–23 without a recession, and temp jobs have been sliding since 2022 partly "
            "for structural reasons.",
            "on" if n == 2 else "near" if n == 1 else "off", f"housing starts {hs:+.0f}%/yr, temp jobs {th:+.1f}%/yr"))

    vx = g("vix")
    nas = (by.get("tech_nasdaqcom") or {}).get("status")
    if vx is not None:
        state = "on" if vx >= 30 and nas == WARN else "near" if vx >= 25 or nas == WARN else "off"
        out.append(_rule(
            "fear_trend", "IF the VIX is above 30 AND the index is in a weekly downtrend",
            "THEN the market is in a stress selloff. Spikes above 30 have usually faded within weeks to months; "
            "the ones that lasted came with recessions.",
            "Short spikes: 2011, 2015, 2018, 2022. Long stretches above 30: 2008–09 and 2020.",
            "Whether it fades depends on the jobs data. Check the Sahm and claims lights before reading a spike "
            "as the start of something bigger.",
            state, f"VIX {vx:.1f}; Nasdaq weekly light: {nas or 'n/a'}"))

    if trend == "cutting":
        weak = sum(1 for i in ("sahm", "claims", "housing", "temp_help") if (by.get(i) or {}).get("status") in (WATCH, WARN))
        out.append(_rule(
            "why_cutting", "IF the Fed is cutting rates",
            "THEN ask why. Cuts into a healthy economy (insurance cuts) have tended to lift stocks; cuts forced "
            "by a weakening job market have come before the worst of the declines.",
            "1995, 1998 and 2019 were insurance cuts. In 2001 and 2007 stocks kept falling after the Fed "
            "started cutting. A CFA Institute study found the Fed started cutting after stocks had already "
            "peaked in 10 of 12 cycles.",
            "This rule only sorts the cut by its likely cause; the job lights decide which kind it is.",
            "on" if weak >= 2 else "near" if weak == 1 else "off",
            f"Fed cutting; {weak} of 4 job/housing lights are yellow or red"))
    order = {"on": 0, "near": 1, "off": 2, "no_data": 3}
    return sorted((r for r in out if r["state"] != "no_data"), key=lambda r: order[r["state"]])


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
        ("housing", lambda: housing(fetcher, now)),
        ("temp_help", lambda: temp_help(fetcher, now)),
        ("fed", lambda: fed_direction(fetcher, now)),
        ("tech_sp500", lambda: technicals(fetcher, now, "SP500", "S&P 500")),
        ("tech_nasdaqcom", lambda: technicals(fetcher, now, "NASDAQCOM", "Nasdaq")),
        ("tech_djia", lambda: technicals(fetcher, now, "DJIA", "Dow")),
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
            "indicators": out, "errors": errors, "inferences": inferences({i["id"]: i for i in out})}
    status = "ok" if not errors else ("degraded" if out else "failing")
    health = {"id": "recession", "name": "Economic health indicators", "group": "markets", "status": status,
              "strategy": "fred_csv+census+economist", "items_found": len(out), "new_items": 0,
              "message": f"{len(out)} indicators, {counts[WARN]} red / {counts[WATCH]} yellow" +
                         (f"; errors: {'; '.join(errors)[:200]}" if errors else ""),
              "last_checked": now.isoformat(timespec="seconds")}
    return data, health
