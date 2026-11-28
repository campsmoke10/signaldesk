"""Offline tests for market prices, SEC Form 4, House PTRs and the committee-overlap check.

The member used here is fictional ("Pat Example"); the committee IDs and the
roster file structure are real (congress-legislators project).
"""
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

from tracker import markets, trades
from tracker.fetch import Fetcher

NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parent.parent


def fx(tmp, mapping, files):
    for k, v in files.items():
        (tmp / k).write_bytes(v if isinstance(v, bytes) else v.encode())
    (tmp / "map.json").write_text(json.dumps(mapping))
    return Fetcher("t", fixtures=tmp)


# ── markets ──────────────────────────────────────────────────────────────

FRED_CSV = "observation_date,DCOILWTICO\n2026-10-23,80.10\n2026-11-20,82.00\n2026-11-21,.\n2026-11-24,83.30\n"
BRENT_CSV = FRED_CSV.replace("DCOILWTICO", "DCOILBRENTEU").replace("80.10", "88.00").replace("82.00", "90.00").replace("83.30", "91.80")


def test_markets_providers_spread_and_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    gold = json.dumps({"name": "Gold", "price": 3668.600098, "symbol": "XAU", "updatedAt": "2026-11-27T13:11:49Z"})
    f = fx(tmp_path, {
        "https://api.gold-api.com/price/XAU": "g.json",
        "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILWTICO&cosd=2025-10-23": "w.csv",
        "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILBRENTEU&cosd=2025-10-23": "b.csv",
        "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFF&cosd=2025-10-23": "HTTP 500",
    }, {"g.json": gold, "w.csv": FRED_CSV, "b.csv": BRENT_CSV})
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())
    insts = [i for i in cfg["markets"] if i["id"] in ("gold", "wti", "brent", "fedfunds")]
    prev = {"instruments": [{"id": "fedfunds", "history": [["2026-11-20", 4.33]], "source": "FRED (St. Louis Fed)"}]}
    data, health = markets.collect(insts, cfg["spreads"], f, prev, NOW)
    by = {i["id"]: i for i in data["instruments"]}
    assert by["gold"]["price"] == 3668.6 and by["gold"]["as_of"].startswith("2026-11-27")
    assert by["wti"]["price"] == 83.3 and by["wti"]["as_of"] == "2026-11-24", "missing '.' values are skipped"
    assert by["wti"]["chg_30d"] == round((83.3 / 80.1 - 1) * 100, 2)
    assert by["fedfunds"]["stale"] and by["fedfunds"]["price"] == 4.33, "a failed run keeps the last good value, marked stale"
    assert data["spreads"][0]["value"] == 8.5
    assert health["status"] == "degraded" and "fedfunds" in health["message"]


# ── SEC Form 4 ───────────────────────────────────────────────────────────

FORM4 = """<?xml version="1.0"?><ownershipDocument><documentType>4</documentType>
<issuer><issuerCik>0000034088</issuerCik><issuerName>EXAMPLE CORP</issuerName><issuerTradingSymbol>EXMP</issuerTradingSymbol></issuer>
<reportingOwner><reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>1</isOfficer><officerTitle>Chief Financial Officer</officerTitle></reportingOwnerRelationship></reportingOwner>
<aff10b5One>0</aff10b5One>
<nonDerivativeTable><nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle>
<transactionDate><value>2026-11-18</value></transactionDate><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>2000</value></transactionShares><transactionPricePerShare><value>105.25</value></transactionPricePerShare>
<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>52000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""


def test_form4_parse_and_url():
    assert trades.form4_url(34088, "0001140361-26-012345", "xslF345X05/form4.xml") == \
        "https://www.sec.gov/Archives/edgar/data/34088/000114036126012345/form4.xml"
    r = trades.parse_form4(FORM4, "u", "2026-11-19")[0]
    assert (r["ticker"], r["insider"], r["role"], r["code_label"]) == ("EXMP", "Doe Jane", "Chief Financial Officer", "Open-market purchase")
    assert r["value"] == 210500.0 and r["direction"] == "buy" and not r["plan_10b5_1"]


def test_cluster_buys_needs_two_people_in_30_days():
    rows = [{"ticker": "A", "code": "P", "date": "2026-11-01", "insider": "X"},
            {"ticker": "A", "code": "P", "date": "2026-11-20", "insider": "Y"},
            {"ticker": "B", "code": "P", "date": "2026-09-01", "insider": "X"},
            {"ticker": "B", "code": "P", "date": "2026-11-20", "insider": "Y"},
            {"ticker": "C", "code": "S", "date": "2026-11-20", "insider": "Y"},
            {"ticker": "C", "code": "S", "date": "2026-11-21", "insider": "Z"}]
    assert trades.cluster_buys(rows) == {"A": ["X", "Y"]}


# ── House PTRs ───────────────────────────────────────────────────────────

def make_ptr_pdf() -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    lines = ["Clerk of the House of Representatives", "Periodic Transaction Report",
             "Name: Hon. Pat Example", "Status: Member", "State/District: CT02",
             "ID Owner Asset Transaction Type Date Notification Date Amount Cap. Gains > $200?",
             "Tomball TX 889858AE6 [CS] P 08/25/2025 09/12/2025 $100,001 - $250,000",
             "F S: New", "S O: FMS IRA",
             "SP Lockheed Martin Corporation - Common", "Stock (LMT) [ST] S (partial) 10/03/2026 10/04/2026 $1,001 -",
             "$15,000", "F S: New",
             "JT Exxon Mobil Corporation (XOM) [ST] P 11/02/2026 11/20/2026 $15,001 - $50,000",
             "F S: New", "D: Purchased in brokerage account.",
             "Digitally Signed: Hon. Pat Example , 11/21/2026"]
    y = 750
    for l in lines:
        c.drawString(40, y, l)
        y -= 18
    c.save()
    return buf.getvalue()


def test_ptr_pdf_text_is_parsed():
    txns = trades.parse_ptr_text(trades.pdf_text(make_ptr_pdf()))
    assert len(txns) == 3
    bond, lmt, xom = txns
    assert bond["ticker"] is None and bond["asset_type"] == "CS" and bond["amount"] == "$100,001 - $250,000"
    assert lmt["ticker"] == "LMT" and lmt["owner"] == "Spouse" and lmt["type"] == "Partial sale"
    assert lmt["amount"] == "$1,001 - $15,000" and lmt["asset"].startswith("Lockheed Martin")
    assert xom["owner"] == "Joint" and xom["date"] == "2026-11-02" and xom["type"] == "Purchase"


def make_index_zip() -> bytes:
    xml = """<?xml version="1.0" encoding="utf-8"?><FinancialDisclosure>
<Member><Prefix>Hon.</Prefix><Last>Example</Last><First>Pat</First><Suffix /><FilingType>P</FilingType><StateDst>CT02</StateDst><Year>2026</Year><FilingDate>11/21/2026</FilingDate><DocID>20099999</DocID></Member>
<Member><Prefix>Hon.</Prefix><Last>Other</Last><First>Al</First><Suffix /><FilingType>O</FilingType><StateDst>TX01</StateDst><Year>2026</Year><FilingDate>05/15/2026</FilingDate><DocID>10011111</DocID></Member>
</FinancialDisclosure>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("2026FD.xml", xml)
        z.writestr("2026FD.txt", "ignored")
    return buf.getvalue()


ROSTER = {
    "legislators": [{"id": {"bioguide": "X000001"}, "name": {"first": "Pat", "last": "Example", "official_full": "Pat Example"},
                     "terms": [{"type": "rep", "state": "CT", "district": 2, "party": "Independent"}]}],
    "committees": [{"thomas_id": "HSAS", "name": "House Committee on Armed Services",
                    "subcommittees": [{"thomas_id": "28", "name": "Seapower and Projection Forces"}]},
                   {"thomas_id": "HSWM", "name": "House Committee on Ways and Means"}],
    "membership": {"HSAS": [{"bioguide": "X000001"}], "HSAS28": [{"bioguide": "X000001"}], "HSWM": [{"bioguide": "X000001"}]},
}


def test_roster_match_and_overlap_levels():
    r = trades.Roster(ROSTER["legislators"], ROSTER["committees"], ROSTER["membership"])
    m = r.match("Example", "CT02")
    assert m["name"] == "Pat Example" and r.committees(m["bioguide"]) == ["HSAS", "HSWM"]
    j = trades.Jurisdiction(yaml.safe_load((ROOT / "jurisdiction.yaml").read_text()))
    meet = [{"committee": "HSAS", "date": "2026-10-20", "title": "Markup", "url": "u", "kind": "house_markup"}]
    defense = trades.overlap("2026-10-03", ["HSAS", "HSWM"], 3760, j, meet)
    assert defense["level"] == 2 and defense["committees"] == ["HSAS"] and defense["meetings"][0]["days_from_trade"] == 17
    assert defense["broad"] == ["HSWM"]
    assert trades.overlap("2026-10-03", ["HSAS", "HSWM"], 3760, j, [])["level"] == 1
    oil = trades.overlap("2026-11-02", ["HSAS", "HSWM"], 2911, j, meet)
    assert oil["level"] == 0, "Ways and Means is broad and never counts"
    assert trades.house_code_to_thomas("IG00") == "HLIG" and trades.house_code_to_thomas("WM00") == "HSWM"


def test_house_end_to_end(tmp_path):
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())["trades"]
    cfg["insiders"]["enabled"] = False
    roster_files = {k: yaml.safe_dump(v) for k, v in ROSTER.items()}
    sub = json.dumps({"cik": "936468", "name": "LOCKHEED MARTIN CORP", "sic": "3760",
                      "sicDescription": "Guided Missiles & Space Vehicles & Parts", "filings": {"recent": {}}})
    sub_x = json.dumps({"cik": "34088", "name": "EXXON MOBIL CORP", "sic": "2911",
                        "sicDescription": "Petroleum Refining", "filings": {"recent": {}}})
    tick = json.dumps({"0": {"cik_str": 936468, "ticker": "LMT", "title": "Lockheed"}, "1": {"cik_str": 34088, "ticker": "XOM", "title": "Exxon"}})
    f = fx(tmp_path, {
        "https://disclosures-clerk.house.gov/public_disc/financial-pdfs/2026FD.zip": "i.zip",
        "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/2026/20099999.pdf": "p.pdf",
        cfg["roster"]["legislators"]: "l.yaml", cfg["roster"]["committees"]: "c.yaml", cfg["roster"]["membership"]: "m.yaml",
        "https://www.sec.gov/files/company_tickers.json": "t.json",
        "https://data.sec.gov/submissions/CIK0000936468.json": "s1.json",
        "https://data.sec.gov/submissions/CIK0000034088.json": "s2.json",
    }, {"i.zip": make_index_zip(), "p.pdf": make_ptr_pdf(), "l.yaml": roster_files["legislators"],
        "c.yaml": roster_files["committees"], "m.yaml": roster_files["membership"], "t.json": tick, "s1.json": sub, "s2.json": sub_x})
    juris = yaml.safe_load((ROOT / "jurisdiction.yaml").read_text())
    meeting_item = {"title": "House Armed Services: Markup", "url": "u", "doc_type": "house_markup",
                    "meta": {"committee_code": "AS00", "event_date": "2026-10-20"}}
    cache = {}
    data, health = trades.collect(f, cfg, [], "https://data.sec.gov/submissions/CIK{cik}.json", [meeting_item], juris, cache, NOW)
    rows = {r.get("ticker"): r for r in data["congress"]}
    assert health[0]["status"] == "ok" and len(data["congress"]) == 3
    assert rows["LMT"]["member"] == "Pat Example" and rows["LMT"]["overlap"]["level"] == 2
    assert rows["XOM"]["overlap"]["level"] == 0 and rows["XOM"]["days_to_file"] == 19
    assert rows[None]["late"], "trade 08/25/2025 filed 11/21/2026 is past the 45-day deadline"
    assert "20099999" in cache["ptr"], "parsed reports are cached so PDFs are read once"


def test_index_levels_are_not_published(tmp_path):
    csv = "observation_date,SP500\n2026-10-23,7000.00\n2026-11-17,7100.00\n2026-11-23,7150.00\n2026-11-24,7201.09\n"
    f = fx(tmp_path, {"https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500&cosd=2025-10-23": "s.csv"}, {"s.csv": csv})
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())
    inst = [i for i in cfg["markets"] if i["id"] == "sp500"]
    data, _ = markets.collect(inst, [], f, {}, NOW)
    row = data["instruments"][0]
    assert row["price"] is None and row["history"] == [] and row["pct_only"]
    assert row["chg_1d"] == round((7201.09 / 7150 - 1) * 100, 2) and row["chg_30d"] == round((7201.09 / 7000 - 1) * 100, 2)
