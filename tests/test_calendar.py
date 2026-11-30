"""Coming-up calendar: Fed meeting page and BLS release file (offline)."""
from datetime import datetime, timezone

from tracker import fedcal

# Shape of federalreserve.gov/monetarypolicy/fomccalendars.htm as read on 2026-11-30 (shortened)
FED = """<html><body><h4>2026 FOMC Meetings</h4><div><strong>October</strong><div>27-28</div>
<div>Minutes: PDF | HTML (Released November 18, 2026)</div></div>
<div><strong>December</strong><div>8-9*</div></div><div>* Meeting associated with a Summary of Economic Projections.</div>
<h4>2025 FOMC Meetings</h4><div><strong>August</strong><div>22 (notation vote)</div></div>
<div><strong>December</strong><div>9-10*</div><div>(Released December 30, 2025)</div></div>
<h4>2024 FOMC Meetings</h4><div><strong>Apr/May</strong><div>30-1</div></div></body></html>"""

ICS = """BEGIN:VCALENDAR\r
BEGIN:VEVENT\r
DTSTART;TZID=US-Eastern:20261204T083000\r
SUMMARY:Employment Situation\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;TZID=US-Eastern:20261202T100000\r
SUMMARY:County Employment and Wages\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;TZID=US-Eastern:20261210T083000\r
SUMMARY:Consumer Price Index\r
END:VEVENT\r
END:VCALENDAR""".replace("\\r", "\r")


def test_fomc_meetings():
    m = {x["date"]: x for x in fedcal.fomc_meetings(FED)}
    assert m["2026-12-09"]["projections"] and not m["2026-10-28"]["projections"]
    assert "2026-11-18" not in m and "2025-12-30" not in m          # minutes release dates are not meetings
    assert "2025-08-22" not in m                                   # notation votes are not meetings
    assert "2024-05-01" in m                                       # Apr/May 30-1 decides on May 1


def test_bls_events_keep_market_movers_only():
    ev = fedcal.bls_events(ICS)
    assert [(e["date"], e["title"]) for e in ev] == [("2026-12-04", "Jobs report"), ("2026-12-10", "Inflation (CPI)")]
    assert ev[0]["time"] == "08:30 ET"


class R:
    def __init__(self, t): self.text = t


class Fake:
    def get(self, url, **kw):
        if "fomccalendars" in url:
            return R(FED)
        if "bls.ics" in url:
            return R(ICS)
        sid = url.split("id=")[1].split("&")[0]
        v = {"DFF": "3.88", "DGS3MO": "4.34", "DGS2": "4.61"}[sid]
        return R(f"observation_date,{sid}\n2026-08-01,3.62\n2026-11-25,{v}\n")


def test_collect_and_fed_lean():
    data, health = fedcal.collect(Fake(), datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    assert data["next_fed"]["date"] == "2026-12-09" and health["status"] == "ok"
    assert [e["kind"] for e in data["events"]] == ["data", "fed", "data"]
    x = data["fed_expectation"]
    assert x["gap"] == 0.46 and x["lean"] == "a hike" and x["change_90d"] == 0.26
