"""Opportunity radar on fake data (offline)."""
import gzip
import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from tracker import opportunity as O

NOW = datetime(2026, 11, 29, 11, tzinfo=timezone.utc)
TICKERS = {"0": {"cik_str": 936468, "ticker": "LMT", "title": "LOCKHEED MARTIN CORP"},
           "1": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
           "2": {"cik_str": 27419, "ticker": "TGT", "title": "TARGET CORP"},
           "3": {"cik_str": 111, "ticker": "OKLO", "title": "Oklo Inc."},
           "4": {"cik_str": 222, "ticker": "GNRL", "title": "GENERAL Corp"}}
SIC = {936468: "3760", 1045810: "3674", 27419: "5331", 111: "4911", 222: "1311"}
FORM4 = """<SEC-DOCUMENT><ownershipDocument><issuer><issuerTradingSymbol>OKLO</issuerTradingSymbol><issuerName>Oklo Inc.</issuerName></issuer>
<reportingOwner><reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>1</isDirector></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>Common</value></securityTitle><transactionDate><value>2026-11-25</value></transactionDate>
<transactionCoding><transactionCode>P</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>3000</value></transactionShares>
<transactionPricePerShare><value>50</value></transactionPricePerShare><transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction></postTransactionAmounts></nonDerivativeTransaction></nonDerivativeTable></ownershipDocument></SEC-DOCUMENT>"""


class R:
    def __init__(self, text="", status=200, js=None):
        self.text, self.status_code, self._js = text, status, js
    def json(self): return self._js


class Session:
    headers = {"User-Agent": "test"}
    def post(self, url, json=None, timeout=None):
        return R(js={"results": [{"Recipient Name": "LOCKHEED MARTIN AERONAUTICS COMPANY", "Award Amount": 250e6,
                                  "Awarding Agency": "Department of Defense", "Awarding Sub Agency": "Department of the Navy",
                                  "Description": "F-35 SUSTAINMENT", "Start Date": "2026-11-20", "generated_internal_id": "CONT_AWD_1"},
                                 {"Recipient Name": "SOME PRIVATE LLC", "Award Amount": 90e6, "Description": "x"},
                                 {"Recipient Name": "NVIDIA CORPORATION", "Award Amount": 9e9, "Description": "old contract, new modification",
                                  "Start Date": "2019-01-01"}],
                     "page_metadata": {"hasNext": False}})


class Fake:
    session = Session()
    timeout = 10
    def get(self, url, **kw):
        if "company_tickers" in url:
            return R(json.dumps(TICKERS))
        if "submissions/CIK" in url:
            cik = int(url.split("CIK")[1][:10])
            return R(json.dumps({"sic": SIC[cik], "sicDescription": "x", "name": next(t["title"] for t in TICKERS.values() if t["cik_str"] == cik)}))
        if "daily-index" in url:
            if "20261127" in url:
                return R("Form Type   Company Name\n4           Oklo Inc.    111   20261127   edgar/data/111/0001.txt\n")
            raise O.FetchError("http_error", "HTTP 404")
        if "edgar/data/111/0001.txt" in url:
            return R(FORM4)
        if "fred" in url:
            return R("observation_date,X\n2026-11-25,4.0\n")
        raise AssertionError(url)


def bars(n, start, step, vol_end=1.0):
    out = []
    for i in range(n):
        c = start + i * step + (0.9 if i % 2 else -0.9)          # zig-zag, like real prices
        out.append([c, c + 1, c - 1, c, 1e6 * (vol_end if i >= n - 5 else 1)])
    return out


def price_cache(tmp):
    days, d = [], NOW.date() - timedelta(days=1)
    while len(days) < 60:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d -= timedelta(days=1)
    days.reverse()
    series = {"OKLO": bars(60, 30, 0.4, 2.0), "LMT": bars(60, 450, 0.2), "NVDA": bars(60, 150, -0.2)}
    data = {day: {tk: s[i] for tk, s in series.items()} for i, day in enumerate(days)}
    (tmp / "prices.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
    return days


def test_name_matching():
    n = O.Names(TICKERS)
    assert n.recipient("LOCKHEED MARTIN AERONAUTICS COMPANY")[0] == "LMT"
    assert n.recipient("GENERAL DYNAMICS LAND SYSTEMS") is None           # generic first word, no match
    lower = Counter({"target": 9})
    hits = {t for t, _ in n.in_text("Nvidia said Target stores will target AI. NVIDIA Corp too.", lower)}
    assert hits == {"NVDA"}                                               # 'Target' is too common a word here


def test_board_end_to_end(tmp_path, monkeypatch):
    days = price_cache(tmp_path)
    trades = {"congress": [{"member": "Rep A", "party": "Democrat", "state_dst": "CA12", "ticker": "OKLO", "type": "Purchase",
                            "date": days[-30], "filed": days[-10], "amount": "$1,001 - $15,000", "doc_url": "u",
                            "overlap": {"level": 2, "industry": "Electric services"}},
                           {"member": "Rep B", "ticker": "NVDA", "type": "Sale", "date": days[-5]}]}
    items = [{"title": "Hearing on advanced reactors with Oklo Inc.", "summary": "", "published": NOW.isoformat(),
              "group": "legislative", "org": "House", "url": "x"}]
    signals = {"themes": [{"id": "energy_technology", "label": "Energy technology", "flagged": True, "momentum": 2}]}
    recession = {"indicators": [{"id": "cpi", "value": 3.0}]}
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    out, health = O.build({"min_dollar_volume_m": 0.0}, tmp_path, tmp_path, Fake(), Fake(), NOW,
                          items, signals, trades, recession, {})
    assert not out["errors"], out["errors"]
    b = {x["ticker"]: x for x in out["board"]}
    assert set(b["OKLO"]["families"]) >= {"insiders", "politicians", "gov_mention", "sector_heat", "trend", "volume"}
    assert "committee overseeing" in b["OKLO"]["evidence"]["politicians"][0]["text"]
    assert b["OKLO"]["tech"]["uptrend"] and b["OKLO"]["tech"]["low_20d"] < b["OKLO"]["tech"]["close"]
    assert "LMT" in b and "gov_money" in b["LMT"]["families"]                # contract + uptrend
    assert "NVDA" not in b          # a sale, a downtrend, and only a modification of a 2019 contract: nothing
    f = out["politician_followthrough"]
    assert f["rows"][0]["ticker"] == "OKLO" and f["rows"][0]["d20"] > 0 and f["tally"]["d10"]["n"] == 1
    lanes = {r["id"]: r for r in out["lanes"]["rows"]}
    assert lanes["tbills"]["yield"] == 4.0 and lanes["tbills"]["after_inflation"] == 1.0
    assert lanes["gold"]["missing"] == "needs the price key"          # GLD not in the test price cache
    assert "cash" not in out
    assert health["status"] == "needs_key"
    assert any(s["sector"] == "Utilities & power" for s in out["sectors"]) is False   # under 5 stocks: no sector row


def test_technicals_levels():
    s = [(f"d{i}", b) for i, b in enumerate(bars(60, 100, 0.5))]
    t = O.technicals(s)
    assert t["high_20d"] > t["close"] > t["low_20d"] and t["typical_10d_move_pct"] > 0 and t["above_sma50"]


def test_ordinary_phrases_are_not_companies():
    n = O.Names({"0": {"cik_str": 1, "ticker": "FISI", "title": "FINANCIAL INSTITUTIONS INC"},
                 "1": {"cik_str": 2, "ticker": "AMAT", "title": "APPLIED MATERIALS INC"}})
    corpus = "rules for financial institutions; financial institutions must; all financial institutions"
    text = "Financial Institutions must comply. Applied Materials sells tools."
    assert {t for t, _ in n.in_text(text, Counter(), corpus)} == {"AMAT"}
