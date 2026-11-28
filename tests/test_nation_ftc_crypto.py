"""Offline tests for fiscal data, FTC watch and crypto, using real records from 2026-11-27."""
import json
from datetime import datetime, timezone

import yaml

from tests import real_samples as R
from tracker import fiscal, ftc, markets
from tracker.fetch import Fetcher
from tracker.infer import item_date
from pathlib import Path

NOW = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parent.parent
FD = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"


def fx(tmp, mapping, files):
    for k, v in files.items():
        (tmp / k).write_text(v)
    (tmp / "map.json").write_text(json.dumps(mapping))
    return Fetcher("t", fixtures=tmp)


def fiscal_fixtures(tmp):
    mts_rows = [{"record_date": "2026-10-31", "classification_desc": n, "current_month_rcpt_outly_amt": m,
                 "current_fytd_rcpt_outly_amt": f, "prior_fytd_rcpt_outly_amt": p, "record_fiscal_year": "2027",
                 "src_line_nbr": str(i + 1)} for i, (n, m, f, p) in enumerate(R.MTS9)]
    ag = {"results": [{"agency_name": n, "abbreviation": a, "agency_slug": sl, "budget_authority_amount": b,
                       "obligated_amount": o, "outlay_amount": None, "percentage_of_total_budget_authority": sh,
                       "active_fy": "2026"} for n, a, sl, b, o, sh in R.AGENCIES]}
    return fx(tmp, {
        f"{FD}/v2/accounting/od/debt_to_penny?sort=-record_date&page[size]=400&fields=record_date,tot_pub_debt_out_amt,debt_held_public_amt,intragov_hold_amt": "d.json",
        f"{FD}/v1/accounting/mts/mts_table_9?sort=-record_date&page[size]=1&fields=record_date": "l.json",
        f"{FD}/v1/accounting/mts/mts_table_9?filter=record_date:eq:2026-10-31&sort=src_line_nbr&page[size]=200": "m.json",
        "https://api.usaspending.gov/api/v2/references/toptier_agencies/?sort=budget_authority_amount&order=desc": "a.json",
    }, {"d.json": json.dumps({"data": R.DEBT}), "l.json": json.dumps({"data": [{"record_date": "2026-10-31"}]}),
        "m.json": json.dumps({"data": mts_rows}), "a.json": json.dumps(ag)})


def test_fiscal_collect_real_records(tmp_path):
    data, health = fiscal.collect(fiscal_fixtures(tmp_path), {}, NOW)
    assert data["debt"]["total"] == 40770711005867.60 and data["debt"]["as_of"] == "2026-11-25"
    m = data["mts"]
    rec = {r["name"]: r for r in m["receipts"]}
    out = {r["name"]: r for r in m["outlays"]}
    assert len(rec) == 9 and len(out) == 19
    assert rec["Customs Duties"]["change_pct"] == -38.7
    assert out["National Defense"]["change_pct"] == 29.0
    assert round(m["totals"]["deficit_fytd"] / 1e9, 1) == 404.1
    assert m["through_month"] == "October"
    assert data["agencies"]["rows"][0]["abbr"] == "HHS"
    assert health["status"] == "degraded" and "interest" in health["message"], "missing interest feed is reported, not fatal"


def ftc_items():
    items = []
    for i, (t, slug, d) in enumerate(R.FTC_PRESS):
        items.append({"id": f"p{i}", "source_id": "ftc-press", "title": t, "summary": "",
                      "url": f"https://www.ftc.gov/news-events/news/press-releases/{slug or 'x' + str(i)}",
                      "published": datetime.strptime(d, "%a, %d %b %Y %H:%M:%S %z").isoformat(), "first_seen": NOW.isoformat()})
    for i, t in enumerate(R.FTC_HSR):
        items.append({"id": f"h{i}", "source_id": "ftc-hsr", "title": t, "summary": "",
                      "url": f"https://www.ftc.gov/legal-library/browse/early-termination-notices/{t.split(':')[0]}",
                      "published": "2026-10-28T00:00:00+00:00", "first_seen": NOW.isoformat()})
    return items


def test_ftc_classification_and_company_matching():
    aliases = yaml.safe_load((ROOT / "sources.yaml").read_text())["ftc_aliases"]
    out = ftc.build(ftc_items(), ftc.Matcher(R.SEC_TICKERS, aliases), item_date)
    class ByPrefix(dict):
        def __getitem__(self, k):
            return next(v for t, v in self.items() if t.startswith(k))
    by_title = ByPrefix({r["title"]: r for r in out["all"]})
    tick = lambda key: [c["ticker"] for c in by_title[key]["companies"]]
    assert by_title["FTC Sues to Block Veterinary S"]["action"] == "merger_challenge"
    assert tick("FTC Sues to Block Veterinary S") == ["COR"], "MWI resolves to Cencora through the alias"
    assert by_title["FTC Grants In Part and Denies "]["action"] == "order_change" and tick("FTC Grants In Part and Denies ") == ["NOC"]
    assert by_title["FTC Finalizes Order Resolving "]["action"] == "merger_order" and tick("FTC Finalizes Order Resolving ") == ["RGR"]
    assert by_title["Ten Additional States Join FTC"]["action"] == "lawsuit" and tick("Ten Additional States Join FTC") == ["DG"]
    assert tick("Five States Join FTC Lawsuit A") == ["HIMS"]
    assert by_title["SHEIN to Pay $100 Million Over"]["companies"] == [], "private company: no ticker"
    ter = by_title["20270047: Teradyne"]
    assert ter["action"] == "hsr_early" and {c["ticker"]: c["role"] for c in ter["companies"]} == {"TER": "buyer", "FORM": "target"}
    assert tick("20270043: PT Danantara") == ["HPK"]
    assert all("TGT" not in tick(k) and "AAPL" not in tick(k) for k in by_title), "no false matches on common words"


def test_crypto_top10_excludes_staked_copies(tmp_path):
    data = [{"rank": r, "id": i, "symbol": s, "name": n, "last_updated": R.CRYPTO_UPDATED,
             "quotes": {"USD": {"price": p, "market_cap": mc, "percent_change_24h": c}}} for r, i, s, n, p, mc, c in R.CRYPTO]
    cfg = yaml.safe_load((ROOT / "sources.yaml").read_text())["crypto"]
    f = fx(tmp_path, {cfg["url"]: "c.json"}, {"c.json": json.dumps(data)})
    out, health = markets.crypto_collect(f, cfg, {}, NOW)
    syms = [c["symbol"] for c in out["coins"]]
    assert len(syms) == 10 and "STETH" not in syms and syms[-1] == "ZEC"
    assert out["excluded"] == ["Lido Staked Ether"]
    fn = {c["symbol"]: c["function"] for c in out["coins"]}
    assert fn["USDT"].startswith("Stablecoin") and fn["XRP"] == "Payments and settlement" and fn["HYPE"] == "Exchange ecosystem"
    assert health["status"] == "ok"


def test_ftc_grants_petition_is_not_research_funding():
    from tracker.infer import Engine
    eng = Engine(yaml.safe_load((ROOT / "themes.yaml").read_text()))
    it = {"title": "FTC Grants In Part and Denies In Part Northrop Grumman Petition to Set Aside Order", "summary": "",
          "doc_type": "release", "published": None, "first_seen": NOW.isoformat()}
    eng.score_item(it, 1.0, NOW)
    assert not any(t["id"] == "research_funding" for t in it["themes"])
