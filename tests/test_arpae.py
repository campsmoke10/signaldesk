"""ARPA-E Investor Hub table parsing and the rendered-page strategy (offline).

Rows copied from the live page on 2026-11-29 (email addresses replaced: the parser
must drop mailto links anyway)."""
import json
from datetime import datetime, timezone

from tracker import adapters, heal
from tracker.fetch import Fetcher
from tracker.run import main
import yaml

HUB = """<html><body><main><h2>Opportunities to Invest</h2><table><thead><tr>
<th>Company Name</th><th>Technical Area</th><th>Funding Stage</th><th>Associated ARPA-E Program</th><th>Company Website/Contact</th></tr></thead><tbody>
<tr><td><a href="/programs-and-initiatives/search-all-projects/low-cost-long-duration-electrical-energy-storage-using-co2-based-pumped-thermal-energy-storage-ptes-system">Echogen Power Systems (DE), Inc.</a></td>
<td>Grid</td><td>Late Stage (Series C - F)</td><td><a href="/programs-and-initiatives/view-all-programs/days">DAYS</a></td><td><a href="https://echogen.com">Website</a></td></tr>
<tr><td><a href="/programs-and-initiatives/search-all-projects/virtus-solis-wireless-power-transfer">Virtus Solis Technologies, Inc.</a></td>
<td>Grid</td><td>Early Stage (Series A - B)</td><td><a href="/programs-and-initiatives/view-all-programs/vision-open-2024">Vision OPEN 2024</a></td><td><a href="mailto:someone@example.com?subject=from Investor Hub">Email</a></td></tr>
</tbody></table></main></body></html>"""


def test_table_rows_become_items_without_emails():
    items = adapters.parse_table(HUB, "https://arpa-e.energy.gov/investor-hub", drop_columns=("Company Website/Contact",))
    assert [i["title"] for i in items] == ["Echogen Power Systems (DE), Inc.", "Virtus Solis Technologies, Inc."]
    e = items[0]
    assert e["url"].startswith("https://arpa-e.energy.gov/programs-and-initiatives/search-all-projects/")
    assert e["summary"] == "Technical Area: Grid; Funding Stage: Late Stage (Series C - F); Associated ARPA-E Program: DAYS"
    assert "mailto" not in json.dumps(items) and "example.com" not in json.dumps(items)


def test_funding_stage_change_is_recorded_as_revision(tmp_path):
    srcs = {"settings": {"user_agent": "t {email}"}, "watchlist": [], "sources": [{
        "id": "hub", "name": "Hub", "org": "ARPA-E", "group": "energy", "type": "table", "render": True,
        "url": "https://arpa-e.energy.gov/investor-hub", "drop_columns": ["Company Website/Contact"]}]}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(srcs))
    fx = tmp_path / "fx"
    fx.mkdir()
    (fx / "map.json").write_text(json.dumps({"https://arpa-e.energy.gov/investor-hub": "h.html"}))
    args = ["--fixtures", str(fx), "--data", str(tmp_path / "d"), "--sources", str(tmp_path / "s.yaml")]
    (fx / "h.html").write_text(HUB)
    main(args + ["--now", "2026-11-28T12:00:00+00:00"])
    (fx / "h.html").write_text(HUB.replace("Early Stage (Series A - B)", "Late Stage (Series C - F)"))
    main(args + ["--now", "2026-11-29T12:00:00+00:00"])
    items = {i["title"]: i for i in json.loads((tmp_path / "d" / "items.json").read_text())["items"]}
    vs = items["Virtus Solis Technologies, Inc."]
    assert vs["revisions"][0]["changes"][0]["field"] == "summary"
    assert "Early Stage" in vs["revisions"][0]["changes"][0]["was"]
    assert len(items) == 2, "rows keep stable ids across runs"
