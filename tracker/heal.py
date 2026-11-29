"""The self-healing ladder.

For every source, strategies are tried in order until one returns items:

  feed sources : configured feed URL -> alternate URLs -> feeds discovered on the
                 home page -> heuristic list extraction from the home page
  html sources : configured CSS selectors (if any) -> heuristic list extraction
                 -> feeds discovered on the page

When a fallback works on two runs in a row it is "learned": it moves to the front
of the line for that source, and the health tab shows the source as healed. If the
learned strategy later fails, it is dropped and the full ladder runs again.
Nothing here edits sources.yaml; the learned fixes live in docs/data/state.json,
so you can always see and undo them.
"""
from __future__ import annotations

import os
import statistics
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from . import adapters, legis
from .fetch import FetchError, Fetcher

LEARN_AFTER = 2          # consecutive successes before a fallback is promoted
DEGRADED_RATIO = 0.3     # fewer than 30% of the usual item count = degraded
STALE_DAYS = 21          # no new item for 21 days = stale


def _root(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}/"


def build_ladder(src: dict) -> list[tuple[str, str]]:
    t = src["type"]
    url = src.get("url", "")
    home = src.get("home") or _root(url)
    if src.get("render"):
        # page content is built by script: load it in a browser first
        ladder = [("rendered", url)]
    elif t == "feed" and src.get("discover"):
        # The URL is a listing page that advertises its own feed: find the feed each run,
        # read the page directly if no feed is found.
        ladder = [("discover", url), ("heuristic", url)] + [("feed", u) for u in src.get("alt_urls", [])]
    elif t == "feed":
        ladder = [("feed", url)] + [("feed", u) for u in src.get("alt_urls", [])]
        ladder += [("discover", home), ("heuristic", home)]
    elif t == "osti_api":
        ladder = [("osti_api", url)]
    elif t == "html":
        ladder = [("selectors", url)] if src.get("item_selector") else []
        ladder += [("heuristic", url)] + [("heuristic", u) for u in src.get("alt_urls", [])]
        ladder += [("discover", url)]
    elif t == "federal_register":
        ladder = [("fr_api", url)]
    elif t == "senate_hearings":
        ladder = [("senate_xml", url)] + [("senate_xml", u) for u in src.get("alt_urls", [])]
    else:
        raise ValueError(f"unknown source type {t}")
    return ladder


def _run_strategy(name: str, url: str, src: dict, fetcher: Fetcher, attempts: list,
                  now: datetime | None = None) -> tuple[list, str, str]:
    """Returns (items, strategy_label, url_that_worked). Empty items = failed."""
    now = now or datetime.now(timezone.utc)
    try:
        if name == "rendered":
            resp = fetcher.render(url, src.get("wait_for"))
        else:
            resp = fetcher.get(url, accept=src.get("accept")) if src.get("accept") else fetcher.get(url)
    except FetchError as e:
        attempts.append({"strategy": name, "url": url, "result": e.kind, "detail": e.detail[:160]})
        return [], name, url
    try:
        if name == "feed":
            items = adapters.parse_feed(resp.text, resp.url)
        elif name == "fr_api":
            items = adapters.parse_federal_register(resp.text, resp.url)
        elif name == "rendered":
            if src.get("type") == "table":
                items = adapters.parse_table(resp.text, resp.url, src.get("table_selector"),
                                             tuple(src.get("drop_columns", [])))
            else:
                items, diag = adapters.heuristic_extract(resp.text, resp.url, src.get("link_pattern"))
                attempts.append({"strategy": "rendered", "url": url, "result": "ok" if items else "no_items",
                                 "detail": diag.get("chosen_signature", "no repeated link list found"),
                                 "candidates": diag.get("candidate_groups", [])})
                return items, name, url
        elif name == "osti_api":
            items = adapters.parse_osti(resp.text, resp.url)
        elif name == "senate_xml":
            items = legis.parse_senate_hearings(resp.text, resp.url, now)
        elif name == "selectors":
            items = adapters.parse_with_selectors(resp.text, resp.url, src["item_selector"],
                                                  src.get("title_selector"), src.get("date_selector"))
        elif name == "heuristic":
            items, diag = adapters.heuristic_extract(resp.text, resp.url, src.get("link_pattern"))
            attempts.append({"strategy": name, "url": url, "result": "ok" if items else "no_items",
                             "detail": diag.get("chosen_signature", "no repeated link list found"),
                             "candidates": diag.get("candidate_groups", [])})
            return items, name, url
        elif name == "discover":
            candidates = adapters.discover_feed_urls(resp.text, resp.url)
            attempts.append({"strategy": "discover", "url": url, "result": "candidates",
                             "detail": f"{len(candidates)} feed candidates"})
            for cand in candidates:
                found, _, _ = _run_strategy("feed", cand, src, fetcher, attempts, now)
                if found:
                    return found, "feed", cand
            return [], name, url
        else:
            items = []
    except Exception as e:   # a parser crash must never take the whole run down
        attempts.append({"strategy": name, "url": url, "result": "parse_error", "detail": str(e)[:160]})
        return [], name, url
    attempts.append({"strategy": name, "url": url, "result": "ok" if items else "no_items",
                     "detail": f"{len(items)} items"})
    return items, name, url


def collect(src: dict, fetcher: Fetcher, state: dict, watchlist: list[dict],
            now: datetime | None = None) -> tuple[list[dict], dict]:
    sid = src["id"]
    learned = state.setdefault("learned", {})
    attempts: list[dict] = []
    items: list[dict] = []
    used = (None, None)

    if src["type"] == "sec_8k":
        ok = 0
        for co in watchlist:
            url = src["url"].replace("{cik}", f"{int(co['cik']):010d}")
            try:
                resp = fetcher.get(url)
                got = adapters.parse_sec_submissions(resp.text, url, co, src.get("lookback_days", 30), now)
                items += got
                ok += 1
                attempts.append({"strategy": "sec_api", "url": url, "result": "ok", "detail": f"{co['name']}: {len(got)} 8-Ks"})
            except (FetchError, ValueError, KeyError) as e:
                attempts.append({"strategy": "sec_api", "url": url, "result": "error", "detail": f"{co['name']}: {str(e)[:120]}"})
        used = ("sec_api", f"{ok}/{len(watchlist)} companies")
        success = ok > 0
        healed = False
    elif src["type"] == "house_committees":
        ok = 0
        for code, cname in src["committees"].items():
            url = src["url"].replace("{code}", code)
            try:
                resp = fetcher.get(url)
                got = adapters.parse_feed(resp.text, url)
                for g in got:
                    extra = legis.house_meeting_meta(g, g["meta"].get("enclosure"))
                    g["doc_type"] = extra.pop("doc_type")
                    g["meta"].update(extra, committee=cname, committee_code=code)
                    g["title"] = f"House {cname}: {g['title']}"
                items += got[: src.get("per_committee", 15)]
                ok += 1
                attempts.append({"strategy": "house_rss", "url": url, "result": "ok", "detail": f"{cname}: {len(got)} meetings"})
            except FetchError as e:
                attempts.append({"strategy": "house_rss", "url": url, "result": e.kind, "detail": f"{cname}: {e.detail[:120]}"})
        used = ("house_rss", f"{ok}/{len(src['committees'])} committees")
        success, healed = ok > 0, False
        if 0 < ok < len(src["committees"]):
            state.setdefault("partial", {})[sid] = f"{len(src['committees']) - ok} committee feed(s) failed"
        else:
            state.setdefault("partial", {}).pop(sid, None)
    elif src["type"] == "congress_api":
        key = os.environ.get(src.get("key_env", "CONGRESS_API_KEY"), "").strip()
        if not key:
            return [], {"success": False, "healed": False, "strategy": None, "url_used": None, "needs_key": True,
                        "attempts": [{"strategy": "congress_api", "url": src["url"], "result": "needs_key",
                                      "detail": f"Set the {src.get('key_env', 'CONGRESS_API_KEY')} secret to enable"}]}
        since = (now or datetime.now(timezone.utc)) - timedelta(days=src.get("lookback_days", 3))
        base = src["url"] + ("&" if "?" in src["url"] else "?")
        # Ladder: date-filtered and sorted -> sorted only -> plain list (if a parameter is ever rejected)
        variants = [f"fromDateTime={since.strftime('%Y-%m-%dT%H:%M:%SZ')}&sort=updateDate+desc&",
                    "sort=updateDate+desc&", ""]
        for i, v in enumerate(variants):
            url = f"{base}{v}format=json&limit=250&api_key={key}"
            shown = url.replace(key, "***")
            try:
                resp = fetcher.get(url)
                items = legis.parse_congress_bills(resp.text, url)
                attempts.append({"strategy": "congress_api", "url": shown, "result": "ok" if items else "no_items",
                                 "detail": f"{len(items)} bills"})
                if items:
                    used = ("congress_api", shown)
                    healed = i > 0
                    break
            except (FetchError, ValueError) as e:
                attempts.append({"strategy": "congress_api", "url": shown, "result": "error",
                                 "detail": str(e).replace(key, "***")[:160]})
        else:
            healed = False
        success = bool(items)
    else:
        ladder = build_ladder(src)
        if src["type"] == "osti_api":
            since = (now or datetime.now(timezone.utc)) - timedelta(days=src.get("lookback_days", 7))
            ladder = [(n, u.replace("{since}", since.strftime("%m/%d/%Y"))) for n, u in ladder]
        primary = ladder[0]
        pref = learned.get(sid)
        if pref and pref.get("streak", 0) >= LEARN_AFTER:
            ladder = [(pref["strategy"], pref["url"])] + [s for s in ladder if s != (pref["strategy"], pref["url"])]
        for name, url in ladder:
            items, label, worked_url = _run_strategy(name, url, src, fetcher, attempts, now)
            if items:
                used = (label, worked_url)
                break
        success = bool(items)
        healed = success and used != primary and not (primary[0] == "discover" and used[0] == "feed")
        # learning bookkeeping
        if success and healed:
            if pref and (pref["strategy"], pref["url"]) == used:
                pref["streak"] = pref.get("streak", 0) + 1
            else:
                learned[sid] = {"strategy": used[0], "url": used[1], "streak": 1,
                                "since": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        elif success and not healed and sid in learned:
            learned.pop(sid)              # primary works again; forget the workaround
        elif not success and sid in learned:
            learned.pop(sid)

    if src.get("include_pattern"):
        import re as _re
        rx = _re.compile(src["include_pattern"], _re.I)
        before = len(items)
        items = [i for i in items if rx.search(f"{i['title']} {i['summary']}")]
        attempts.append({"strategy": "filter", "url": "", "result": "ok",
                         "detail": f"kept {len(items)} of {before} matching {src['include_pattern']}"})
    cap = 1000 if src["type"] in ("sec_8k", "house_committees", "congress_api") else src.get("max_items", 40)
    return items[:cap], {
        "success": success, "healed": healed, "strategy": used[0], "url_used": used[1], "attempts": attempts,
    }


def update_health(src: dict, result: dict, n_items: int, n_new: int, state: dict, now: datetime) -> dict:
    h = state.setdefault("health", {}).setdefault(src["id"], {
        "history": [], "consecutive_failures": 0, "last_success": None, "last_new_item": None})
    if result["success"]:
        h["consecutive_failures"] = 0
        h["last_success"] = now.isoformat(timespec="seconds")
        h["history"] = (h["history"] + [n_items])[-10:]
        if n_new:
            h["last_new_item"] = now.isoformat(timespec="seconds")
    else:
        h["consecutive_failures"] += 1

    blocked = any(a["result"] == "blocked_by_robots" for a in result["attempts"])
    if result.get("needs_key"):
        h["consecutive_failures"] = 0
    prior = h["history"][:-1] if result["success"] else h["history"]
    median = statistics.median(prior) if len(prior) >= 3 else None
    status, message = "ok", "Primary method working."
    if result.get("needs_key"):
        status, message = "needs_key", result["attempts"][0]["detail"] + " (optional; everything else works without it)."
    elif not result["success"]:
        status = "blocked" if blocked else "failing"
        message = ("The site's robots.txt disallows automated access; respecting it." if blocked
                   else f"Every strategy failed ({h['consecutive_failures']} run(s) in a row).")
    elif result["healed"]:
        status, message = "healed", f"Primary failed; recovered with {result['strategy']} at {result['url_used']}."
    elif median and n_items < DEGRADED_RATIO * median:
        status, message = "degraded", f"Found {n_items} items vs. a usual {median:.0f}; the layout may have changed."
    if status == "ok" and state.get("partial", {}).get(src["id"]):
        status, message = "degraded", state["partial"][src["id"]] + "; the rest are working."
    if status in ("ok", "healed") and h["last_new_item"]:
        age = (now - datetime.fromisoformat(h["last_new_item"])).days
        if age > STALE_DAYS:
            status, message = "stale", f"No new items in {age} days."

    return {
        "id": src["id"], "name": src["name"], "org": src.get("org"), "group": src["group"],
        "type": src["type"], "status": status, "message": message, "strategy": result["strategy"],
        "url_used": result["url_used"], "items_found": n_items, "new_items": n_new,
        "consecutive_failures": h["consecutive_failures"], "last_success": h["last_success"],
        "last_new_item": h["last_new_item"], "usual_items": median,
        "attempts": result["attempts"][-12:],
    }
