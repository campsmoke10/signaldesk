"""Offline tests for energy/UN sources, grant detection and the emerging-terms radar."""
import json
from datetime import datetime, timedelta, timezone

from tracker import adapters, heal
from tracker.fetch import Fetcher
from tracker.infer import emerging_terms

NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)

LISTING = """<html><body><main><a href="/rss/science/3662436">RSS</a>
<div class="item"><a href="/science/articles/doe-convene-first-national-isotope-summit">DOE to Convene First National Isotope Summit in February 2027</a><span>November 23, 2026</span></div>
</main></body></html>"""
FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title><link>https://www.energy.gov</link><description>d</description>
<item><title>DOE to Convene First National Isotope Summit in February 2027</title><link>https://www.energy.gov/science/articles/isotope-summit</link><pubDate>Mon, 23 Nov 2026 15:00:00 GMT</pubDate></item>
</channel></rss>"""


def fx(tmp, mapping, files):
    for k, v in files.items():
        (tmp / k).write_text(v)
    (tmp / "map.json").write_text(json.dumps(mapping))
    return Fetcher("t", fixtures=tmp)


def test_discover_first_source_is_ok_not_healed(tmp_path):
    src = {"id": "sci", "name": "S", "group": "energy", "type": "feed", "discover": True,
           "url": "https://www.energy.gov/science/listings/office-science-news"}
    f = fx(tmp_path, {src["url"]: "l.html", "https://www.energy.gov/rss/science/3662436": "f.xml"},
           {"l.html": LISTING, "f.xml": FEED})
    items, res = heal.collect(src, f, {}, [], NOW)
    assert len(items) == 1 and res["success"] and not res["healed"]
    assert res["url_used"] == "https://www.energy.gov/rss/science/3662436"


def test_include_pattern_keeps_only_doe(tmp_path):
    feed = FEED.replace("<item>", "<item><title>Department of Energy: Fusion Materials FOA</title><link>https://grants.gov/a</link></item><item><title>NIH: Cancer Research Program</title><link>https://grants.gov/b</link></item><item>", 1)
    src = {"id": "g", "name": "G", "group": "energy", "type": "feed", "url": "https://www.grants.gov/rss/x.xml",
           "include_pattern": r"Department of Energy|\bDOE\b"}
    f = fx(tmp_path, {src["url"]: "f.xml"}, {"f.xml": feed})
    items, res = heal.collect(src, f, {}, [], NOW)
    titles = [i["title"] for i in items]
    assert "NIH: Cancer Research Program" not in titles
    assert titles == ["Department of Energy: Fusion Materials FOA", "DOE to Convene First National Isotope Summit in February 2027"]


def test_osti_parser():
    body = json.dumps([{"osti_id": "3001234", "title": "High-temperature molten salt corrosion in microreactors",
                        "publication_date": "2026-11-01T00:00:00Z", "entry_date": "2026-11-24T05:00:00Z",
                        "description": "We report...", "subjects": ["36 MATERIALS SCIENCE"], "product_type": "Technical Report",
                        "links": [{"rel": "citation", "href": "https://www.osti.gov/biblio/3001234"}]}])
    items = adapters.parse_osti(body, "u")
    assert items[0]["url"] == "https://www.osti.gov/biblio/3001234"
    assert items[0]["published"].day == 24 and items[0]["doc_type"] == "research_output"


def test_funding_detection():
    c = adapters.classify_doc_type
    assert c("DOE Announces $40 Million Funding Opportunity for Geothermal Drilling") == "funding_opportunity"
    assert c("DOE Selects 12 Projects to Receive $25 Million for Grid Transformers") == "funding_award"
    assert c("Notice of Intent to Issue Funding for Fusion Pilot Plants") == "funding_opportunity"
    assert c("Energy Secretary Keeps Critical Generation Available in Mid-Atlantic") == "release"


def _it(i, title, days_ago, group="energy"):
    d = (NOW - timedelta(days=days_ago)).isoformat()
    return {"themes": [{"id": "energy_technology"}], "id": str(i), "title": title, "group": group, "org": "DOE", "published": d, "first_seen": NOW.isoformat()}


def test_emerging_terms_finds_new_phrase_and_ignores_steady_ones():
    items = [_it(1, "Sodium-ion battery pilot line opens", 3), _it(2, "Sodium-ion battery cathode award", 5),
             _it(3, "Sodium-ion battery supply chain study", 9)]
    items += [_it(10 + k, "Grid reliability report", 20 + k * 6) for k in range(8)]
    items += [_it(30, "Grid reliability outlook", 2), _it(31, "Grid reliability winter plan", 4)]
    radar = emerging_terms(items, NOW, {"energy": lambda i: i["group"] == "energy"})["lenses"]["energy"]
    terms = {r["term"]: r for r in radar}
    assert "sodium-ion battery" in terms and terms["sodium-ion battery"]["new"]
    assert terms["sodium-ion battery"]["recent"] == 3
    assert "grid reliability" not in terms, "a steady topic is not emerging"


def test_phrases_only_from_adjacent_words():
    from tracker.infer import _terms
    t = _terms("Operation Economic Outcast Disrupts Shadow Banking")
    assert "operation outcast" not in t and "shadow banking" in t


def test_radar_drops_filler_and_title_case_names():
    from tracker.infer import _names, _terms
    assert _names("Treasury Sanctions Network Funding Cyber Attacks") == {}          # Title Case: no names
    assert "jerome powell" in _names("Fed chair Jerome Powell speaks on rates")
    t = _terms("Responding to AI-Enabled Cyber Incidents: detect and disclose")
    assert not any(x in t for x in ("detect disclose", "responding ai-enabled", "and", "detect"))
    assert "ai-enabled cyber" in t
    assert "dillard dillard" not in _terms("Dillard Dillard settlement")
