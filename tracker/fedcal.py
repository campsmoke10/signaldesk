"""Coming up: the scheduled events that move markets, from the official calendars.

  Fed rate decisions    federalreserve.gov FOMC meeting calendar (* = comes with the Fed's own projections)
  Fed expectation*      what Treasury bills imply: 3-month bill yield minus the Fed's current rate.
                        Bills above the Fed rate mean traders expect it higher; below, lower.
                        A rough read of my own, flagged with *; CME FedWatch has the market's odds.
  Jobs, inflation       Bureau of Labor Statistics release calendar (iCalendar file)
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from bs4 import BeautifulSoup

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BLS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
MONTHS = {m: i + 1 for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                          "September", "October", "November", "December"])}
BLS_KEEP = {"Employment Situation": ("Jobs report", "Payrolls and the unemployment rate; the Fed watches it closely."),
            "Consumer Price Index": ("Inflation (CPI)", "The inflation number markets react to most."),
            "Producer Price Index": ("Wholesale inflation (PPI)", "Prices businesses pay; often leads CPI."),
            "Job Openings and Labor Turnover Survey": ("Job openings (JOLTS)", "Hiring demand; falling openings cool wages."),
            "Employment Cost Index": ("Wage costs (ECI)", "Labor cost growth, a Fed favorite for inflation pressure.")}


def fomc_meetings(html: str) -> list[dict]:
    """Every meeting on the calendar page: decision day (the second day), and whether projections come with it."""
    text = BeautifulSoup(html, "lxml").get_text(" ")
    text = re.sub(r"\s+", " ", text)
    out = []
    blocks = re.split(r"(\d{4}) FOMC Meetings", text)
    for i in range(1, len(blocks) - 1, 2):
        year, body = int(blocks[i]), blocks[i + 1]
        body = re.sub(r"\(Released [^)]*\)", " ", body)          # minutes release dates are not meetings
        for m in re.finditer(r"\b(January|February|March|April|May|June|July|August|September|October|November|"
                             r"December|Jan/Feb|Feb/Mar|Mar/Apr|Apr/May|May/Jun|Jun/Jul|Jul/Aug|Aug/Sep|Sep/Oct|"
                             r"Oct/Nov|Nov/Dec)\s+(\d{1,2})(?:-(\d{1,2}))?(\*?)(\s*\(notation vote\))?", body):
            mon, d1, d2, star, notation = m.groups()
            if notation:
                continue
            last_mon = mon.split("/")[-1]
            last_mon = next(k for k in MONTHS if k.startswith(last_mon[:3]))
            day = int(d2 or d1)
            try:
                dt = date(year, MONTHS[last_mon], day)
            except ValueError:
                continue
            out.append({"date": dt.isoformat(), "label": f"{mon} {d1}{'-' + d2 if d2 else ''}, {year}",
                        "projections": bool(star)})
    return sorted({m["date"]: m for m in out}.values(), key=lambda m: m["date"])


def bls_events(ics: str) -> list[dict]:
    out = []
    for ev in ics.split("BEGIN:VEVENT")[1:]:
        summ = re.search(r"\nSUMMARY[^:]*:(.+)", ev)
        start = re.search(r"\nDTSTART[^:]*:(\d{8})(?:T(\d{4}))?", ev)
        if not summ or not start:
            continue
        name = summ.group(1).strip().replace("\\,", ",")
        key = next((k for k in BLS_KEEP if name.startswith(k)), None)
        if not key:
            continue
        d = datetime.strptime(start.group(1), "%Y%m%d").date()
        t = start.group(2)
        out.append({"date": d.isoformat(), "time": f"{t[:2]}:{t[2:]} ET" if t else None, "kind": "data",
                    "title": BLS_KEEP[key][0], "why": BLS_KEEP[key][1], "source": "Bureau of Labor Statistics",
                    "url": "https://www.bls.gov/schedule/news_release/"})
    return out


def fed_expectation(fetcher, now: datetime) -> dict | None:
    from .recession import fred
    try:
        ff = fred(fetcher, "DFF", now, 0.6)
        b3 = fred(fetcher, "DGS3MO", now, 0.1)
        y2 = fred(fetcher, "DGS2", now, 0.1)
    except Exception:
        return None
    rate, bill, two = ff[-1][1], b3[-1][1], y2[-1][1]
    gap = round(bill - rate, 2)
    lean = "a hike" if gap >= 0.15 else "a cut" if gap <= -0.15 else "no change"
    ago = next((v for d, v in reversed(ff) if d <= (now - timedelta(days=90)).date().isoformat()), ff[0][1])
    return {"fed_rate": rate, "bill_3m": bill, "two_year": two, "gap": gap, "lean": lean,
            "change_90d": round(rate - ago, 2), "as_of": ff[-1][0],
            "rule": "* My rough read: 3-month Treasury bill yield minus the Fed's current overnight rate. "
                    "+0.15 or more = traders lean toward a hike; -0.15 or less = toward a cut; between = hold. "
                    "Bills can drift from the Fed rate for other reasons (supply, quarter-ends), so check the "
                    "market's odds at CME FedWatch before relying on it.",
            "fedwatch_url": "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"}


def collect(fetcher, now: datetime, horizon_days: int = 45) -> tuple[dict, dict]:
    errors, events = [], []
    today, until = now.date().isoformat(), (now + timedelta(days=horizon_days)).date().isoformat()
    meetings = []
    try:
        meetings = fomc_meetings(fetcher.get(FOMC_URL).text)
        if not meetings:
            raise ValueError("no meetings found on the Fed page")
    except Exception as e:
        errors.append(f"fomc: {str(e)[:90]}")
    nxt = next((m for m in meetings if m["date"] >= today), None)
    for m in meetings:
        if today <= m["date"] <= until:
            events.append({"date": m["date"], "time": "2:00 PM ET", "kind": "fed",
                           "title": "Fed rate decision" + (" + projections (dot plot)" if m["projections"] else ""),
                           "why": "The FOMC sets the overnight rate; the statement and press conference move "
                                  "stocks, bonds, the dollar and crypto.", "source": "Federal Reserve", "url": FOMC_URL})
    try:
        events += [e for e in bls_events(fetcher.get(BLS_URL).text) if today <= e["date"] <= until]
    except Exception as e:
        errors.append(f"bls: {str(e)[:90]}")
    exp = fed_expectation(fetcher, now)
    last = next((m for m in reversed(meetings) if m["date"] < today), None)
    data = {"updated": now.isoformat(timespec="seconds"), "events": sorted(events, key=lambda e: (e["date"], e["kind"] != "fed")),
            "next_fed": nxt, "last_fed": last, "fed_expectation": exp, "errors": errors,
            "not_covered": "Company earnings dates are not on an official free calendar, so they are not listed; "
                           "GDP and PCE (BEA) dates are planned next."}
    health = {"id": "calendar", "name": "Coming up (Fed, jobs, inflation)", "group": "markets",
              "status": "ok" if not errors else ("degraded" if events else "failing"),
              "strategy": "fed_calendar+bls_ics", "items_found": len(events), "new_items": 0,
              "message": f"{len(events)} events in {horizon_days} days" + (f"; {'; '.join(errors)}" if errors else ""),
              "last_checked": now.isoformat(timespec="seconds")}
    return data, health
