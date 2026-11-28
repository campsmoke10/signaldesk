"""Build the offline demo dataset from headlines verified live on 2026-11-27.

Article-level URLs were not captured for most items, so after the run every
item except the SEC 8-Ks (whose EDGAR index URLs are real) is pointed at its
source's public list page and marked demo. Run: python tests/make_demo.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tracker.run import main  # noqa: E402

FX = ROOT / "tests" / "demo_fixtures"
OUT = ROOT / "demo" / "data"

RSS = {
    "fed-press": ("https://www.federalreserve.gov/feeds/press_all.xml", "https://www.federalreserve.gov/newsevents/pressreleases.htm", [
        ("Agencies announce dollar thresholds for applicability of truth in lending and consumer leasing rules…", "Wed, 25 Nov 2026 20:00:00 GMT"),
        ("Agencies announce dollar thresholds for smaller loan exemption from appraisal requirements…", "Wed, 25 Nov 2026 20:00:00 GMT"),
        ("Minutes of the Board's discount rate meetings on October 19 and October 28, 2026", "Tue, 24 Nov 2026 19:00:00 GMT")]),
    "fed-speeches": ("https://www.federalreserve.gov/feeds/speeches.xml", "https://www.federalreserve.gov/newsevents/speeches.htm", [
        ("Bowman, Modernizing Banking Supervision: A Shared Agenda for the Americas", "Wed, 25 Nov 2026 12:25:00 GMT"),
        ("Cook, The U.S. Economy in Global Context", "Fri, 20 Nov 2026 17:15:00 GMT"),
        ("Waller, Opening Remarks", "Fri, 20 Nov 2026 13:25:00 GMT")]),
    "sec-press": ("https://www.sec.gov/news/pressreleases.rss", "https://www.sec.gov/newsroom/press-releases", [
        ("SEC Investor Advisory Committee to Host Dec. 3 Virtual Meeting", "Wed, 25 Nov 2026 09:10:24 -0500"),
        ("SEC Issues Proposal to Restructure the Consolidated Audit Trail", "Fri, 20 Nov 2026 13:03:24 -0500"),
        ("SEC Charges Indianapolis-Based Backward Hat Capital and Its Co-Founders With $560 Million Dollar Offering Fraud…", "Fri, 20 Nov 2026 09:28:28 -0500")]),
    "ecb-press": ("https://www.ecb.europa.eu/rss/press.html", "https://www.ecb.europa.eu/press/html/index.en.html", [
        ("Meeting of 28-29 October 2026", "Thu, 26 Nov 2026 13:30:00 +0100"),
        ("ECB and Sveriges Riksbank conclude agreement for Sweden to join T2", "Wed, 25 Nov 2026 18:30:00 +0100"),
        ("Card payments edge past cash in shops; euro area consumers want both", "Wed, 25 Nov 2026 11:00:00 +0100")]),
    "boe-news": ("https://www.bankofengland.co.uk/rss/news", "https://www.bankofengland.co.uk/news", [
        ("Payments systems Memorandum of Understanding", "Thu, 26 Nov 2026 15:00:00 Z"),
        ("Statistical Notice 2026/09 - Update to the classification of accounts guide", "Thu, 26 Nov 2026 12:33:57 Z"),
        ("Financial Policy Committee Record – November 2026", "Thu, 26 Nov 2026 10:30:00 Z")]),
    "whitehouse-news": ("https://www.whitehouse.gov/news/feed/", "https://www.whitehouse.gov/news/", [
        ("President Trump Unleashes Whole-of-Government Effort to Protect America’s Critical Infrastructure", "Thu, 26 Nov 2026 00:38:59 +0000"),
        ("Trump Administration Leads Whole-of-Government Effort to Safely Neutralize Obama-Era Explosives Threat in Iowa", "Wed, 25 Nov 2026 23:10:56 +0000"),
        ("Thanksgiving Day, 2026", "Wed, 25 Nov 2026 14:30:00 +0000")]),
    "bis-press": ("https://www.bis.org/doclist/all_pressrels.rss", "https://www.bis.org/press/index.htm", [
        ("Basel Committee publishes more details on the 2026 assessment of global systemically important banks", "Wed, 25 Nov 2026 00:00:00 Z"),
        ("Basel Committee discusses risks and vulnerabilities faced by global banking system", "Wed, 18 Nov 2026 00:00:00 Z"),
        ("Appointments to BIS global payments standard-setting body and Consultative Council for the Americas", "Tue, 10 Nov 2026 00:00:00 Z")]),
    "boj-whatsnew": ("https://www.boj.or.jp/en/rss/whatsnew.xml", "https://www.boj.or.jp/en/", [
        ("Keynote speech by Executive Director KAMIYAMA at the IMF MCM-OAP Seminar in Tokyo (Digital Money and Payments: Transitioning Toward a New Paradigm)", "Fri, 27 Nov 2026 10:15:00 +0900"),
        ("Speech by Board Member TAMURA in Yamanashi (Economic Activity, Prices, and Monetary Policy in Japan)", "Thu, 26 Nov 2026 10:00:00 +0900"),
        ("Japanese Government Bonds Held by the Bank of Japan", "Wed, 25 Nov 2026 17:00:00 +0900")]),
    "cbo-pubs": ("https://www.cbo.gov/publications/all/rss.xml", "https://www.cbo.gov/", [
        ("Legislation considered under suspension of the Rules of the House of Representatives during the week of November 30, 2026", "Wed, 25 Nov 2026 08:43:23 -0500"),
        ("H.R. 7495, a bill to authorize the establishment of memorials to the Wisconsin infantry officers and…", "Tue, 24 Nov 2026 14:37:00 -0500"),
        ("S. 2887, Route 66 National Historic Trail Designation Act", "Tue, 24 Nov 2026 14:36:00 -0500")]),
    "bls-latest": ("https://www.bls.gov/feed/bls_latest.rss", "https://www.bls.gov/", [
        ("Major Economic Indicators Latest Numbers", "Fri, 20 Nov 2026 10:03:24 -0500")]),
}

RSS.update({
    "whitehouse-actions": ("https://www.whitehouse.gov/presidential-actions/feed/", "https://www.whitehouse.gov/presidential-actions/", [
        ("Thanksgiving Day, 2026", "Wed, 25 Nov 2026 14:30:00 +0000"),
        ("Expeditious Enforcement of Capital Sentences and the Pursuit of Justice for Victims of Heinous Crimes", "Mon, 23 Nov 2026 23:36:12 +0000"),
        ("NATIONAL ADOPTION MONTH, 2026", "Sat, 21 Nov 2026 02:31:38 +0000")]),
    "whitehouse-briefings": ("https://www.whitehouse.gov/briefings-statements/feed/", "https://www.whitehouse.gov/briefings-statements/", [
        ("First Lady Melania Trump Secures Reunification of Nine Additional Children with their Families", "Wed, 25 Nov 2026 12:01:00 +0000"),
        ("Congressional Bills H.R. 1550, H.R. 4930, and H.R. 8552 Signed into Law", "Mon, 23 Nov 2026 23:39:52 +0000"),
        ("First Lady Melania Trump Hails America’s Armed Forces", "Mon, 23 Nov 2026 19:20:12 +0000")]),
})

RSS.update({
    "un-press": ("https://press.un.org/en/rss.xml", "https://press.un.org/en", [
        ("Second Committee Concludes Work, Approving Resolutions on Women in Development, International Migration", "Wed, 25 Nov 2026 19:26:41 -0500"),
        ("Marking Centenary of Slavery Convention, Secretary-General Calls for Renewed Push to End Exploitation", "Wed, 25 Nov 2026 16:42:18 -0500"),
        ("Every Contribution Matters, Secretary-General Says, Honouring Volunteers on International Day", "Wed, 25 Nov 2026 16:38:01 -0500")]),
    "doe-science": ("https://www.energy.gov/rss/science/3662436", "https://www.energy.gov/science/listings/office-science-news", [
        ("DOE to Convene First National Isotope Summit in February 2027", "Mon, 23 Nov 2026 15:00:00 GMT"),
        ("SCAC Presents Initial Facilities Report", "Thu, 12 Nov 2026 15:00:00 GMT"),
        ("Research News Update: November 9, 2026", "Mon, 09 Nov 2026 15:00:00 GMT")]),
})

# GovInfo and House items carry their real article links (verified 2026-11-27).
REAL_RSS = {
    "https://www.govinfo.gov/rss/bills.xml": [
        ("H.R. 11133 (IH) - Toxic Exposure and Women Veterans' Health Outcomes Act", "https://www.govinfo.gov/app/details/BILLS-119hr11133ih", "Tue, 24 Nov 2026 06:21:00 +0000", ""),
        ("H.R. 11060 (IH) - Pardon Accountability and Victim Protection Act", "https://www.govinfo.gov/app/details/BILLS-119hr11060ih", "Tue, 24 Nov 2026 06:21:00 +0000", ""),
        ("H.R. 11083 (IH) - Pathways to Academic Triumph for Homefront Students Act", "https://www.govinfo.gov/app/details/BILLS-119hr11083ih", "Tue, 24 Nov 2026 06:21:00 +0000", ""),
        ("H.R. 11056 (IH) - Protect Our Workers from Exploitation and Retaliation Act", "https://www.govinfo.gov/app/details/BILLS-119hr11056ih", "Tue, 24 Nov 2026 06:21:00 +0000", "")],
    "https://www.govinfo.gov/rss/chrg.xml": [
        ("Senate Hearing, 90th Congress - National flood insurance act of 1967: Hearings before the Subcommittee on Securities of the Committee on Banking and Currency", "https://www.govinfo.gov/app/details/CHRG-90shrg81080", "Mon, 26 Oct 2026 12:21:00 +0000", ""),
        ("S. Hrg. 119-354 - FUELING INNOVATION: THE ROLE OF SMALL BUSINESSES IN AMERICA'S BIOECONOMY", "https://www.govinfo.gov/app/details/CHRG-119shrg63367", "Mon, 26 Oct 2026 13:50:00 +0000", ""),
        ("House Hearing, 119th Congress - DEPARTMENTS OF LABOR, HEALTH AND HUMAN SERVICES, EDUCATION, AND RELATED AGENCIES APPROPRIATIONS FOR 2027", "https://www.govinfo.gov/app/details/CHRG-119hhrg64333", "Mon, 26 Oct 2026 14:36:00 +0000", "")],
    "https://www.govinfo.gov/rss/crec.xml": [
        ("Congressional Record Volume 172, Issue 112, (July 9, 2026)", "https://www.govinfo.gov/app/details/CREC-2026-07-09", "Sat, 11 Jul 2026 05:33:08 +0000", ""),
        ("Congressional Record Volume 171, Issue 60, (April 3, 2025)", "https://www.govinfo.gov/app/details/CREC-2025-04-03", "Thu, 16 Jul 2026 06:35:00 +0000", ""),
        ("Congressional Record Volume 171, Issue 62, (April 7, 2025)", "https://www.govinfo.gov/app/details/CREC-2025-04-07", "Thu, 16 Jul 2026 06:38:00 +0000", "")],
    "https://docs.house.gov/Committee/RSS.ashx?Code=WM00": [
        ("The One, Big, Beautiful Bill Delivering for Small Business, Manufacturing, and Working Families", "http://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=119575", "Tue, 06 Oct 2026 14:30:27 GMT",
         "http://docs.house.gov/Meetings/WM/WM00/20261006/119575/HHRG-119-WM00-20261006.xml"),
        ("H.R. 10357, H.R. 10334, H.R. 6130, H.R. 5439, H.R. 4093, H.R. 10346, and H.R. 10356", "http://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=119574", "Wed, 23 Sep 2026 20:18:01 GMT",
         "http://docs.house.gov/Meetings/WM/WM00/20260916/119574/HMKP-119-WM00-20260916.xml"),
        ("Full Committee Hearing on Strategic Partnerships to Secure Critical Resources and Supply Chains", "http://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=119530", "Thu, 03 Sep 2026 17:01:38 GMT",
         "http://docs.house.gov/Meetings/WM/WM00/20260902/119530/HHRG-119-WM00-20260902.xml")],
}

SENATE = """<?xml version="1.0"?><css_meetings_scheduled>
<meeting><identifier>0</identifier><committee></committee><date>27-NOV-2026</date><matter>No committee hearings scheduled</matter></meeting>
<meeting><identifier>sfrc-20261201</identifier><committee>Foreign Relations</committee><type>Open Business Meeting</type><date>01-DEC-2026</date><date_iso_8601>2026-12-01T09:00:00</date_iso_8601><day_of_week>Tuesday</day_of_week><time>9:00 AM</time><matter>Business meeting to consider pending nominations.</matter></meeting>
<meeting><identifier>cst-20261201</identifier><committee>Commerce, Science, and Transportation</committee><type>Open Hearing</type><date>01-DEC-2026</date><date_iso_8601>2026-12-01T10:00:00</date_iso_8601><day_of_week>Tuesday</day_of_week><time>10:00 AM</time><matter>A hearing on the nominations of Peter A. Feldman, Christopher Mufarrige, and Loren Smith, Jr.</matter></meeting>
</css_meetings_scheduled>"""

# Sources with no verified offline sample are left out of the demo run, except
# IMF (genuinely failing on 2026-11-27) and the Congress.gov API (needs a key).
DEMO_EXCLUDE = {"fedreg-rules", "govinfo-enrolled", "govinfo-laws", "govinfo-reports", "house-floor-week",
                "doe-newsroom", "doe-eere", "doe-hgeo", "doe-infrastructure", "arpa-e", "osti-research", "grants-doe",
                "un-news", "un-news-economy", "un-ilibrary", "stlfed-fred-blog", "stlfed-research-news", "ftc-business-blog"}

TREASURY = [("Operation Economic Outcast Disrupts Iran's Global Shadow Banking Networks", "November 23, 2026"),
            ("Treasury Identifies Nearly $15 Billion in Potential Iranian Shadow Banking", "November 23, 2026"),
            ("Operation Economic Outcast Targets Corrupt Regime Insiders Exploiting Iran's Oil Sector for Personal Gain", "November 20, 2026")]

MSFT_8K = [("2026-11-05", "0001193125-26-448357", "5.02"), ("2026-11-04", "0001193125-26-447173", "8.01,9.01"),
           ("2026-10-28", "0001193125-26-436149", "8.01,9.01"), ("2026-10-28", "0001193125-26-436122", "2.02,9.01")]


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;")


def build():
    FX.mkdir(parents=True, exist_ok=True)
    mapping, homes = {}, {}
    for sid, (url, home, rows) in RSS.items():
        homes[sid] = home
        body = "".join(f"<item><title>{esc(t)}</title><link>{home}?signaldesk_demo={i}</link><pubDate>{d}</pubDate></item>"
                       for i, (t, d) in enumerate(rows))
        (FX / f"{sid}.xml").write_text(f'<?xml version="1.0"?><rss version="2.0"><channel><title>{sid}</title>'
                                       f"<link>{home}</link><description>demo</description>{body}</channel></rss>")
        mapping[url] = f"{sid}.xml"
    homes["treasury-press"] = "https://home.treasury.gov/news/press-releases"
    rows = "".join(f'<div class="row"><time>{d}</time><h3><a href="/news/press-releases/dm{i:03d}">{esc(t)}</a></h3></div>'
                   for i, (t, d) in enumerate(TREASURY))
    (FX / "treasury.html").write_text(f"<html><body><div class='view-content'>{rows}</div></body></html>")
    mapping["https://home.treasury.gov/news/press-releases"] = "treasury.html"
    fr = {"results": [{"title": "Advancing Women's Health To Improve Outcomes in All Phases of Life",
                       "type": "Presidential Document", "publication_date": "2026-10-22",
                       "html_url": "https://www.federalregister.gov/presidential-documents?signaldesk_demo=0", "agencies": []}]}
    (FX / "fr.json").write_text(json.dumps(fr))
    mapping["https://www.federalregister.gov/api/v1/documents.json?per_page=40&order=newest&conditions[type][]=PRESDOCU"] = "fr.json"
    homes["fedreg-presidential"] = "https://www.federalregister.gov/presidential-documents"
    sub = {"cik": "789019", "name": "MICROSOFT CORP", "filings": {"recent": {
        "form": ["8-K"] * 4, "filingDate": [r[0] for r in MSFT_8K],
        "accessionNumber": [r[1] for r in MSFT_8K], "items": [r[2] for r in MSFT_8K]}}}
    (FX / "msft.json").write_text(json.dumps(sub))
    mapping["https://data.sec.gov/submissions/CIK0000789019.json"] = "msft.json"
    for i, (url, rows) in enumerate(REAL_RSS.items()):
        body = "".join(f"<item><title>{esc(t)}</title><link>{l}</link><pubDate>{d}</pubDate>"
                       + (f'<enclosure url="{enc}" type="text/xml"/>' if enc else "") + "</item>" for t, l, d, enc in rows)
        (FX / f"real{i}.xml").write_text(f'<?xml version="1.0"?><rss version="2.0"><channel><title>r</title>'
                                         f"<link>https://www.govinfo.gov</link><description>r</description>{body}</channel></rss>")
        mapping[url] = f"real{i}.xml"
    from tests import real_samples as R
    ftc_body = "".join(
        f"<item><title>{esc(t)}</title><link>https://www.ftc.gov/news-events/news/press-releases/{slug}</link><pubDate>{d}</pubDate></item>"
        if slug else f"<item><title>{esc(t)}</title><link>https://www.ftc.gov/news-events/news/press-releases?signaldesk_demo={i}</link><pubDate>{d}</pubDate></item>"
        for i, (t, slug, d) in enumerate(R.FTC_PRESS))
    (FX / "ftc.xml").write_text(f'<?xml version="1.0"?><rss version="2.0"><channel><title>FTC</title><link>https://www.ftc.gov</link><description>d</description>{ftc_body}</channel></rss>')
    hsr_body = "".join(f"<item><title>{esc(t)}</title><link>https://www.ftc.gov/legal-library/browse/early-termination-notices?signaldesk_demo={i}</link>"
                       f"<pubDate>Wed, 28 Oct 2026 12:00:00 +0000</pubDate></item>" for i, t in enumerate(R.FTC_HSR))
    (FX / "hsr.xml").write_text(f'<?xml version="1.0"?><rss version="2.0"><channel><title>HSR</title><link>https://www.ftc.gov</link><description>d</description>{hsr_body}</channel></rss>')
    mapping["https://www.ftc.gov/feeds/press-release.xml"] = "ftc.xml"
    mapping["https://www.ftc.gov/feeds/hsr-early-termination-notices.xml"] = "hsr.xml"
    (FX / "sec_tickers.json").write_text(json.dumps(R.SEC_TICKERS))
    mapping["https://www.sec.gov/files/company_tickers.json"] = "sec_tickers.json"
    homes["ftc-press"] = "https://www.ftc.gov/news-events/news/press-releases"
    homes["ftc-hsr"] = "https://www.ftc.gov/legal-library/browse/early-termination-notices"
    (FX / "senate.xml").write_text(SENATE)
    mapping["https://www.senate.gov/general/committee_schedules/hearings.xml"] = "senate.xml"
    (FX / "map.json").write_text(json.dumps(mapping, indent=1))

    import os
    import yaml
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())
    cfg["sources"] = [s for s in cfg["sources"] if s["id"] not in DEMO_EXCLUDE]
    cfg.pop("markets", None)
    cfg.pop("trades", None)
    cfg.pop("crypto", None)
    cfg.pop("fiscal", None)
    for s in cfg["sources"]:
        if s["id"] == "house-committees":
            s["committees"] = {"WM00": "Ways and Means"}
    demo_sources = FX / "demo_sources.yaml"
    demo_sources.write_text(yaml.safe_dump(cfg, sort_keys=False))
    os.environ.pop("CONGRESS_API_KEY", None)

    for f in OUT.glob("*.json"):
        f.unlink()
    main(["--fixtures", str(FX), "--data", str(OUT), "--sources", str(demo_sources),
          "--now", "2026-11-27T12:00:00+00:00"])

    items_doc = json.loads((OUT / "items.json").read_text())
    for it in items_doc["items"]:
        if "signaldesk_demo" in it["url"] or "/news/press-releases/dm" in it["url"]:
            it["url"] = homes.get(it["source_id"], it["url"])
            it["meta"]["demo_link"] = True
    items_doc["demo"] = True
    (OUT / "items.json").write_text(json.dumps(items_doc, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    build()


# ── demo prices: Bigdata.com (FMP) snapshot, 2026-11-27, with approximate history
# rebuilt from its published 1D/5D/1M/3M/6M/1Y percentage changes ──────────────
BIGDATA = {  # id: (price, [1D, 5D, 1M, 3M, 6M, 1Y] % changes)
    "gold": (3668.50, [3.75, 0.47, -9.00, -19.02, -20.13, -13.78]),
    "silver": (43.70, [9.10, 1.22, -16.57, -35.53, -42.40, -22.58]),
    "platinum": (1316.20, [5.94, -0.60, -11.86, -29.02, -31.79, -21.55]),
    "palladium": (879.00, [5.55, -1.94, -12.49, -38.47, -35.42, -40.15]),
    "wti": (83.33, [-0.42, 3.94, -18.30, -0.08, -4.61, 42.32]),
    "brent": (90.84, [-3.98, 1.64, -18.01, 3.11, -0.31, 43.73]),
    "henryhub": (3.49, [-4.57, 9.64, 18.26, 20.88, 6.11, -28.02]),
    "ust10": (4.94, [1.86, 0.41, -0.80, 4.44, 11.01, 22.89]),
    # index levels are used only to rebuild the % changes; pct_only hides them, as in a live run
    "sp500": (7297.49, [1.60, 0.83, -5.48, -5.37, -3.73, 6.55]),
    "dow": (50774.94, [1.18, 2.38, -2.99, -5.20, -0.50, 6.41]),
    "nasdaq": (24129.50, [2.31, 0.17, -7.85, -8.61, -10.54, 3.27]),
}
OFFSETS = [1, 7, 30, 91, 182, 365]


def demo_markets():
    from datetime import date, timedelta
    import yaml
    from tracker.markets import _change
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())
    end = date(2026, 11, 27)
    out = []
    for inst in cfg["markets"]:
        row = {k: inst.get(k) for k in ("id", "label", "unit", "group", "note")}
        if inst["id"] in BIGDATA:
            price, chgs = BIGDATA[inst["id"]]
            hist = sorted([[(end - timedelta(days=o)).isoformat(), round(price / (1 + c / 100), 3)] for o, c in zip(OFFSETS, chgs)]
                          + [[end.isoformat(), price]])
            row.update({"price": price, "as_of": end.isoformat(), "source": "Bigdata.com (FMP futures), demo",
                        "source_url": "https://bigdata.com", "stale": False, "history": hist,
                        "chg_1d": _change(hist, 1), "chg_7d": _change(hist, 7), "chg_30d": _change(hist, 30), "chg_365d": _change(hist, 365)})
            if inst.get("pct_only"):
                row.update({"price": None, "history": [], "pct_only": True})
        else:
            row.update({"price": None, "stale": True, "history": [], "source": "awaiting first live run"})
        out.append(row)
    by = {r["id"]: r for r in out}
    bmap = dict(map(tuple, by["wti"]["history"]))
    series = [[d, round(v - bmap[d], 2)] for d, v in by["brent"]["history"] if d in bmap]
    sp = [{"id": "brent_wti", "label": "Brent minus WTI", "unit": "$/barrel", "value": series[-1][1], "as_of": series[-1][0],
           "history": series, "note": cfg["spreads"][0]["note"]}]
    (OUT / "markets.json").write_text(json.dumps({"generated": "2026-11-27T12:00:00+00:00", "instruments": out,
                                                  "spreads": sp, "demo": True}, indent=1))


def demo_trades():
    """Fictional sample rows (no real person or company), run through the real overlap logic."""
    import yaml
    from tracker import trades
    from tests.test_markets_trades import ROSTER
    roster = trades.Roster(ROSTER["legislators"], ROSTER["committees"], ROSTER["membership"])
    juris = trades.Jurisdiction(yaml.safe_load((ROOT / "jurisdiction.yaml").read_text()))
    filings = [{"last": "Example", "first": "Pat", "state_dst": "CT02", "filed": "2026-11-21", "year": "2026",
                "doc_id": "SAMPLE1", "url": "https://disclosures-clerk.house.gov/FinancialDisclosure", "status": "parsed",
                "txns": [{"owner": "Spouse", "asset": "Sample Defense Co. - Common Stock (SDCO)", "ticker": "SDCO", "asset_type": "ST",
                          "type": "Purchase", "date": "2026-10-03", "amount": "$15,001 - $50,000"},
                         {"owner": "Joint", "asset": "Sample Refining Inc. (SRFX)", "ticker": "SRFX", "asset_type": "ST",
                          "type": "Sale", "date": "2026-11-02", "amount": "$1,001 - $15,000"},
                         {"owner": "Self", "asset": "Sample County, TX bond", "ticker": None, "asset_type": "CS",
                          "type": "Purchase", "date": "2026-08-25", "amount": "$100,001 - $250,000"}]}]
    sic = {"SDCO": {"sic": "3760", "desc": "Guided Missiles & Space Vehicles & Parts", "name": "SAMPLE DEFENSE CO"},
           "SRFX": {"sic": "2911", "desc": "Petroleum Refining", "name": "SAMPLE REFINING INC"}}
    meetings = [{"committee": "HSAS", "date": "2026-10-20", "title": "Sample: Armed Services subcommittee markup (fictional)",
                 "url": "https://docs.house.gov/Committee/Calendar/ByDay.aspx", "kind": "house_markup"}]
    rows = trades.build_congress_rows(filings, roster, sic, juris, meetings, {})
    for r in rows:
        r["sample"] = True
        r["member"] = "Pat Example (fictional)"
    base = {"sample": True, "company": "SAMPLE CORP (fictional)", "ticker": "SMPL", "filed": "2026-11-20", "security": "Common Stock",
            "url": "https://www.sec.gov/edgar/search/", "owned_after": None}
    ins = [dict(base, insider="Sample Officer A", role="Chief Executive Officer", date="2026-11-18", code="P",
                code_label="Open-market purchase", shares=5000, price=42.10, value=210500.0, direction="buy", plan_10b5_1=False),
           dict(base, insider="Sample Director B", role="Director", date="2026-11-12", code="P",
                code_label="Open-market purchase", shares=1200, price=41.35, value=49620.0, direction="buy", plan_10b5_1=False),
           dict(base, insider="Sample Officer C", role="Chief Financial Officer", date="2026-11-05", code="S",
                code_label="Open-market sale", shares=3000, price=44.80, value=134400.0, direction="sell", plan_10b5_1=True),
           dict(base, insider="Sample Officer A", role="Chief Executive Officer", date="2026-11-01", code="A",
                code_label="Grant or award", shares=10000, price=None, value=None, direction="buy", plan_10b5_1=False)]
    (OUT / "trades.json").write_text(json.dumps({"generated": "2026-11-27T12:00:00+00:00", "insiders": ins,
                                                 "clusters": trades.cluster_buys(ins), "congress": rows, "demo": True}, indent=1))


def demo_nation_crypto():
    """Fiscal and crypto panels from real records fetched 2026-11-27 (tests/real_samples.py)."""
    import tempfile
    from datetime import datetime, timezone
    from tests.test_nation_ftc_crypto import fiscal_fixtures
    from tests import real_samples as R
    from tracker import fiscal, markets
    from tracker.fetch import Fetcher
    import yaml
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as td:
        fd, _ = fiscal.collect(fiscal_fixtures(Path(td)), {}, now)
    (OUT / "fiscal.json").write_text(json.dumps(fd, indent=1))
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())["crypto"]
    data = [{"rank": r, "id": i, "symbol": s, "name": n, "last_updated": R.CRYPTO_UPDATED,
             "quotes": {"USD": {"price": p, "market_cap": mc, "percent_change_24h": c}}} for r, i, s, n, p, mc, c in R.CRYPTO]
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "c.json").write_text(json.dumps(data))
        (Path(td) / "map.json").write_text(json.dumps({cfg["url"]: "c.json"}))
        cr, _ = markets.crypto_collect(Fetcher("t", fixtures=Path(td)), cfg, {}, now)
    mk = json.loads((OUT / "markets.json").read_text())
    mk["crypto"] = cr
    (OUT / "markets.json").write_text(json.dumps(mk, indent=1))


if __name__ == "__main__":
    demo_markets()
    demo_trades()
    demo_nation_crypto()
