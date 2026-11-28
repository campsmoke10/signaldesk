"""Offline tests for the self-healing ladder and the inference engine.

Run: python -m pytest -q
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from tracker import adapters, heal
from tracker.fetch import Fetcher
from tracker.infer import Engine
from tracker.run import main

ROOT = Path(__file__).resolve().parent.parent
NOW = "2026-11-27T12:00:00+00:00"

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>T</title><link>https://example.gov</link>
<description>d</description>
<item><title>Federal Reserve issues FOMC statement</title><link>https://example.gov/a1</link>
<pubDate>Wed, 25 Nov 2026 19:00:00 GMT</pubDate><description>The Committee decided to lower the target range for the federal funds rate by 25 basis points.</description></item>
<item><title>Agencies announce dollar thresholds for truth in lending rules</title><link>https://example.gov/a2</link>
<pubDate>Tue, 24 Nov 2026 19:00:00 GMT</pubDate></item>
</channel></rss>"""

# Two layouts of the same press-release list: v2 is a full redesign (new tags, new classes).
HTML_V1 = """<html><body><nav><a href="/about/">About the department and its mission</a></nav>
<div class="view-content">
 <div class="row"><time>November 23, 2026</time><h3><a href="/news/press-releases/sb0699">Treasury Identifies Billions in Potential Shadow Banking</a></h3></div>
 <div class="row"><time>November 20, 2026</time><h3><a href="/news/press-releases/sb0698">Operation Targets Regime Insiders in the Oil Sector Abroad</a></h3></div>
 <div class="row"><time>November 18, 2026</time><h3><a href="/news/press-releases/sb0697">Treasury Releases Monthly Statement of the Public Debt Figures</a></h3></div>
</div><footer><a href="/privacy/">Privacy policy and website terms of use</a></footer></body></html>"""

HTML_V2 = """<html><body><header><a href="/contact/">Contact the press office today please</a></header>
<main><ul class="news-list-2027">
 <li class="card"><a class="card__link" href="/news/press-releases/sb0702"><span>Statement on New Tariff Schedule for Critical Minerals Imports</span></a><p class="meta">Published 2026-11-26</p></li>
 <li class="card"><a class="card__link" href="/news/press-releases/sb0701"><span>Readout of Secretary Meeting With Finance Ministers Group</span></a><p class="meta">Published 2026-11-25</p></li>
 <li class="card"><a class="card__link" href="/news/press-releases/sb0700"><span>Treasury Announces Sanctions on Shadow Fleet Oil Network</span></a><p class="meta">Published 2026-11-24</p></li>
</ul>
<div class="promo"><a href="/subscribe/">Subscribe to our email updates for news</a></div></main></body></html>"""

HOME_WITH_FEED = """<html><head><link rel="alternate" type="application/rss+xml" href="/new-feed.xml"></head>
<body><p>Moved our feed.</p></body></html>"""


def make_fixtures(tmp: Path, mapping: dict, files: dict) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (tmp / name).write_text(body)
    (tmp / "map.json").write_text(json.dumps(mapping))
    return tmp


def fetcher(fx: Path) -> Fetcher:
    return Fetcher("test-agent", fixtures=fx)


# ── adapters ─────────────────────────────────────────────────────────────

def test_feed_parses_and_classifies():
    items = adapters.parse_feed(FEED, "https://example.gov")
    assert len(items) == 2
    assert items[0]["doc_type"] == "fomc_statement"
    assert items[0]["published"].day == 25


def test_heuristic_survives_full_redesign():
    v1, d1 = adapters.heuristic_extract(HTML_V1, "https://home.treasury.gov/news/press-releases")
    v2, d2 = adapters.heuristic_extract(HTML_V2, "https://home.treasury.gov/news/press-releases")
    assert [i["url"].rsplit("/", 1)[1] for i in v1] == ["sb0699", "sb0698", "sb0697"]
    assert [i["url"].rsplit("/", 1)[1] for i in v2] == ["sb0702", "sb0701", "sb0700"]
    assert all(i["published"] for i in v1 + v2), "dates should be found near each link"
    assert not any("privacy" in i["url"] or "subscribe" in i["url"] for i in v1 + v2)
    assert d1["chosen_signature"] != d2["chosen_signature"]


def test_date_formats():
    for s in ["November 23, 2026", "Nov. 23, 2026", "23 November 2026", "2026-11-23", "11/23/2026"]:
        assert adapters.find_date(s).date().isoformat() == "2026-11-23", s


# ── healing ladder ───────────────────────────────────────────────────────

def test_dead_feed_heals_via_discovery_and_is_learned(tmp_path):
    src = {"id": "x", "name": "X", "group": "us_federal", "type": "feed",
           "url": "https://example.gov/old.xml", "home": "https://example.gov/"}
    fx = make_fixtures(tmp_path, {
        "https://example.gov/old.xml": "HTTP 404",
        "https://example.gov/": "home.html",
        "https://example.gov/new-feed.xml": "feed.xml",
    }, {"home.html": HOME_WITH_FEED, "feed.xml": FEED})
    state = {}
    items, res = heal.collect(src, fetcher(fx), state, [])
    assert len(items) == 2 and res["healed"] and res["url_used"] == "https://example.gov/new-feed.xml"
    assert state["learned"]["x"]["streak"] == 1
    heal.collect(src, fetcher(fx), state, [])
    assert state["learned"]["x"]["streak"] == 2
    # third run: the learned URL is now tried first
    _, res3 = heal.collect(src, fetcher(fx), state, [])
    assert res3["attempts"][0]["url"] == "https://example.gov/new-feed.xml"


def test_learned_fix_forgotten_when_primary_recovers(tmp_path):
    src = {"id": "x", "name": "X", "group": "us_federal", "type": "feed", "url": "https://example.gov/old.xml"}
    fx = make_fixtures(tmp_path, {"https://example.gov/old.xml": "feed.xml"}, {"feed.xml": FEED})
    state = {"learned": {"x": {"strategy": "feed", "url": "https://example.gov/elsewhere.xml", "streak": 1}}}
    _, res = heal.collect(src, fetcher(fx), state, [])
    assert res["success"] and not res["healed"] and "x" not in state["learned"]


def test_total_failure_reports_failing_then_alert(tmp_path):
    src = {"id": "dead", "name": "Dead", "group": "international", "type": "html",
           "url": "https://gone.example.org/news"}
    fx = make_fixtures(tmp_path, {}, {})
    state = {}
    now = datetime.fromisoformat(NOW)
    for _ in range(3):
        _, res = heal.collect(src, fetcher(fx), state, [])
        row = heal.update_health(src, res, 0, 0, state, now)
    assert row["status"] == "failing" and row["consecutive_failures"] == 3


def test_degraded_when_item_count_collapses(tmp_path):
    src = {"id": "d", "name": "D", "group": "us_federal", "type": "feed", "url": "u"}
    state = {"health": {"d": {"history": [20, 22, 21, 20], "consecutive_failures": 0,
                              "last_success": None, "last_new_item": NOW}}}
    res = {"success": True, "healed": False, "strategy": "feed", "url_used": "u", "attempts": []}
    row = heal.update_health(src, res, 2, 1, state, datetime.fromisoformat(NOW))
    assert row["status"] == "degraded"


# ── inference ────────────────────────────────────────────────────────────

def test_scoring_is_explainable():
    eng = Engine(yaml.safe_load((ROOT / "themes.yaml").read_text()))
    it = {"title": "Federal Reserve issues FOMC statement", "doc_type": "fomc_statement",
          "summary": "The Committee decided to lower the target range for the federal funds rate.",
          "published": "2026-11-25T19:00:00+00:00", "first_seen": NOW}
    eng.score_item(it, 1.4, datetime.fromisoformat(NOW))
    assert it["themes"][0]["id"] == "monetary_policy"
    assert it["lean"] == "easing"
    assert it["breakdown"]["doc_type_boost"] == 1.6
    assert "importance" in it["breakdown"]["formula"]


def test_tariffs_wildcard_and_no_partial_word_hits():
    eng = Engine(yaml.safe_load((ROOT / "themes.yaml").read_text()))
    it = {"title": "New tariffs on imports announced", "summary": "", "doc_type": "release",
          "published": None, "first_seen": NOW}
    eng.score_item(it, 1.0, datetime.fromisoformat(NOW))
    assert any(t["id"] == "trade_tariffs" for t in it["themes"])
    it2 = {"title": "Said the chairman", "summary": "", "doc_type": "release", "published": None, "first_seen": NOW}
    eng.score_item(it2, 1.0, datetime.fromisoformat(NOW))
    assert not any(t["id"] == "tech_ai_semis" for t in it2["themes"]), "'ai' must not match inside 'said'"


def test_end_to_end_run_writes_outputs(tmp_path):
    sources = {"settings": {"user_agent": "t {email}"},
               "sources": [{"id": "f", "name": "F", "org": "Fed", "group": "us_federal", "weight": 1.4,
                            "type": "feed", "url": "https://example.gov/feed.xml"},
                           {"id": "t", "name": "T", "org": "Treasury", "group": "us_federal", "weight": 1.3,
                            "type": "html", "url": "https://home.treasury.gov/news/press-releases",
                            "link_pattern": "/news/press-releases/[a-z]{2}\\d+"}],
               "watchlist": []}
    (tmp_path / "sources.yaml").write_text(yaml.safe_dump(sources))
    fx = make_fixtures(tmp_path / "fx", {
        "https://example.gov/feed.xml": "feed.xml",
        "https://home.treasury.gov/news/press-releases": "t.html"}, {"feed.xml": FEED, "t.html": HTML_V2})
    out = tmp_path / "data"
    assert main(["--fixtures", str(fx), "--data", str(out), "--sources", str(tmp_path / "sources.yaml"),
                 "--now", NOW]) == 0
    items = json.loads((out / "items.json").read_text())["items"]
    health = json.loads((out / "health.json").read_text())
    signals = json.loads((out / "signals.json").read_text())
    assert len(items) == 5 and health["counts"] == {"ok": 2}
    assert signals["provisional"] is True
    # second run: nothing new, first_seen preserved
    main(["--fixtures", str(fx), "--data", str(out), "--sources", str(tmp_path / "sources.yaml"), "--now", NOW])
    h2 = json.loads((out / "health.json").read_text())
    assert all(r["new_items"] == 0 for r in h2["sources"])


def test_wildcards_do_not_overmatch():
    """Regression: import* matched 'important'; ban* matched 'banking'."""
    eng = Engine(yaml.safe_load((ROOT / "themes.yaml").read_text()))
    it = {"title": "Basel Committee assessment of global systemically important banks", "summary": "",
          "doc_type": "release", "published": None, "first_seen": NOW}
    eng.score_item(it, 1.0, datetime.fromisoformat(NOW))
    assert not any(t["id"] == "trade_tariffs" for t in it["themes"])
    assert it["lean"] == "neutral"


def test_designation_act_is_not_sanctions_and_multiword_stars():
    eng = Engine(yaml.safe_load((ROOT / "themes.yaml").read_text()))
    a = {"title": "S. 2887, Route 66 National Historic Trail Designation Act", "summary": "",
         "doc_type": "release", "published": None, "first_seen": NOW}
    b = {"title": "Payments systems Memorandum of Understanding", "summary": "",
         "doc_type": "release", "published": None, "first_seen": NOW}
    eng.score_item(a, 1.0, datetime.fromisoformat(NOW))
    eng.score_item(b, 1.0, datetime.fromisoformat(NOW))
    assert a["themes"] == []
    assert b["themes"][0]["id"] == "banking_financial_stability"
