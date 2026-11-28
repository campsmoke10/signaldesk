"""Offline tests for Congress sources, the bill tracker and the quiet-publication detector."""
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from tracker import legis
from tracker.run import main

NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)

SENATE_XML = """<?xml version="1.0"?><css_meetings_scheduled>
<meeting><identifier>1</identifier><committee></committee><date>27-NOV-2026</date><matter>No committee hearings scheduled</matter></meeting>
<meeting><identifier>349999</identifier><committee>Armed Services</committee><type>Open Hearing</type><date_iso_8601>2026-12-02T09:30:00</date_iso_8601><matter>Nominations.</matter></meeting>
<meeting><identifier>350001</identifier><last_update_iso_8601>2026-11-25T16:02:00</last_update_iso_8601>
 <cmte_code>SSFR00</cmte_code><committee>Foreign Relations</committee><type>Open Business Meeting</type>
 <date>01-DEC-2026</date><date_iso_8601>2026-12-01T09:00:00</date_iso_8601><day_of_week>Tuesday</day_of_week>
 <time>9:00 AM</time><room>S-116</room><video_url></video_url>
 <Documents><AssociatedDocument congress="119" document_prefix="S." document_num="2550" document_description="bill"/></Documents>
 <matter>Business meeting to consider S. 2550 and pending nominations.</matter></meeting>
</css_meetings_scheduled>"""


def test_bill_number_parsing():
    t = "H.R. 1550, H.R. 4930, and S. 2887; also H.J.Res. 12, S. Con. Res. 4 and HRes 99. Not U.S. 2026."
    assert legis.find_bills(t, 119) == ["119-hr-1550", "119-hr-4930", "119-s-2887", "119-hjres-12",
                                       "119-sconres-4", "119-hres-99"]
    assert legis.bill_label("119-hjres-12") == "H.J.Res. 12"
    assert legis.bill_url("119-hr-1550") == "https://www.congress.gov/bill/119th-congress/house-bill/1550"


def test_current_congress():
    assert legis.current_congress(NOW) == 119
    assert legis.current_congress(datetime(2027, 1, 2)) == 119
    assert legis.current_congress(datetime(2027, 1, 3)) == 120


def test_govinfo_bill_version_decoded():
    it = {"title": "H.R. 11133 (IH) - Toxic Exposure Act", "url": "https://www.govinfo.gov/app/details/BILLS-119hr11133ih",
          "summary": "", "published": NOW, "doc_type": "release", "meta": {}}
    legis.enrich(it, {}, NOW)
    assert it["meta"]["bills"][0] == "119-hr-11133"
    assert it["meta"]["stage"] == 1 and it["doc_type"] == "bill:introduced"
    enr = {"title": "S. 5 (ENR)", "url": "https://www.govinfo.gov/app/details/BILLS-119hconres12enr",
           "summary": "", "published": NOW, "doc_type": "release", "meta": {}}
    legis.enrich(enr, {}, NOW)
    assert enr["meta"]["bills"][0] == "119-hconres-12" and enr["meta"]["stage"] == 4


def test_archival_hearing_and_late_record():
    h = {"title": "Senate Hearing, 90th Congress", "url": "https://www.govinfo.gov/app/details/CHRG-90shrg81080",
         "summary": "", "published": NOW, "doc_type": "release", "meta": {}}
    legis.enrich(h, {}, NOW)
    assert h["meta"]["archival"] and h["doc_type"] == "hearing_transcript_archival"
    r = {"title": "Congressional Record Volume 171, Issue 60, (April 3, 2025)",
         "url": "https://www.govinfo.gov/app/details/CREC-2025-04-03", "summary": "",
         "published": datetime(2026, 7, 16, tzinfo=timezone.utc), "doc_type": "release", "meta": {}}
    legis.enrich(r, {}, NOW)
    assert r["meta"]["pub_lag_days"] == 469


def test_senate_xml_parsed_and_placeholder_skipped():
    items = legis.parse_senate_hearings(SENATE_XML, "https://www.senate.gov/x.xml", NOW)
    assert len(items) == 2
    assert len({i["uid"] for i in items}) == 2, "meetings sharing a page URL must stay distinct"
    it = items[1]
    assert it["doc_type"] == "senate_markup" and it["meta"]["bills"] == ["119-s-2550"]
    assert it["meta"]["event_date"].startswith("2026-12-01")


def test_house_meeting_kind_from_enclosure():
    m = legis.house_meeting_meta({}, "http://docs.house.gov/Meetings/WM/WM00/20260916/119574/HMKP-119-WM00-20260916.xml")
    assert m["doc_type"] == "house_markup" and m["event_date"] == "2026-09-16"


def _item(src, title, date, doc_type="release", **meta):
    return {"id": title[:10], "source_id": src, "source_name": src, "org": src, "group": "legislative",
            "title": title, "url": "https://x/" + title[:10], "summary": "", "doc_type": doc_type,
            "published": date.isoformat(), "first_seen": NOW.isoformat(), "meta": meta}


def test_quiet_detector():
    from tracker.infer import item_date
    channels = {"house": "record", "wh": "press", "gi": "record"}
    quiet = _item("house", "Markup of H.R. 10357", datetime(2026, 11, 10, tzinfo=timezone.utc), "house_markup",
                  bills=["119-hr-10357"])
    loud = _item("house", "Markup of H.R. 1550", datetime(2026, 11, 20, tzinfo=timezone.utc), "house_markup",
                 bills=["119-hr-1550"])
    press = _item("wh", "H.R. 1550 Signed into Law", datetime(2026, 11, 23, tzinfo=timezone.utc), bills=["119-hr-1550"])
    routine = _item("gi", "H.R. 9 (IH)", datetime(2026, 11, 10, tzinfo=timezone.utc), "bill:introduced",
                    bills=["119-hr-9"], stage=1)
    legis.annotate_quiet([quiet, loud, press, routine], channels, NOW, item_date)
    assert [r["code"] for r in quiet["quiet_reasons"]] == ["no_press"]
    assert not loud["quiet"], "a White House statement 3 days later counts as announced"
    assert not routine["quiet"], "introduced bills are routine and never flagged for missing press"
    assert not press["quiet"]


def test_bill_tracker_takes_highest_stage():
    from tracker.infer import item_date
    a = _item("gi", "H.R. 1550 (RH) - Some Act", datetime(2026, 11, 1, tzinfo=timezone.utc), "bill:committee",
              bills=["119-hr-1550"], stage=2, govinfo="BILLS-119hr1550rh", version_label="Reported in House")
    b = _item("wh", "Congressional Bills H.R. 1550 and H.R. 4930 Signed into Law",
              datetime(2026, 11, 23, tzinfo=timezone.utc), bills=["119-hr-1550", "119-hr-4930"], stage=5, signed=True)
    bills = {x["id"]: x for x in legis.build_bills([a, b], item_date)}
    assert bills["119-hr-1550"]["stage"] == 5 and bills["119-hr-1550"]["title"] == "Some Act"
    assert bills["119-hr-4930"]["stage"] == 5 and len(bills["119-hr-1550"]["events"]) == 2


def test_silent_edit_is_recorded_and_flagged(tmp_path):
    v1 = '<?xml version="1.0"?><rss version="2.0"><channel><title>t</title><link>https://www.whitehouse.gov</link><description>d</description><item><title>Fact Sheet: Tariff Plan</title><link>https://www.whitehouse.gov/fact-sheets/a/</link><pubDate>Wed, 25 Nov 2026 12:00:00 GMT</pubDate><description>Imposes 10% tariffs.</description></item></channel></rss>'
    v2 = v1.replace("Imposes 10% tariffs.", "Imposes 15% tariffs.")
    srcs = {"settings": {"user_agent": "t {email}"}, "watchlist": [],
            "sources": [{"id": "wh", "name": "WH", "org": "White House", "group": "us_federal", "type": "feed",
                         "url": "https://www.whitehouse.gov/feed/"}]}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(srcs))
    fx = tmp_path / "fx"
    fx.mkdir()
    (fx / "map.json").write_text(json.dumps({"https://www.whitehouse.gov/feed/": "f.xml"}))
    args = ["--fixtures", str(fx), "--data", str(tmp_path / "d"), "--sources", str(tmp_path / "s.yaml")]
    (fx / "f.xml").write_text(v1)
    main(args + ["--now", "2026-11-26T12:00:00+00:00"])
    (fx / "f.xml").write_text(v2)
    main(args + ["--now", "2026-11-27T12:00:00+00:00"])
    it = json.loads((tmp_path / "d" / "items.json").read_text())["items"][0]
    assert it["revisions"][0]["changes"][0] == {"field": "summary", "was": "Imposes 10% tariffs."}
    assert it["quiet"] and it["quiet_reasons"][0]["code"] == "revised"
    assert (tmp_path / "d" / "bills.json").exists()


def test_congress_api_needs_key_then_heals_when_param_rejected(tmp_path, monkeypatch):
    from tracker import heal
    from tracker.fetch import Fetcher
    src = {"id": "cg", "name": "CG", "group": "legislative", "type": "congress_api",
           "url": "https://api.congress.gov/v3/bill", "lookback_days": 3}
    monkeypatch.delenv("CONGRESS_API_KEY", raising=False)
    _, res = heal.collect(src, Fetcher("t", fixtures=tmp_path), {}, [], NOW)
    assert res.get("needs_key")
    assert heal.update_health(src, res, 0, 0, {}, NOW)["status"] == "needs_key"

    monkeypatch.setenv("CONGRESS_API_KEY", "K")
    body = json.dumps({"bills": [{"type": "HR", "number": "1550", "congress": 119, "title": "Some Act",
                                  "latestAction": {"actionDate": "2026-11-20", "text": "Presented to President."},
                                  "updateDate": "2026-11-21", "updateDateIncludingText": "2026-11-21"}]})
    (tmp_path / "b.json").write_text(body)
    base = "https://api.congress.gov/v3/bill?"
    (tmp_path / "map.json").write_text(json.dumps({
        base + "fromDateTime=2026-11-24T12:00:00Z&sort=updateDate+desc&format=json&limit=250&api_key=K": "HTTP 400",
        base + "sort=updateDate+desc&format=json&limit=250&api_key=K": "b.json"}))
    items, res = heal.collect(src, Fetcher("t", fixtures=tmp_path), {}, [], NOW)
    assert res["healed"] and items[0]["meta"]["stage"] == 4
    assert all("K" not in (a["url"] + a.get("detail", "")).replace("Key", "") for a in res["attempts"])
