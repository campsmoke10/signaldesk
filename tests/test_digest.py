"""Congress digest scanner (offline)."""
from pathlib import Path

import yaml

from tracker import digest

ROOT = Path(__file__).resolve().parent.parent
SC = digest.Scanner(yaml.safe_load((ROOT / "digest.yaml").read_text()),
                    yaml.safe_load((ROOT / "themes.yaml").read_text()))
TITLE = "Serial No. 119-37 - EXPORT CONTROL LOOPHOLES: CHIPMAKING TOOLS AND THEIR SUBCOMPONENTS"


def test_transcript_digest():
    d = SC.transcript((ROOT / "tests/fixtures/chrg_sample.htm").read_text(), TITLE)
    assert [w["name"] for w in d["witnesses"]] == ["Dean Ball", "Chris Mcguire", "Kevin Wolf"]
    assert d["speakers"][0]["name"] == "Mr. Huizenga"
    terms = [t["term"] for t in d["terms"]]
    assert "export controls" in terms and "semiconductor manufacturing equipment" in terms
    assert all("yield" not in t and "recognized" not in t for t in terms)
    assert d["key_lines"] and all("recognized" not in s for s in d["key_lines"])
    side = {s["category"]: s for s in d["side_topics"]}
    assert "military strike" in side["military_force"]["quote"]          # the puppies-then-strike case
    assert side["markets_money"]["word"].startswith("crypto")             # crypto in a chips hearing
    main = {m["category"] for m in d["main_alerts"]}
    assert "trade_sanctions" in main                                     # export controls = the subject
    assert "trade_sanctions" not in side


def test_record_index():
    mods = """<mods xmlns="http://www.loc.gov/mods/v3">
    <relatedItem type="constituent"><titleInfo><title>PRAYER</title></titleInfo></relatedItem>
    <relatedItem type="constituent"><titleInfo><title>NATIONAL DEFENSE AUTHORIZATION ACT FOR FISCAL YEAR 2027</title></titleInfo>
      <name type="personal"><namePart>Rogers, Mike</namePart></name></relatedItem>
    <relatedItem type="constituent"><titleInfo><title>TARIFFS ON CANADIAN LUMBER</title></titleInfo>
      <name type="personal"><namePart>Rogers, Mike</namePart></name></relatedItem>
    </mods>"""
    d = SC.record(mods)
    assert d["topics"][0].startswith("NATIONAL DEFENSE") or "TARIFFS ON CANADIAN LUMBER" in d["topics"]
    assert "PRAYER" not in d["topics"] and d["speakers"][0]["name"] == "Rogers, Mike"
    assert any(f["category"] == "trade_sanctions" for f in d["flags"])


def test_boilerplate_summary_and_urls():
    assert digest.is_boilerplate("Metadata download Descriptive Metadata (MODS)")
    assert digest.text_url({"url": "https://www.govinfo.gov/app/details/CHRG-119hhrg64098"}) == \
        "https://www.govinfo.gov/content/pkg/CHRG-119hhrg64098/html/CHRG-119hhrg64098.htm"
    assert digest.text_url({"url": "https://www.govinfo.gov/app/details/CREC-2025-11-20"}).endswith("CREC-2025-11-20/mods.xml")
    assert digest.text_url({"url": "http://docs.house.gov/x"}) is None


def test_pdf_only_stub_and_false_alarm_filters():
    stub = "<pre>INTERIOR, ENVIRONMENT, AND RELATED AGENCIES APPROPRIATIONS FOR 2026 [GRAPHIC NOT AVAILABLE IN TIFF FORMAT]</pre>"
    assert SC.transcript(stub, "Interior")["kind"] == "stub"
    s = ["Trump's trade war with China has undermined export controls.",
         "And we are boots on the ground with these associations.",
         "This is a deep invasion of our privacy.",
         "The agency never had controls to prevent lending to illegal aliens.",
         "See Treasury, Press Release, Treasury Sanctions Company, https://home.treasury.gov/x."]
    side = SC._side_topics(s, "Some hearing")
    cats = {r["category"] for r in side["side"] + side["main"]}
    assert "military_force" not in cats and "ethics_legal" not in cats


def test_names_are_not_terms():
    words = ("Secretary Lutnick said tariffs matter . Secretary Lutnick said tariffs matter . "
             "Secretary Lutnick said tariffs matter . Kimsey thank you . Kimsey thank you . Kimsey thank you").split()
    terms = [t for t, _ in SC._terms(words, {"kimsey"})]
    assert not any("lutnick" in t or "thank" in t for t in terms)
