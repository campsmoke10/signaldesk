"""Entry point: python -m tracker.run

Fetches every enabled source through the self-healing ladder, merges new items
into the rolling archive, re-scores everything, and writes the JSON files the
interface reads (docs/data/*.json).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yaml

from . import digest, fedcal, fiscal, ftc, heal, legis, markets, opportunity, recession, trades
from .fetch import Fetcher, build_user_agent
from .infer import Engine, emerging_terms, item_date

ROOT = Path(__file__).resolve().parent.parent


def canonical(url: str) -> str:
    p = urlsplit(url.strip())
    return urlunsplit((p.scheme.lower(), p.netloc.lower().replace("www.", ""), p.path.rstrip("/"), p.query, ""))


def item_id(url: str) -> str:
    return hashlib.sha1(canonical(url).encode()).hexdigest()[:16]


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str))
    tmp.replace(path)


WATCHED_META = ("source_updated", "text_updated", "latest_action")


def track_changes(old: dict, new: dict, pub: str | None, now: datetime) -> None:
    """Record silent edits: a changed title, summary, source timestamp or re-posting date."""
    stamp = now.isoformat(timespec="seconds")
    om, nm = old.setdefault("meta", {}), new.get("meta", {})
    if new["doc_type"] == "bill:update":
        if nm.get("latest_action") != om.get("latest_action"):
            old["published"] = stamp                         # a new action: resurface the bill
        elif nm.get("text_updated") and om.get("text_updated") and nm["text_updated"] != om["text_updated"]:
            nm["silent_text"] = True
            old["published"] = stamp
        old.update({"title": new["title"], "summary": new["summary"]})
        om.update(nm)
        return
    changes = []
    if new["title"] != old["title"]:
        changes.append({"field": "title", "was": old["title"]})
    if new["summary"] and old.get("summary") and new["summary"] != old["summary"]:
        changes.append({"field": "summary", "was": old["summary"][:300]})
    if pub and old.get("published") and pub[:10] != old["published"][:10]:
        changes.append({"field": "posted date", "was": old["published"]})
    for k in WATCHED_META:
        if nm.get(k) and om.get(k) and nm[k] != om[k]:
            changes.append({"field": k, "was": om[k]})
    if changes:
        old.setdefault("revisions", []).append({"at": stamp, "changes": changes})
        old["title"], old["summary"] = new["title"], new["summary"] or old.get("summary", "")
        om.update({k: v for k, v in nm.items() if v is not None})


class _NoFetch:
    """Offline runs never fetch transcripts."""
    def get(self, url, **kw):
        raise RuntimeError("offline")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", type=Path, help="offline mode: serve URLs from this folder")
    ap.add_argument("--data", type=Path, default=ROOT / "docs" / "data")
    ap.add_argument("--sources", type=Path, default=ROOT / "sources.yaml")
    ap.add_argument("--themes", type=Path, default=ROOT / "themes.yaml")
    ap.add_argument("--now", help="override the clock (ISO 8601), for tests")
    ap.add_argument("--only", help="run a single source id")
    ap.add_argument("--jurisdiction", type=Path, help="alternate jurisdiction.yaml (tests)")
    args = ap.parse_args(argv)

    now = datetime.fromisoformat(args.now) if args.now else datetime.now(timezone.utc)
    cfg = yaml.safe_load(args.sources.read_text())
    settings = cfg.get("settings", {})
    engine = Engine(yaml.safe_load(args.themes.read_text()))
    fetcher = Fetcher(build_user_agent(settings.get("user_agent", "SignalDesk/1.0 ({email})")),
                      timeout=settings.get("timeout_seconds", 25),
                      delay=settings.get("polite_delay_seconds", 1.5), fixtures=args.fixtures)

    data = args.data
    state = load_json(data / "state.json", {})
    state.setdefault("tracking_since", now.isoformat(timespec="seconds"))
    archive = {i["id"]: i for i in load_json(data / "items.json", {"items": []})["items"]}
    sources = [s for s in cfg["sources"] if s.get("enabled", True)]
    if args.only:
        sources = [s for s in sources if s["id"] == args.only]
    weights = {s["id"]: float(s.get("weight", 1.0)) for s in cfg["sources"]}
    RECORD_TYPES = {"federal_register", "sec_8k", "senate_hearings", "house_committees", "congress_api"}
    channels = {s["id"]: s.get("channel") or ("record" if s["type"] in RECORD_TYPES or "govinfo.gov" in s.get("url", "")
                                                 else "press") for s in cfg["sources"]}

    health_rows = []
    for src in sources:
        src.setdefault("max_items", settings.get("max_items_per_source", 40))
        print(f"→ {src['id']:<22}", end=" ", flush=True)
        raw, result = heal.collect(src, fetcher, state, cfg.get("watchlist", []), now)
        new = 0
        for r in raw:
            legis.enrich(r, src, now)
            iid = item_id(r.get("uid") or r["url"])
            pub = r["published"].isoformat(timespec="seconds") if r.get("published") else None
            if iid in archive:
                track_changes(archive[iid], r, pub, now)
                continue
            new += 1
            archive[iid] = {
                "id": iid, "source_id": src["id"], "source_name": src["name"], "org": src.get("org"),
                "group": src["group"], "title": r["title"], "url": r["url"], "summary": r["summary"],
                "published": pub, "first_seen": now.isoformat(timespec="seconds"),
                "doc_type": r["doc_type"], "meta": r.get("meta", {}),
            }
        row = heal.update_health(src, result, len(raw), new, state, now)
        health_rows.append(row)
        print(f"{row['status']:<9} {len(raw):>3} found, {new:>3} new  via {row['strategy']}")

    # market prices and trades (skipped when --only runs a single source)
    if not args.only and cfg.get("markets"):
        prev_mk = load_json(data / "markets.json", {})
        mk, mh = markets.collect(cfg["markets"], cfg.get("spreads", []), fetcher, prev_mk, now)
        health_rows.append(mh)
        if cfg.get("crypto"):
            mk["crypto"], ch = markets.crypto_collect(fetcher, cfg["crypto"], prev_mk.get("crypto", {}), now)
            health_rows.append(ch)
            print(f"→ {'crypto':<22} {ch['status']:<9} {ch['items_found']} coins")
        write_json(data / "markets.json", mk)
        print(f"→ {'markets':<22} {mh['status']:<9} {mh['items_found']} instruments")
    if not args.only and cfg.get("trades"):
        sec_src = next((s for s in cfg["sources"] if s["type"] == "sec_8k"), {})
        tcache = load_json(data / "trades_cache.json", {})
        juris = yaml.safe_load((ROOT / "jurisdiction.yaml").read_text()) if not args.jurisdiction else \
            yaml.safe_load(args.jurisdiction.read_text())
        td, th = trades.collect(fetcher, cfg["trades"], cfg.get("watchlist", []),
                                sec_src.get("url", "https://data.sec.gov/submissions/CIK{cik}.json"),
                                list(archive.values()), juris, tcache, now)
        write_json(data / "trades.json", td)
        write_json(data / "trades_cache.json", tcache)
        health_rows += th
        print(f"→ {'trades':<22} {th[0]['status']:<9} {th[0]['message']}")

    if not args.only and cfg.get("fiscal", {}).get("enabled"):
        fd, fh = fiscal.collect(fetcher, load_json(data / "fiscal.json", {}), now)
        write_json(data / "fiscal.json", fd)
        health_rows.append(fh)
        print(f"→ {'fiscal':<22} {fh['status']:<9} {fh['message']}")

    # sources that were not run this time keep their previous health row
    old_rows = {r["id"]: r for r in load_json(data / "health.json", {"sources": []})["sources"]}
    ran = {r["id"] for r in health_rows}
    active_ids = {s["id"] for s in cfg["sources"] if s.get("enabled", True)} | {"markets", "trades", "fiscal", "crypto", "recession", "opportunity", "calendar"}
    health_rows += [r for sid, r in old_rows.items() if sid not in ran and sid in active_ids]

    if not args.only and cfg.get("recession", {}).get("enabled"):
        rd, rh = recession.collect(fetcher, cfg["recession"], load_json(data / "recession.json", {}), now)
        write_json(data / "recession.json", rd)
        health_rows.append(rh)
        print(f"→ {'recession':<22} {rh['status']:<9} {rh['message']}")

    # retention and re-scoring
    cutoff = now - timedelta(days=settings.get("retention_days", 120))
    items = [i for i in archive.values() if item_date(i) >= cutoff and i["source_id"] in weights]
    dg_path = ROOT / "digest.yaml"
    if dg_path.exists():
        scanner = digest.Scanner(yaml.safe_load(dg_path.read_text()), yaml.safe_load(args.themes.read_text())
                                 if getattr(args, "themes", None) else yaml.safe_load((ROOT / "themes.yaml").read_text()))
        dcache = load_json(data / "digests.json", {})
        congress = [i for i in items if i["group"] == "legislative"]
        dstats = digest.run(congress, fetcher if not args.fixtures else _NoFetch(), scanner, dcache, now)
        write_json(data / "digests.json", dcache)
        print(f"→ {'congress digests':<22} {dstats}")
    for it in items:
        engine.score_item(it, weights.get(it["source_id"], 1.0), now)
    items.sort(key=lambda i: (-i["rank_score"], i["title"]))
    signals = engine.signals(items, now, datetime.fromisoformat(state["tracking_since"]))
    legis.annotate_quiet(items, channels, now, item_date)
    lenses = {
        "all": lambda i: True,
        "energy": lambda i: i["group"] == "energy",
        "un": lambda i: (i.get("org") or "").startswith("UN"),
        "congress": lambda i: i["group"] == "legislative",
        "us_federal": lambda i: i["group"] == "us_federal",
    }
    signals["radar"] = emerging_terms(items, now, lenses)
    signals["funding"] = [i["id"] for i in sorted(
        (i for i in items if i["doc_type"] in ("funding_opportunity", "funding_award")),
        key=lambda i: item_date(i), reverse=True)[:40]]
    bills = legis.build_bills(items, item_date)
    if any(i["source_id"].startswith("ftc") for i in items):
        matcher = None
        tick_url = (cfg.get("trades") or {}).get("sec_tickers", "https://www.sec.gov/files/company_tickers.json")
        try:
            matcher = ftc.Matcher(json.loads(fetcher.get(tick_url).text), cfg.get("ftc_aliases", {}))
        except Exception as e:      # matching is a bonus; the FTC items still show without it
            print(f"  FTC company matching unavailable: {str(e)[:100]}")
        write_json(data / "ftc.json", ftc.build(items, matcher, item_date))

    if not args.only and not args.fixtures:
        cd, ch = fedcal.collect(fetcher, now)
        write_json(data / "calendar.json", cd)
        health_rows.append(ch)
        print(f"→ {'calendar':<22} {ch['status']:<9} {ch['message']}")

    if not args.only and cfg.get("opportunity", {}).get("enabled") and not args.fixtures:
        sec = Fetcher(fetcher.session.headers["User-Agent"], delay=cfg["opportunity"].get("sec_delay", 0.15))
        tcache = load_json(data / "trades_cache.json", {})
        od, oh = opportunity.build(cfg["opportunity"], data, ROOT / "cache", fetcher, sec, now, items, signals,
                                   load_json(data / "trades.json", {}), load_json(data / "recession.json", {}), tcache,
                                   markets=load_json(data / "markets.json", {}))
        write_json(data / "opportunity.json", od)
        write_json(data / "trades_cache.json", tcache)
        health_rows.append(oh)
        print(f"→ {'opportunity':<22} {oh['status']:<9} {oh['message']}")

    counts = {}
    for r in health_rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    write_json(data / "items.json", {"generated": now.isoformat(timespec="seconds"), "count": len(items), "items": items})
    write_json(data / "signals.json", signals)
    write_json(data / "bills.json", {"generated": now.isoformat(timespec="seconds"),
                                     "congress": legis.current_congress(now), "count": len(bills),
                                     "stages": legis.STAGES, "bills": bills})
    write_json(data / "health.json", {
        "generated": now.isoformat(timespec="seconds"), "counts": counts,
        "sources": sorted(health_rows, key=lambda r: (r["group"], r["name"])),
        "watchlist": cfg.get("watchlist", []),
        "registry": [{k: s.get(k) for k in ("id", "name", "org", "group", "type", "weight", "url")} for s in cfg["sources"]],
        "learned_fixes": state.get("learned", {}),
    })
    write_json(data / "state.json", state)

    broken = [r for r in health_rows if r["status"] == "failing" and r.get("consecutive_failures", 0) >= 3]
    alert = data / "alerts.md"
    if broken:
        lines = ["SignalDesk found sources that failed 3 or more runs in a row, even after self-healing.\n"]
        for r in broken:
            lines.append(f"- **{r['name']}** (`{r['id']}`): {r['message']}")
            for a in r["attempts"][-4:]:
                lines.append(f"  - {a['strategy']} {a['url']} -> {a['result']} {a.get('detail', '')}")
        lines.append("\nFix: open sources.yaml and update the url, add alt_urls, or set enabled: false.")
        alert.write_text("\n".join(lines))
    elif alert.exists():
        alert.unlink()

    print(f"\nDone: {len(items)} items in archive, statuses {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
