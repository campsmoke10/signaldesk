"""Daily price snapshot: precious metals, oil benchmarks and key rates.

Each instrument has a ladder of providers, tried in order (the same self-healing
idea as the news sources):
  gold_api   api.gold-api.com spot price (free, no key; cross-checked against
             Bigdata.com futures on 2026-11-27: gold 3,668.60 vs 3,668.50)
  fred_csv   FRED's public CSV download (no key), St. Louis Fed
  fred_api   FRED API (free key in FRED_API_KEY), used if the CSV route fails

Prices are as of the morning run, not live. History is kept so the interface can
show change and a sparkline: FRED supplies full history; gold-api history builds
up one point per run.
"""
from __future__ import annotations

import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone

from .fetch import FetchError, Fetcher

KEEP_POINTS = 400


def _num(v):
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def gold_api(fetcher: Fetcher, p: dict, now: datetime) -> tuple[list, str, str]:
    url = f"https://api.gold-api.com/price/{p['symbol']}"
    d = json.loads(fetcher.get(url).text)
    price = _num(d.get("price"))
    if price is None:
        raise ValueError("no price field")
    stamp = next((d[k] for k in d if "updated" in k.lower() and isinstance(d[k], str) and d[k][:2] == "20"), None)
    as_of = (stamp or now.isoformat())[:10]
    return [[as_of, round(price, 2)]], url, stamp or now.isoformat(timespec="seconds")


def fred_csv(fetcher: Fetcher, p: dict, now: datetime) -> tuple[list, str, str]:
    start = (now - timedelta(days=p.get("history_days", 400))).date().isoformat()
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={p['series']}&cosd={start}"
    rows = list(csv.reader(io.StringIO(fetcher.get(url).text)))
    if not rows or len(rows[0]) < 2:
        raise ValueError("unexpected CSV")
    pts = [[r[0], round(v, 3)] for r in rows[1:] if len(r) > 1 and (v := _num(r[1])) is not None]
    if not pts:
        raise ValueError("no observations")
    return pts, f"https://fred.stlouisfed.org/series/{p['series']}", pts[-1][0]


def fred_api(fetcher: Fetcher, p: dict, now: datetime) -> tuple[list, str, str]:
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        raise ValueError("FRED_API_KEY not set")
    start = (now - timedelta(days=p.get("history_days", 400))).date().isoformat()
    url = (f"https://api.stlouisfed.org/fred/series/observations?series_id={p['series']}"
           f"&api_key={key}&file_type=json&observation_start={start}")
    try:
        d = json.loads(fetcher.get(url).text)
    except FetchError as e:
        raise FetchError(e.kind, e.detail.replace(key, "***"))
    pts = [[o["date"], round(v, 3)] for o in d.get("observations", []) if (v := _num(o.get("value"))) is not None]
    if not pts:
        raise ValueError("no observations")
    return pts, f"https://fred.stlouisfed.org/series/{p['series']}", pts[-1][0]


PROVIDERS = {"gold_api": gold_api, "fred_csv": fred_csv, "fred_api": fred_api}
SOURCE_LABEL = {"gold_api": "gold-api.com spot", "fred_csv": "FRED (St. Louis Fed)", "fred_api": "FRED API (St. Louis Fed)"}


def _change(hist: list, days: int):
    if len(hist) < 2:
        return None
    last_d = datetime.fromisoformat(hist[-1][0])
    target = last_d - timedelta(days=days)
    prior = next((v for d, v in reversed(hist[:-1]) if datetime.fromisoformat(d) <= target), None)
    return round((hist[-1][1] / prior - 1) * 100, 2) if prior else None


def collect(cfg: list[dict], spreads: list[dict], fetcher: Fetcher, previous: dict, now: datetime) -> tuple[dict, dict]:
    prev = {i["id"]: i for i in previous.get("instruments", [])}
    out, problems, attempts = [], [], []
    for inst in cfg:
        hist = list(prev.get(inst["id"], {}).get("history", []))
        got = None
        for p in inst["providers"]:
            try:
                pts, src_url, as_of = PROVIDERS[p["type"]](fetcher, p, now)
                got = (p["type"], pts, src_url, as_of)
                attempts.append({"strategy": p["type"], "url": src_url, "result": "ok", "detail": f"{inst['id']}: {pts[-1][1]}"})
                break
            except (FetchError, ValueError, KeyError, json.JSONDecodeError) as e:
                attempts.append({"strategy": p["type"], "url": inst["id"], "result": "error", "detail": f"{inst['id']}: {str(e)[:120]}"})
        row = {k: inst.get(k) for k in ("id", "label", "unit", "group", "note")}
        if got:
            ptype, pts, src_url, as_of = got
            merged = {d: v for d, v in hist}
            merged.update({d: v for d, v in pts})
            hist = sorted(merged.items())[-KEEP_POINTS:]
            hist = [list(x) for x in hist]
            row.update({"price": hist[-1][1], "as_of": as_of, "source": SOURCE_LABEL[ptype], "source_url": src_url,
                        "provider": ptype, "stale": False})
        elif hist:
            row.update({"price": hist[-1][1], "as_of": hist[-1][0], "source": prev[inst["id"]].get("source"),
                        "source_url": prev[inst["id"]].get("source_url"), "stale": True})
            problems.append(inst["id"])
        else:
            row.update({"price": None, "stale": True})
            problems.append(inst["id"])
        row.update({"history": hist, "chg_1d": _change(hist, 1), "chg_7d": _change(hist, 7), "chg_30d": _change(hist, 30),
                    "chg_365d": _change(hist, 365)})
        if inst.get("pct_only"):
            # publish percentage changes only (index levels are copyrighted); FRED resends history each run
            row.update({"price": None, "history": [], "pct_only": True})
        out.append(row)
    by = {r["id"]: r for r in out}
    sp = []
    for s in spreads:
        a, b = by.get(s["a"]), by.get(s["b"])
        if not (a and b and a["history"] and b["history"]):
            continue
        bmap = dict(map(tuple, b["history"]))
        series = [[d, round(v - bmap[d], 2)] for d, v in a["history"] if d in bmap]
        if series:
            sp.append({"id": s["id"], "label": s["label"], "unit": a["unit"], "value": series[-1][1],
                       "as_of": series[-1][0], "history": series[-120:], "note": s.get("note")})
    status = "ok" if not problems else ("degraded" if len(problems) < len(cfg) else "failing")
    health = {"id": "markets", "name": "Market prices (metals, oil, rates)", "org": "gold-api.com / FRED",
              "group": "markets", "type": "markets", "status": status,
              "message": "All instruments updated." if not problems else f"Not updated this run: {', '.join(problems)}.",
              "strategy": "providers", "url_used": None, "items_found": len(cfg) - len(problems), "new_items": 0,
              "consecutive_failures": 0, "last_success": now.isoformat(timespec="seconds") if status != "failing" else None,
              "last_new_item": None, "usual_items": None, "attempts": attempts[-14:]}
    return {"generated": now.isoformat(timespec="seconds"), "instruments": out, "spreads": sp}, health


# ── crypto: top projects by market value, grouped by what they do ─────────

def crypto_collect(fetcher: Fetcher, cfg: dict, previous: dict, now: datetime) -> tuple[dict, dict]:
    """CoinPaprika tickers (free, no key). Staked or wrapped copies of another coin
    (for example Lido Staked Ether, which tracks Ether) are excluded so the list
    counts distinct projects."""
    import re
    prev = {c["id"]: c for c in previous.get("coins", [])}
    url = cfg.get("url", "https://api.coinpaprika.com/v1/tickers?limit=40")
    exclude = re.compile(cfg.get("exclude_pattern", r"staked|wrapped|steth|wbtc|weth"), re.I)
    fn = {k.upper(): v for k, v in cfg.get("functions", {}).items()}
    attempts = []
    try:
        data = json.loads(fetcher.get(url).text)
        rows = sorted((d for d in data if d.get("rank")), key=lambda d: d["rank"])
        coins, skipped = [], []
        for d in rows:
            if exclude.search(f"{d['id']} {d['name']}"):
                skipped.append(d["name"])
                continue
            q = d.get("quotes", {}).get("USD", {})
            hist = [list(x) for x in prev.get(d["id"], {}).get("history", [])]
            day = (d.get("last_updated") or now.isoformat())[:10]
            hist = [h for h in hist if h[0] != day] + [[day, q.get("price")]]
            coins.append({"id": d["id"], "rank": d["rank"], "symbol": d["symbol"], "name": d["name"],
                          "function": fn.get(d["symbol"].upper(), "Uncategorized (add it in sources.yaml)"),
                          "price": q.get("price"), "market_cap": q.get("market_cap"), "volume_24h": q.get("volume_24h"),
                          "chg_24h": q.get("percent_change_24h"), "chg_7d": q.get("percent_change_7d"),
                          "chg_30d": q.get("percent_change_30d"), "chg_1y": q.get("percent_change_1y"),
                          "as_of": d.get("last_updated"), "history": hist[-400:],
                          "url": f"https://coinpaprika.com/coin/{d['id']}/"})
            if len(coins) >= cfg.get("top_n", 10):
                break
        attempts.append({"strategy": "coinpaprika", "url": url, "result": "ok",
                         "detail": f"{len(coins)} coins; excluded derivatives: {', '.join(skipped[:5]) or 'none'}"})
        out = {"coins": coins, "excluded": skipped[:10], "source": "CoinPaprika", "source_url": "https://coinpaprika.com",
               "generated": now.isoformat(timespec="seconds")}
        status = "ok" if coins else "failing"
    except (FetchError, ValueError, KeyError, TypeError) as e:
        attempts.append({"strategy": "coinpaprika", "url": url, "result": "error", "detail": str(e)[:150]})
        out = {**previous, "stale": True} if previous else {"coins": []}
        status = "failing"
    return out, {"id": "crypto", "name": "Crypto prices (top 10 projects)", "org": "CoinPaprika", "group": "markets",
                 "type": "crypto", "status": status, "message": "Updated." if status == "ok" else "Not updated; showing last values.",
                 "strategy": "coinpaprika", "url_used": url, "items_found": len(out.get("coins", [])), "new_items": 0,
                 "consecutive_failures": 0, "last_success": now.isoformat(timespec="seconds") if status == "ok" else None,
                 "last_new_item": None, "usual_items": None, "attempts": attempts}
