"""Opportunity radar for the Take page: where official signals converge on a sector or a company.

Nothing here is a recommendation. Each company on the board is there because two or more separate,
sourced signal families point at it; each family and its rule are listed with it.

Signal families (each counts once):
  gov_money      a federal contract of $25M+ in the last 30 days (USAspending.gov)
  insiders       open-market purchases by insiders in the last 30 days (SEC Form 4, all companies)
  politicians    a member of Congress bought in the last 60 days (House disclosures); stronger with
                 committee overlap
  gov_mention    the company is named in a Congress transcript, report or official release (30 days)
  sector_heat    its sector maps to a theme that is heating up in the official-source feed
  trend          price above its 20- and 50-day averages, RSI 50–70 (Massive end-of-day data)
  volume         5-day average volume at least 1.5x its 20-day average

Also built here:
  sector board     sectors ranked by theme heat, market breadth and federal money, with their top players
  weekly movers    the week's biggest liquid gainers with rising volume, by sector
  politician buys  how each disclosed purchase has done since the trade date (a running tally)
  lanes            where a lump sum can go (stocks, sectors, metals, crypto, Treasuries) on equal yardsticks
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import statistics as st
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from .fetch import FetchError, Fetcher
from .trades import parse_form4

# ── sectors (SIC code ranges, SEC's industry codes) and how they map to feed themes ──
SECTORS = [
    ("Semiconductors & electronics", [(3670, 3679)]),
    ("Software & IT services", [(7370, 7379)]),
    ("Computers & networking hardware", [(3570, 3579), (3660, 3669)]),
    ("Telecom", [(4800, 4899)]),
    ("Aerospace & defense", [(3720, 3729), (3760, 3769), (3812, 3812)]),
    ("Oil & gas", [(1300, 1399), (2900, 2999), (4610, 4619)]),
    ("Utilities & power", [(4900, 4999)]),
    ("Mining & metals", [(1000, 1299), (1400, 1499), (3300, 3399)]),
    ("Electrical equipment & batteries", [(3600, 3659), (3690, 3699)]),
    ("Industrial machinery", [(3500, 3569), (3580, 3599)]),
    ("Autos & transport equipment", [(3710, 3716), (3730, 3751)]),
    ("Transportation & logistics", [(4000, 4599), (4700, 4799)]),
    ("Pharma & biotech", [(2830, 2836)]),
    ("Medical devices", [(3840, 3851)]),
    ("Health care services", [(8000, 8099)]),
    ("Banks", [(6020, 6036)]),
    ("Financial services & fintech", [(6099, 6299)]),
    ("Insurance", [(6300, 6411)]),
    ("Real estate & REITs", [(6500, 6799)]),
    ("Construction & homebuilding", [(1500, 1799)]),
    ("Chemicals & materials", [(2800, 2829), (2840, 2899)]),
    ("Retail & consumer", [(5000, 5999), (2000, 2399), (3940, 3949)]),
    ("Business services", [(7380, 7389), (8700, 8748)]),
]
THEME_SECTORS = {
    "tech_ai_semis": ["Semiconductors & electronics", "Software & IT services", "Computers & networking hardware"],
    "energy_commodities": ["Oil & gas", "Mining & metals", "Utilities & power"],
    "energy_technology": ["Utilities & power", "Electrical equipment & batteries", "Industrial machinery"],
    "digital_money": ["Financial services & fintech"],
    "banking_financial_stability": ["Banks", "Financial services & fintech", "Insurance"],
    "housing_credit": ["Construction & homebuilding", "Real estate & REITs", "Banks"],
    "sanctions_geopolitics": ["Aerospace & defense", "Oil & gas"],
    "trade_tariffs": ["Autos & transport equipment", "Industrial machinery", "Retail & consumer"],
    "climate_environment": ["Utilities & power", "Electrical equipment & batteries"],
    "research_funding": ["Pharma & biotech", "Semiconductors & electronics", "Electrical equipment & batteries"],
}
SUFFIX = re.compile(r"\b(INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LLC|L L C|LTD|LIMITED|PLC|LP|L P|HOLDINGS?|"
                    r"GROUP|THE|N ?A|SA|AG|NV|SE|CLASS [A-C]|COM|DE|NEW|/[A-Z]{2}/?)\b")
TOO_GENERIC = {"UNITED", "AMERICAN", "NATIONAL", "GENERAL", "FIRST", "INTERNATIONAL", "GLOBAL", "SERVICES",
               "TECHNOLOGIES", "SYSTEMS", "SOLUTIONS", "ENERGY", "CAPITAL", "TRUST", "FINANCIAL", "PARTNERS"}


def sector_of(sic) -> str | None:
    try:
        s = int(sic)
    except (TypeError, ValueError):
        return None
    for name, ranges in SECTORS:
        if any(a <= s <= b for a, b in ranges):
            return name
    return None


def norm_name(s: str) -> str:
    s = re.sub(r"[^A-Z0-9/ ]", " ", (s or "").upper().replace("&", " AND "))
    return re.sub(r"\s+", " ", SUFFIX.sub(" ", s)).strip()


class Names:
    """Matches company names in free text or federal recipient names to tickers (SEC company_tickers.json)."""

    def __init__(self, sec_tickers: dict):
        self.by_name, self.cik = {}, {}
        for row in sec_tickers.values():
            tk, title = row["ticker"].upper(), row["title"]
            self.cik[tk] = row["cik_str"]
            n = norm_name(title)
            if n and n not in self.by_name and not re.search(r"[-.]", tk):     # prefer common shares
                self.by_name[n] = (tk, title)

    def recipient(self, name: str):
        n = norm_name(name)
        if n in self.by_name:
            return self.by_name[n]
        words = n.split()
        for k in (3, 2):                         # "LOCKHEED MARTIN AERONAUTICS" -> "LOCKHEED MARTIN"
            if len(words) > k:
                hit = self.by_name.get(" ".join(words[:k]))
                if hit and not set(words[:k]) <= TOO_GENERIC:
                    return hit
        return None

    def in_text(self, text: str, lowercase_counts: Counter, corpus: str = "") -> list:
        """Company names written in text. One-word names count only if the word is rarely written
        in lower case in the feed (so 'Target' the store, not 'target' the verb)."""
        found = {}
        for m in re.finditer(r"\b([A-Z][A-Za-z0-9&'.\-]+(?: [A-Z][A-Za-z0-9&'.\-]+){0,3})", text or ""):
            phrase = m.group(1)
            words = phrase.split()
            for k in range(len(words), 0, -1):
                cand = " ".join(words[:k])
                n = norm_name(cand)
                hit = self.by_name.get(n)
                if not hit:
                    continue
                if k == 1 and (len(n) < 4 or n in TOO_GENERIC or lowercase_counts[n.lower()] > 2):
                    break
                if k > 1 and corpus and len(re.findall(r"\b" + re.escape(cand.lower()) + r"\b", corpus)) > 2:
                    break                    # "financial institutions" is a phrase, not the bank
                if k > 1 and set(n.split()) <= TOO_GENERIC | {"AND", "OF", "INSTITUTIONS", "BANK", "BANCORP"}:
                    break
                found[hit[0]] = hit
                break
        return list(found.values())


# ── prices: Massive grouped daily (all US stocks, one call per day) ────────────

class Prices:
    def __init__(self, path: Path):
        self.path = path
        self.days: dict[str, dict] = {}
        if path.exists():
            self.days = json.loads(gzip.decompress(path.read_bytes()))

    def save(self, keep: int = 80):
        for d in sorted(self.days)[:-keep]:
            del self.days[d]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(gzip.compress(json.dumps(self.days, separators=(",", ":")).encode()))

    def update(self, key: str, now: datetime, user_agent: str, max_calls: int = 30, log=print) -> dict:
        """Fill missing trading days, newest first. Free plan: 5 calls a minute, past days only."""
        s = requests.Session()
        s.headers.update({"User-Agent": user_agent, "Authorization": f"Bearer {key}"})
        d, calls, got = now.date() - timedelta(days=1), 0, 0
        oldest = now.date() - timedelta(days=118)
        while d >= oldest and calls < max_calls:
            ds = d.isoformat()
            if d.weekday() < 5 and ds not in self.days:
                if calls:
                    time.sleep(12.5)
                calls += 1
                r = s.get(f"https://api.massive.com/v2/aggs/grouped/locale/us/market/stocks/{ds}",
                          params={"adjusted": "true"}, timeout=40)
                if r.status_code == 429:
                    time.sleep(60)
                    continue
                if r.status_code in (401, 403):
                    raise FetchError("http_error", f"Massive refused the key (HTTP {r.status_code})")
                if r.status_code >= 400:
                    log(f"  prices {ds}: HTTP {r.status_code}")
                    d -= timedelta(days=1)
                    continue
                rows = r.json().get("results") or []
                self.days[ds] = {x["T"]: [x.get("o"), x.get("h"), x.get("l"), x.get("c"), x.get("v")]
                                 for x in rows if re.fullmatch(r"[A-Z]{1,5}", x.get("T", ""))}
                got += 1
            d -= timedelta(days=1)
        return {"calls": calls, "days_added": got, "days_held": sum(1 for v in self.days.values() if v)}

    def series(self, tk: str) -> list[tuple[str, list]]:
        return [(d, v[tk]) for d, v in sorted(self.days.items()) if v and tk in v]

    def trading_days(self) -> list[str]:
        return [d for d, v in sorted(self.days.items()) if v]


def sma(v, n):
    return sum(v[-n:]) / n if len(v) >= n else None


def rsi14(c):
    if len(c) < 16:
        return None
    g = [max(0, b - a) for a, b in zip(c, c[1:])]
    l = [max(0, a - b) for a, b in zip(c, c[1:])]
    ag, al = sum(g[:14]) / 14, sum(l[:14]) / 14
    for x, y in zip(g[14:], l[14:]):
        ag, al = (ag * 13 + x) / 14, (al * 13 + y) / 14
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def technicals(series) -> dict | None:
    """Daily readings from closes, highs, lows, volumes. Levels are recent highs and lows, not targets."""
    if len(series) < 25:
        return None
    o, h, l, c, v = zip(*[x[1] for x in series])
    c, h, l, v = list(c), list(h), list(l), [x or 0 for x in v]
    last = c[-1]
    trs = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    atr = sum(trs[-14:]) / 14
    s20, s50 = sma(c, 20), sma(c, 50)
    moves10 = [abs(c[i] / c[i - 10] - 1) * 100 for i in range(10, len(c))]
    vol5, vol20 = sum(v[-5:]) / 5, sum(v[-20:]) / 20
    r = rsi14(c)
    t = {"close": round(last, 2), "chg_5d": round((last / c[-6] - 1) * 100, 1),
         "chg_20d": round((last / c[-21] - 1) * 100, 1), "rsi": round(r) if r is not None else None,
         "above_sma20": last > s20, "above_sma50": (last > s50) if s50 else None,
         "sma20_over_sma50": (s20 > s50) if s50 else None,
         "low_20d": round(min(l[-20:]), 2), "high_20d": round(max(h[-20:]), 2),
         "atr_pct": round(atr / last * 100, 1), "typical_10d_move_pct": round(st.median(moves10), 1) if moves10 else None,
         "vol_ratio": round(vol5 / vol20, 2) if vol20 else None,
         "dollar_vol_20d_m": round(sum(c[i] * v[i] for i in range(-20, 0)) / 20 / 1e6, 1), "days": len(c)}
    t["uptrend"] = bool(t["above_sma20"] and t["above_sma50"] and t["sma20_over_sma50"] and r and 50 <= r <= 70)
    t["volume_surge"] = bool(t["vol_ratio"] and t["vol_ratio"] >= 1.5)
    return t


# ── market-wide insider purchases (SEC daily index of Form 4 filings) ──────────

def form4_purchases(sec: Fetcher, cache: dict, now: datetime, max_filings: int = 2500, log=print) -> list[dict]:
    seen = cache.setdefault("form4_days", [])
    rows = [r for r in cache.get("form4_buys", [])
            if r.get("date") and r["date"] >= (now - timedelta(days=60)).date().isoformat()]
    budget = max_filings
    for back in range(1, 8):
        d = (now - timedelta(days=back)).date()
        if d.weekday() >= 5 or d.isoformat() in seen or budget <= 0:
            continue
        q = (d.month - 1) // 3 + 1
        try:
            idx = sec.get(f"https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{q}/form.{d:%Y%m%d}.idx").text
        except FetchError as e:
            if "404" in e.detail:
                seen.append(d.isoformat())        # holiday or not posted: try later only if recent
            continue
        files = sorted({ln.split()[-1] for ln in idx.splitlines() if ln.startswith("4 ") and ln.rstrip().endswith(".txt")})
        done = True
        for f in files:
            if budget <= 0:
                done = False
                break
            budget -= 1
            try:
                txt = sec.get("https://www.sec.gov/Archives/" + f).text
                m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", txt, re.S)
                if not m:
                    continue
                for r in parse_form4(m.group(0), "https://www.sec.gov/Archives/" + f, d.isoformat()):
                    if r["code"] == "P" and r["value"] and r["ticker"]:
                        rows.append(r)
            except Exception:
                continue
        if done:
            seen.append(d.isoformat())
        log(f"  form 4 {d}: {len(files)} filings read")
    cache["form4_days"] = seen[-30:]
    dedup = {(r["url"], r["insider"], r["date"], r["shares"]): r for r in rows}
    cache["form4_buys"] = list(dedup.values())
    return cache["form4_buys"]


# ── federal contracts (USAspending.gov) ────────────────────────────────────────

def contracts(fetcher: Fetcher, now: datetime, min_amount: float) -> list[dict]:
    body = {"filters": {"award_type_codes": ["A", "B", "C", "D"],
                        "time_period": [{"start_date": (now - timedelta(days=30)).date().isoformat(),
                                         "end_date": now.date().isoformat()}],
                        "award_amounts": [{"lower_bound": min_amount}]},
            "fields": ["Award ID", "Recipient Name", "Award Amount", "Awarding Agency", "Awarding Sub Agency",
                       "Start Date", "Description", "NAICS", "PSC"],
            "sort": "Award Amount", "order": "desc", "limit": 100, "page": 1}
    out = []
    body["filters"]["time_period"][0]["date_type"] = "new_awards_only"     # skip changes to old contracts
    for page in (1, 2, 3):
        body["page"] = page
        r = fetcher.session.post("https://api.usaspending.gov/api/v2/search/spending_by_award/", json=body,
                                 timeout=fetcher.timeout)
        if r.status_code == 400 and body["filters"]["time_period"][0].pop("date_type", None):
            r = fetcher.session.post("https://api.usaspending.gov/api/v2/search/spending_by_award/", json=body,
                                     timeout=fetcher.timeout)   # older API: filter on start date afterwards
        if r.status_code >= 400:
            raise FetchError("http_error", f"USAspending HTTP {r.status_code}: {r.text[:120]}")
        d = r.json()
        out += d.get("results", [])
        if not d.get("page_metadata", {}).get("hasNext"):
            break
        time.sleep(1)
    return out


# ── where a lump sum can go: lanes compared on the same yardsticks ──────────────
LANES = [
    # id, label, source, symbol, how it makes money, main risk
    ("sp500", "US large companies (S&P 500)", "fred", "SP500", "Company profits grow, plus dividends",
     "Can fall 20–50% in a recession and take years to recover"),
    ("nasdaq", "Tech-heavy stocks (Nasdaq)", "fred", "NASDAQCOM", "Faster profit growth in tech",
     "Swings harder than the S&P both ways; fell about 78% in 2000–02"),
    ("dow", "Blue chips (Dow)", "fred", "DJIA", "Mature companies, steadier dividends", "Slower growth; 30 stocks only"),
    ("smallcap", "Small companies (IWM fund)", "price", "IWM", "More room to grow; first to rebound after cuts",
     "Hit hardest by high rates and recessions"),
    ("semis", "Chipmakers (SMH fund)", "price", "SMH", "AI and data center spending", "Boom-and-bust industry"),
    ("energy", "Oil & gas (XLE fund)", "price", "XLE", "Oil prices and dividends", "Swings with oil; OPEC and recessions"),
    ("defense", "Aerospace & defense (ITA fund)", "price", "ITA", "Federal contracts", "Budget fights, program cuts"),
    ("gold", "Gold (GLD fund)", "price", "GLD", "Price only, no income; tends to rise in fear and inflation",
     "Can go nowhere for years"),
    ("silver", "Silver (SLV fund)", "price", "SLV", "Price only; part precious metal, part industrial",
     "About twice as jumpy as gold"),
    ("bitcoin", "Bitcoin", "crypto", "BTC", "Price only, no income; adoption and scarcity",
     "Has dropped 70–80% several times; trades around the clock"),
    ("ether", "Ether", "crypto", "ETH", "Price only; demand for the Ethereum network",
     "Falls further than bitcoin in selloffs"),
    ("tbills", "Treasury bills (1–12 months)", "yield", "DGS3MO",
     "Interest: buy below face value, get the full amount back at maturity (TreasuryDirect or any brokerage)",
     "Almost none; can trail inflation"),
    ("tnotes", "10-year Treasury notes", "yield", "DGS10",
     "Interest every 6 months; price rises if rates fall, so a note bought now gains if rates drop",
     "Price falls if rates rise (2022: long bonds fell about 30%)"),
]


def _stats(closes: list[float]) -> dict:
    def back(n):
        return round((closes[-1] / closes[-1 - n] - 1) * 100, 1) if len(closes) > n else None
    rets = [b / a - 1 for a, b in zip(closes, closes[1:])][-252:]
    vol = round(st.pstdev(rets) * (252 ** 0.5) * 100) if len(rets) > 20 else None
    peak, dd = closes[-min(len(closes), 253)], 0.0
    for c in closes[-min(len(closes), 253):]:
        peak = max(peak, c)
        dd = min(dd, c / peak - 1)
    s50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else None
    return {"m1": back(21), "m3": back(63), "y1": back(252), "vol": vol, "worst_drop": round(dd * 100),
            "trend": None if s50 is None else ("up" if closes[-1] > s50 else "down"),
            "window_days": len(closes)}


def lanes(fetcher: Fetcher, prices: "Prices", markets: dict, now: datetime, cpi: float | None) -> dict:
    from .recession import fred
    coins = {c["symbol"]: c for c in (markets.get("crypto") or {}).get("coins", [])}
    rows = []
    for lid, label, kind, sym, how, risk in LANES:
        row = {"id": lid, "label": label, "how": how, "risk": risk}
        try:
            if kind == "fred":
                row.update(_stats([v for _, v in fred(fetcher, sym, now, 1.3)]))
                row["source"] = "FRED (computed here)"
            elif kind == "price":
                s = [v[3] for _, v in prices.series(sym)]
                if len(s) < 25:
                    row["missing"] = "needs the price key"
                else:
                    row.update(_stats(s))
                    row["source"] = "Massive end-of-day prices (computed here)"
            elif kind == "crypto":
                c = coins.get(sym)
                if not c:
                    row["missing"] = "not in today's crypto data"
                else:
                    row.update({"d7": round(c["chg_7d"], 1) if c.get("chg_7d") is not None else None,
                                "m1": round(c["chg_30d"], 1) if c.get("chg_30d") is not None else None,
                                "y1": round(c["chg_1y"], 1) if c.get("chg_1y") is not None else None,
                                "source": "CoinPaprika"})
            elif kind == "yield":
                y = fred(fetcher, sym, now, 0.1)[-1][1]
                row.update({"yield": y, "after_inflation": round(y - cpi, 2) if cpi is not None else None,
                            "source": "US Treasury via FRED"})
        except Exception as e:
            row["missing"] = f"unavailable today ({str(e)[:40]})"
        rows.append(row)
    return {"rows": rows, "cpi": cpi,
            "note": "Same yardsticks for every lane: 1, 3 and 12-month change, volatility (how much it swings "
                    "in a typical year*), the worst drop from a high in the last year*, and whether it is above its "
                    "50-day average*. * = computed here from daily closes. Past moves describe the ride, not the "
                    "next move. For bonds, 'after inflation' is my simple subtraction: yield minus the latest CPI."}


# ── the board ─────────────────────────────────────────────────────────────────

FAMILY = {"gov_money": "Federal contract", "insiders": "Insider buying", "politicians": "Politician buying",
          "gov_mention": "Named in official record", "sector_heat": "Sector heating up", "trend": "Price uptrend",
          "volume": "Volume surge"}


def build(cfg: dict, data_dir: Path, cache_dir: Path, fetcher: Fetcher, sec: Fetcher, now: datetime,
          items: list, signals: dict, trades: dict, recession: dict, trades_cache: dict, log=print,
          markets: dict | None = None) -> tuple[dict, dict]:
    errors, notes = [], {}
    ocache_path = cache_dir / "opportunity_cache.json"
    ocache = json.loads(ocache_path.read_text()) if ocache_path.exists() else {}

    # company names
    try:
        tick = json.loads(sec.get("https://www.sec.gov/files/company_tickers.json").text)
        names = Names(tick)
    except Exception as e:
        return {"updated": now.isoformat(), "error": f"SEC ticker list unavailable: {e}"}, \
               _health("failing", f"SEC ticker list unavailable: {str(e)[:80]}", 0, now)

    # prices
    prices = Prices(cache_dir / "prices.json.gz")
    key = os.environ.get("MASSIVE_API_KEY", "").strip()
    if key:
        try:
            notes["prices"] = prices.update(key, now, sec.session.headers["User-Agent"],
                                            cfg.get("max_price_calls", 30), log)
            prices.save()
        except Exception as e:
            errors.append(f"prices: {str(e)[:100].replace(key, '***')}")
    else:
        notes["prices"] = "needs MASSIVE_API_KEY"

    # sector codes, shared with the trades cache (one SEC lookup per company, kept forever)
    sics = trades_cache.setdefault("cik_sic", {})
    budget = [cfg.get("max_sic_lookups", 300)]

    def sic(tk):
        cik = names.cik.get(tk)
        if not cik:
            return None
        if str(cik) not in sics and budget[0] > 0:
            budget[0] -= 1
            try:
                d = json.loads(sec.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json").text)
                sics[str(cik)] = {"sic": d.get("sic"), "desc": d.get("sicDescription"), "name": d.get("name")}
            except Exception:
                sics[str(cik)] = {"sic": None, "desc": None, "name": None}
        return (sics.get(str(cik)) or {}).get("sic")

    ev = defaultdict(lambda: defaultdict(list))      # ticker -> family -> evidence rows
    new_contracts = []

    # 1. federal contracts
    try:
        awards = contracts(fetcher, now, cfg.get("min_contract", 25_000_000))
        unmatched = 0
        new_cut = (now - timedelta(days=90)).date().isoformat()
        awards = [a for a in awards if (a.get("Start Date") or "") >= new_cut]      # new contracts, not modifications
        aliases = {norm_name(k): v for k, v in (cfg.get("recipient_aliases") or {}).items()}
        for a in awards:
            rn = a.get("Recipient Name", "")
            alias = next((tk for k, tk in aliases.items() if norm_name(rn).startswith(k)), None)
            hit = (alias, rn) if alias else names.recipient(rn)
            new_contracts.append({"recipient": rn, "ticker": hit[0] if hit else None, "amount": a.get("Award Amount"),
                                  "agency": a.get("Awarding Sub Agency") or a.get("Awarding Agency"),
                                  "start": a.get("Start Date"), "naics": a.get("NAICS"),
                                  "description": (a.get("Description") or "")[:160].strip().capitalize(),
                                  "url": f"https://www.usaspending.gov/award/{a['generated_internal_id']}"
                                         if a.get("generated_internal_id") else None})
            if not hit:
                unmatched += 1
                continue
            ev[hit[0]]["gov_money"].append({
                "text": f"${a['Award Amount'] / 1e6:,.0f}M from {a.get('Awarding Sub Agency') or a.get('Awarding Agency')}"
                        f": {(a.get('Description') or '')[:110].strip().capitalize()}",
                "amount": a["Award Amount"], "date": a.get("Start Date"),
                "url": f"https://www.usaspending.gov/award/{a.get('generated_internal_id') or ''}"
                       if a.get("generated_internal_id") else "https://www.usaspending.gov/search",
                "recipient": a.get("Recipient Name")})
        notes["contracts"] = f"{len(awards)} new awards (started in 90 days) of ${cfg.get('min_contract', 25_000_000) / 1e6:.0f}M+, " \
                             f"{len(awards) - unmatched} matched to listed companies"
    except Exception as e:
        errors.append(f"contracts: {str(e)[:100]}")

    # 2. insider purchases, market-wide
    try:
        buys = form4_purchases(sec, ocache, now, cfg.get("max_form4", 2500), log)
        cutoff = (now - timedelta(days=30)).date().isoformat()
        recent = defaultdict(list)
        for r in buys:
            if r["date"] >= cutoff:
                recent[r["ticker"]].append(r)
        meaningful = {tk for tk, rs in recent.items()
                      if sum(r["value"] for r in rs) >= cfg.get("min_insider_total", 100_000) or len({r["insider"] for r in rs}) >= 2}
        for r in buys:
            if r["date"] >= cutoff and r["ticker"] in meaningful:
                ev[r["ticker"]]["insiders"].append({"text": f"{r['insider']} ({r['role'][:40]}) bought "
                                                            f"${r['value']:,.0f} on {r['date']}",
                                                    "value": r["value"], "who": r["insider"], "date": r["date"],
                                                    "url": r["url"]})
        notes["insiders"] = f"{len(buys)} open-market purchases in 60 days, all companies"
    except Exception as e:
        errors.append(f"insiders: {str(e)[:100]}")

    # 3. politician purchases
    pol_cut = (now - timedelta(days=60)).date().isoformat()
    for r in trades.get("congress", []):
        if r.get("ticker") and "purchase" in (r.get("type") or "").lower() and (r.get("date") or "") >= pol_cut:
            ov = r.get("overlap") or {}
            ev[r["ticker"]]["politicians"].append({
                "text": f"{r['member']} ({(r.get('party') or '?')[:1]}-{r.get('state_dst', '')}) bought {r.get('amount')} "
                        f"on {r['date']}" + (f"; sits on a committee overseeing {ov.get('industry')}*"
                                             if ov.get("level", 0) >= 1 and ov.get("industry") else ""),
                "date": r["date"], "who": r["member"], "overlap": ov.get("level", 0), "url": r.get("doc_url")})

    # 4. named in official record (Congress digests, gov items)
    lower, parts = Counter(), []
    for it in items:
        dg = it.get("digest") or {}
        t = f"{it.get('title', '')} {it.get('summary', '')} " + " ".join(dg.get("key_lines", []))
        parts.append(t)
        for w in re.findall(r"\b[a-z][a-z]+\b", t):
            lower[w] += 1
    corpus = " ".join(parts)
    m_cut = (now - timedelta(days=30)).isoformat()
    for it in items:
        if (it.get("published") or it.get("first_seen") or "") < m_cut or it.get("group") == "markets" \
                or str(it.get("doc_type", "")).endswith("archival") or (it.get("meta") or {}).get("archival"):
            continue
        text = f"{it.get('title', '')}. {it.get('summary', '')}"
        dg = it.get("digest") or {}
        text += " " + " ".join(dg.get("key_lines", [])) + " " + " ".join(dg.get("orgs", []))
        for tk, title in names.in_text(text, lower, corpus):
            ev[tk]["gov_mention"].append({"text": f"{it.get('org') or it.get('source_id')}: {it['title'][:110]}",
                                          "url": it.get("url"), "date": (it.get("published") or "")[:10]})

    # 5–7. sector heat, trend, volume
    hot = {t["id"]: t for t in signals.get("themes", []) if t.get("flagged")}
    hot_sectors = defaultdict(list)
    for tid, t in hot.items():
        for s in THEME_SECTORS.get(tid, []):
            hot_sectors[s].append(t["label"])

    board = []
    for tk, fam in ev.items():
        sector = sector_of(sic(tk))
        tech = technicals(prices.series(tk)) if prices.days else None
        if sector and sector in hot_sectors:
            fam["sector_heat"].append({"text": f"{sector}: " + ", ".join(hot_sectors[sector][:2]) + " rising in the feed*"})
        if tech and tech["uptrend"]:
            fam["trend"].append({"text": f"above 20- and 50-day averages, RSI {tech['rsi']}"})
        if tech and tech["volume_surge"]:
            fam["volume"].append({"text": f"volume {tech['vol_ratio']}x its 20-day average"})
        if tech and tech["dollar_vol_20d_m"] < cfg.get("min_dollar_volume_m", 2):
            continue                                       # too thinly traded to matter
        fams = [f for f in FAMILY if fam.get(f)]
        if len([f for f in fams if f != "sector_heat"]) < 2:      # sector heat is a bonus, never a qualifier
            continue
        info = sics.get(str(names.cik.get(tk)), {})
        board.append({"ticker": tk, "company": info.get("name") or next((v[1] for v in names.by_name.values()
                                                                          if v[0] == tk), tk),
                      "sector": sector, "industry": info.get("desc"), "score": len(fams), "families": fams,
                      "evidence": {f: fam[f][:4] for f in fams}, "tech": tech})
    board.sort(key=lambda b: (-b["score"], -(b["tech"] or {}).get("chg_20d", 0)))

    # sector board and weekly movers (needs prices)
    movers, sectors = [], []
    if prices.trading_days():
        days = prices.trading_days()
        last = prices.days[days[-1]]
        stats = defaultdict(lambda: {"n": 0, "up": 0, "chg": [], "above20": 0})
        cand = []
        for tk, bar in last.items():
            if (bar[3] or 0) < cfg.get("min_price", 5):
                continue
            s = prices.series(tk)
            if len(s) < 25:
                continue
            closes = [x[1][3] for x in s]
            vols = [x[1][4] or 0 for x in s]
            dv = sum(closes[i] * vols[i] for i in range(-20, 0)) / 20
            if dv < cfg.get("min_dollar_volume_m", 2) * 1e6 * 5:          # movers: $10M+/day by default
                continue
            chg5 = (closes[-1] / closes[-6] - 1) * 100
            vr = (sum(vols[-5:]) / 5) / (sum(vols[-20:]) / 20 or 1)
            cand.append((tk, chg5, vr, closes, dv))
        cand.sort(key=lambda x: -x[1])
        for tk, chg5, vr, closes, dv in cand[:60]:
            sec_name = sector_of(sic(tk))
            if vr >= 1.2:
                movers.append({"ticker": tk, "sector": sec_name, "chg_5d": round(chg5, 1), "vol_ratio": round(vr, 2),
                               "close": round(closes[-1], 2), "dollar_vol_m": round(dv / 1e6, 1),
                               "on_board": tk in {b["ticker"] for b in board}})
        for tk, chg5, vr, closes, dv in cand:
            sname = sector_of((sics.get(str(names.cik.get(tk))) or {}).get("sic"))
            if not sname:
                continue
            s = stats[sname]
            s["n"] += 1
            s["up"] += chg5 > 0
            s["chg"].append(chg5)
            s["above20"] += closes[-1] > sum(closes[-20:]) / 20
        notes["sector_coverage"] = f"{sum(s['n'] for s in stats.values())} of {len(cand)} liquid stocks have a sector code so far"
        money = defaultdict(float)
        for b in board:
            for e in b["evidence"].get("gov_money", []):
                money[b["sector"]] += e.get("amount", 0)
        for sname, s in stats.items():
            if s["n"] < 5:
                continue
            breadth = s["above20"] / s["n"] * 100
            med = st.median(s["chg"])
            players = sorted([b for b in board if b["sector"] == sname], key=lambda b: -b["score"])[:4]
            heat = hot_sectors.get(sname, [])
            sectors.append({"sector": sname, "stocks": s["n"], "median_5d": round(med, 1), "breadth_pct": round(breadth),
                            "themes": heat, "gov_money_m": round(money[sname] / 1e6), "players": [p["ticker"] for p in players],
                            "rank_score": round(med + (breadth - 50) / 10 + 3 * len(heat) + min(5, money[sname] / 2e8), 1)})
        sectors.sort(key=lambda s: -s["rank_score"])

    # politician purchase follow-through (running tally from our own price history)
    follow = []
    if prices.trading_days():
        days = prices.trading_days()
        for r in trades.get("congress", []):
            if not r.get("ticker") or "purchase" not in (r.get("type") or "").lower() or not r.get("date"):
                continue
            s = dict((d, v[3]) for d, v in prices.series(r["ticker"]))
            start = next((d for d in days if d >= r["date"]), None)
            if not start or start not in s:
                continue
            i0 = days.index(start)
            row = {"member": r["member"], "ticker": r["ticker"], "date": r["date"], "filed": r.get("filed"),
                   "amount": r.get("amount"), "overlap": (r.get("overlap") or {}).get("level", 0)}
            for k in (5, 10, 20):
                if i0 + k < len(days) and days[i0 + k] in s:
                    row[f"d{k}"] = round((s[days[i0 + k]] / s[start] - 1) * 100, 1)
            filed_i = next((i for i, d in enumerate(days) if d >= (r.get("filed") or "9")), None)
            if filed_i is not None and days[-1] in s and days[filed_i] in s:
                row["since_filed"] = round((s[days[-1]] / s[days[filed_i]] - 1) * 100, 1)
            follow.append(row)
    tally = {}
    for k in ("d5", "d10", "d20", "since_filed"):
        xs = [f[k] for f in follow if k in f]
        if xs:
            tally[k] = {"n": len(xs), "median": round(st.median(xs), 1), "pct_up": round(sum(x > 0 for x in xs) / len(xs) * 100)}

    rc = {i["id"]: i for i in recession.get("indicators", [])}
    lane = lanes(fetcher, prices, markets or {}, now, (rc.get("cpi") or {}).get("value"))

    ocache_path.parent.mkdir(parents=True, exist_ok=True)
    ocache_path.write_text(json.dumps(ocache))
    out = {"updated": now.isoformat(timespec="seconds"), "board": board[:40], "sectors": sectors[:12],
           "movers": movers[:25], "contracts": sorted(new_contracts, key=lambda c: -(c["amount"] or 0))[:40], "politician_followthrough": {"rows": follow[-60:], "tally": tally},
           "lanes": lane, "families": FAMILY, "notes": notes, "errors": errors,
           "price_data": bool(prices.trading_days()), "price_through": (prices.trading_days() or [None])[-1]}
    status = "needs_key" if not key else ("ok" if not errors else "degraded")
    return out, _health(status, f"{len(board)} converging names, {len(sectors)} sectors, {len(movers)} movers" +
                        (f"; errors: {'; '.join(errors)[:180]}" if errors else "") +
                        ("; add MASSIVE_API_KEY for prices" if not key else ""), len(board), now)


def _health(status, msg, n, now):
    return {"id": "opportunity", "name": "Opportunity radar (Take page)", "group": "markets", "status": status,
            "strategy": "usaspending+sec_form4+massive", "items_found": n, "new_items": 0, "message": msg,
            "last_checked": now.isoformat(timespec="seconds")}
