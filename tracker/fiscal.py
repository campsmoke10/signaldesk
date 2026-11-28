"""How the US government measures its own finances: debt, revenue, spending.

Sources (official, free, no key):
  Treasury Fiscal Data, Debt to the Penny        total public debt, daily
  Treasury Monthly Treasury Statement, table 9   receipts by source and outlays by budget
                                                 function, this fiscal year vs. last
  Treasury Fiscal Data, average interest rates   what the government pays to borrow
  USAspending.gov, top-tier agencies             budget authority and obligations by agency

The federal fiscal year starts October 1, so "FY2027 to date" in November 2026
means October 2026 onward.
"""
from __future__ import annotations

import json
from datetime import datetime

from .fetch import FetchError, Fetcher

FD = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _get(fetcher: Fetcher, url: str) -> dict:
    return json.loads(fetcher.get(url).text)


def debt(fetcher: Fetcher) -> dict:
    d = _get(fetcher, f"{FD}/v2/accounting/od/debt_to_penny?sort=-record_date&page[size]=400"
                      "&fields=record_date,tot_pub_debt_out_amt,debt_held_public_amt,intragov_hold_amt")["data"]
    if not d:
        raise ValueError("no debt data")
    hist = [[r["record_date"], _f(r["tot_pub_debt_out_amt"])] for r in reversed(d)]
    latest = d[0]

    def back(days):
        target = datetime.fromisoformat(latest["record_date"]).toordinal() - days
        prior = next((v for dt, v in reversed(hist) if datetime.fromisoformat(dt).toordinal() <= target), None)
        return _f(latest["tot_pub_debt_out_amt"]) - prior if prior else None

    return {"as_of": latest["record_date"], "total": _f(latest["tot_pub_debt_out_amt"]),
            "held_by_public": _f(latest["debt_held_public_amt"]), "intragovernmental": _f(latest["intragov_hold_amt"]),
            "change_30d": back(30), "change_365d": back(365), "history": hist,
            "source_url": "https://fiscaldata.treasury.gov/datasets/debt-to-the-penny/"}


MONTHS = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


def mts(fetcher: Fetcher) -> dict:
    latest = _get(fetcher, f"{FD}/v1/accounting/mts/mts_table_9?sort=-record_date&page[size]=1&fields=record_date")["data"]
    if not latest:
        raise ValueError("no MTS data")
    rd = latest[0]["record_date"]
    rows = _get(fetcher, f"{FD}/v1/accounting/mts/mts_table_9?filter=record_date:eq:{rd}&sort=src_line_nbr&page[size]=200")["data"]
    section, receipts, outlays, totals = None, [], [], {}
    for r in rows:
        name = (r.get("classification_desc") or "").strip().rstrip(":")
        month, fytd, prior = (_f(r.get(k)) for k in ("current_month_rcpt_outly_amt", "current_fytd_rcpt_outly_amt",
                                                      "prior_fytd_rcpt_outly_amt"))
        low = name.lower()
        if low == "receipts":
            section = "receipts"
            continue
        if low.startswith("net outlays") or low == "outlays":
            section = "outlays"
            continue
        if fytd is None:
            continue
        if low.startswith("total"):
            totals[section] = {"month": month, "fytd": fytd, "prior_fytd": prior}
            continue
        row = {"name": name, "month": month, "fytd": fytd, "prior_fytd": prior,
               "change_pct": round((fytd / prior - 1) * 100, 1) if prior and prior > 0 and fytd is not None else None}
        (receipts if section == "receipts" else outlays).append(row)
    rec, out = totals.get("receipts", {}), totals.get("outlays", {})
    deficit = (out.get("fytd") or 0) - (rec.get("fytd") or 0)
    prior_def = (out.get("prior_fytd") or 0) - (rec.get("prior_fytd") or 0)
    dt = datetime.fromisoformat(rd)
    return {"record_date": rd, "fiscal_year": int(rows[0].get("record_fiscal_year") or 0) if rows else None,
            "through_month": MONTHS[dt.month], "receipts": receipts, "outlays": outlays,
            "totals": {"receipts": rec, "outlays": out, "deficit_fytd": deficit, "prior_deficit_fytd": prior_def},
            "source_url": "https://fiscaldata.treasury.gov/datasets/monthly-treasury-statement/"}


def interest(fetcher: Fetcher) -> dict:
    d = _get(fetcher, f"{FD}/v2/accounting/od/avg_interest_rates?sort=-record_date&page[size]=40")["data"]
    rows = [r for r in d if "total marketable" in (r.get("security_desc") or "").lower()]
    if not rows:
        raise ValueError("no total marketable rate")
    return {"as_of": rows[0]["record_date"], "rate": _f(rows[0]["avg_interest_rate_amt"]),
            "year_ago": _f(rows[12]["avg_interest_rate_amt"]) if len(rows) > 12 else None,
            "source_url": "https://fiscaldata.treasury.gov/datasets/average-interest-rates-treasury-securities/"}


def agencies(fetcher: Fetcher, top: int = 12) -> dict:
    d = _get(fetcher, "https://api.usaspending.gov/api/v2/references/toptier_agencies/?sort=budget_authority_amount&order=desc")
    res = sorted(d.get("results", []), key=lambda a: -(_f(a.get("budget_authority_amount")) or 0))[:top]
    return {"fiscal_year": res[0].get("active_fy") if res else None,
            "rows": [{"name": a["agency_name"], "abbr": a.get("abbreviation"), "budget_authority": _f(a.get("budget_authority_amount")),
                      "obligated": _f(a.get("obligated_amount")), "outlays": _f(a.get("outlay_amount")),
                      "share": _f(a.get("percentage_of_total_budget_authority")),
                      "url": f"https://www.usaspending.gov/agency/{a.get('agency_slug')}" if a.get("agency_slug") else None}
                     for a in res],
            "source_url": "https://www.usaspending.gov/agency"}


def collect(fetcher: Fetcher, previous: dict, now: datetime) -> tuple[dict, dict]:
    out, attempts, problems = {"generated": now.isoformat(timespec="seconds")}, [], []
    for key, fn in (("debt", debt), ("mts", mts), ("interest", interest), ("agencies", agencies)):
        try:
            out[key] = fn(fetcher)
            attempts.append({"strategy": key, "url": "", "result": "ok", "detail": "updated"})
        except (FetchError, ValueError, KeyError, IndexError, json.JSONDecodeError) as e:
            problems.append(key)
            attempts.append({"strategy": key, "url": "", "result": "error", "detail": str(e)[:150]})
            if previous.get(key):
                out[key] = {**previous[key], "stale": True}
    status = "ok" if not problems else ("degraded" if len(problems) < 4 else "failing")
    return out, {"id": "fiscal", "name": "US fiscal data (Treasury, USAspending)", "org": "Treasury / USAspending",
                 "group": "us_federal", "type": "fiscal", "status": status,
                 "message": "All fiscal datasets updated." if not problems else f"Not updated: {', '.join(problems)}.",
                 "strategy": "official APIs", "url_used": None, "items_found": 4 - len(problems), "new_items": 0,
                 "consecutive_failures": 0, "last_success": now.isoformat(timespec="seconds") if status != "failing" else None,
                 "last_new_item": None, "usual_items": None, "attempts": attempts}
