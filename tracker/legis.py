"""Congress-specific parsing, the bill tracker, and the quiet-publication detector.

Quiet-publication detector (a custom metric; every rule is listed in the Method tab)
An item from a "record" channel (GovInfo, House and Senate committee repositories,
Congress.gov, Federal Register, SEC EDGAR) gets one or more quiet reasons:

  no_press      it moves a bill past the routine stage (committee action or later)
                and no "press" channel item (White House, agency press offices)
                mentions that bill number within 7 days either side
  late_post     it was posted 30+ days after the date of the event or document
  revised       its title, summary or source timestamp changed after we first saw it
  silent_text   Congress.gov reports new bill text but the latest recorded action
                did not change

Why: the government's record channels publish everything, while press channels
publish what someone chose to promote. The gap between them is what "published but
not advertised" means in practice. Introduced bills are excluded from no_press
because thousands are introduced with no press release, and flagging them would be noise.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from .adapters import clean_text, find_date

# ── bill references ──────────────────────────────────────────────────────

_BILL_TYPES = [  # longest first so "H. Con. Res." wins over "H."
    (r"H\.?\s?Con\.?\s?Res\.?", "hconres"), (r"S\.?\s?Con\.?\s?Res\.?", "sconres"),
    (r"H\.?\s?J\.?\s?Res\.?", "hjres"), (r"S\.?\s?J\.?\s?Res\.?", "sjres"),
    (r"H\.?\s?Res\.?", "hres"), (r"S\.?\s?Res\.?", "sres"),
    (r"H\.?\s?R\.?", "hr"), (r"S\.", "s"),
]
BILL_RX = re.compile(r"(?<![A-Za-z.])(" + "|".join(p for p, _ in _BILL_TYPES) + r")\s?(\d{1,5})\b")
TYPE_LABEL = {"hr": "H.R.", "s": "S.", "hres": "H.Res.", "sres": "S.Res.", "hjres": "H.J.Res.",
              "sjres": "S.J.Res.", "hconres": "H.Con.Res.", "sconres": "S.Con.Res."}
TYPE_URL = {"hr": "house-bill", "s": "senate-bill", "hres": "house-resolution", "sres": "senate-resolution",
            "hjres": "house-joint-resolution", "sjres": "senate-joint-resolution",
            "hconres": "house-concurrent-resolution", "sconres": "senate-concurrent-resolution"}


def current_congress(when: datetime) -> int:
    # A new Congress starts January 3 of odd years.
    year = when.year - (1 if (when.year % 2 == 1 and when.month == 1 and when.day < 3) else 0)
    return (year - 1789) // 2 + 1


def _norm_type(raw: str) -> str:
    t = re.sub(r"[\s.]", "", raw).lower()
    return {"hr": "hr", "s": "s", "hres": "hres", "sres": "sres", "hjres": "hjres", "sjres": "sjres",
            "hconres": "hconres", "sconres": "sconres"}.get(t, t)


def find_bills(text: str, congress: int) -> list[str]:
    """Return keys like '119-hr-1234' for every bill number mentioned in text."""
    out = []
    for m in BILL_RX.finditer(text or ""):
        key = f"{congress}-{_norm_type(m.group(1))}-{int(m.group(2))}"
        if key not in out:
            out.append(key)
    return out


def bill_label(key: str) -> str:
    c, t, n = key.split("-")
    return f"{TYPE_LABEL.get(t, t.upper())} {n}"


def bill_url(key: str) -> str:
    c, t, n = key.split("-")
    suffix = {"1": "st", "2": "nd", "3": "rd"}.get(c[-1], "th") if c[-2:] not in ("11", "12", "13") else "th"
    return f"https://www.congress.gov/bill/{c}{suffix}-congress/{TYPE_URL.get(t, t)}/{n}"


# ── GovInfo package IDs ──────────────────────────────────────────────────

# Bill version codes, mapped to the 5-step stage scale used by the tracker.
VERSIONS = {
    "ih": ("Introduced in House", 1), "is": ("Introduced in Senate", 1),
    "rfh": ("Referred in House", 1), "rfs": ("Referred in Senate", 1),
    "rih": ("Referral instructions (House)", 1), "ris": ("Referral instructions (Senate)", 1),
    "rh": ("Reported in House", 2), "rs": ("Reported in Senate", 2),
    "pch": ("Placed on House calendar", 2), "pcs": ("Placed on Senate calendar", 2),
    "rch": ("Reference change (House)", 2), "rcs": ("Reference change (Senate)", 2),
    "eh": ("Passed House (engrossed)", 3), "es": ("Passed Senate (engrossed)", 3),
    "rds": ("Received in Senate", 3), "rdh": ("Received in House", 3),
    "cph": ("Considered and passed House", 3), "cps": ("Considered and passed Senate", 3),
    "eah": ("House amendment to Senate bill", 3), "eas": ("Senate amendment to House bill", 3),
    "ath": ("Agreed to (House)", 3), "ats": ("Agreed to (Senate)", 3),
    "enr": ("Enrolled: passed both chambers", 4),
}
STAGES = {1: "Introduced", 2: "Committee action", 3: "Passed one chamber", 4: "Passed both chambers", 5: "Law"}
PKG_RX = re.compile(r"govinfo\.gov/app/details/([A-Z]+)-([\w-]+)")


def enrich(item: dict, src: dict, now: datetime) -> dict:
    """Add bill references, GovInfo stage data and publication lag to any item."""
    meta = item.setdefault("meta", {})
    congress = current_congress(now)
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    bills = list(meta.get("bills", []))
    m = PKG_RX.search(item.get("url", ""))
    if m:
        coll, rest = m.group(1), m.group(2)
        meta["govinfo"] = f"{coll}-{rest}"
        if coll == "BILLS":
            b = re.match(r"(\d+)([a-z]+?)(\d+)([a-z]+)$", rest)
            if b:
                key = f"{b.group(1)}-{b.group(2)}-{int(b.group(3))}"
                label, stage = VERSIONS.get(b.group(4), (b.group(4).upper(), 1))
                meta.update({"bill_version": b.group(4), "version_label": label, "stage": stage})
                bills.insert(0, key)
                item["doc_type"] = {1: "bill:introduced", 2: "bill:committee", 3: "bill:passed_chamber",
                                    4: "bill:enrolled"}[stage]
                congress = int(b.group(1))
        elif coll == "PLAW":
            meta["stage"] = 5
            item["doc_type"] = "public_law"
        elif coll == "CHRG":
            c = re.match(r"(\d+)", rest)
            hc = int(c.group(1)) if c else congress
            meta["congress"] = hc
            archival = hc < current_congress(now) - 1
            meta["archival"] = archival
            item["doc_type"] = "hearing_transcript_archival" if archival else "hearing_transcript"
        elif coll == "CREC":
            item["doc_type"] = "floor_record"
            d = re.match(r"(\d{4})-(\d{2})-(\d{2})", rest)
            if d:
                meta["event_date"] = f"{d.group(1)}-{d.group(2)}-{d.group(3)}"
        elif coll == "CRPT":
            item["doc_type"] = "committee_report"
    for k in find_bills(text, congress):
        if k not in bills:
            bills.append(k)
    if bills:
        meta["bills"] = bills
    if "signed into law" in item.get("title", "").lower():
        meta["stage"] = 5
        meta["signed"] = True
    # publication lag: posted date vs. the date of the event/document it describes
    ev = meta.get("event_date")
    if ev and item.get("published"):
        pub = item["published"] if isinstance(item["published"], datetime) else datetime.fromisoformat(item["published"])
        lag = (pub - datetime.fromisoformat(ev[:10]).replace(tzinfo=timezone.utc)).days
        meta["pub_lag_days"] = lag
    return item


# ── Senate committee schedule XML ────────────────────────────────────────

def parse_senate_hearings(text: str, base_url: str, now: datetime) -> list[dict]:
    root = ET.fromstring(text.encode() if isinstance(text, str) else text)
    congress = current_congress(now)
    out = []
    for m in root.iter("meeting"):
        g = lambda tag: (m.findtext(tag) or "").strip()
        matter = clean_text(g("matter"), 400)
        committee = g("committee")
        if not committee or "no committee hearings" in matter.lower():
            continue
        when = None
        for raw in (g("date_iso_8601"), g("date")):
            try:
                when = datetime.fromisoformat(raw[:19]).replace(tzinfo=timezone.utc)
                break
            except ValueError:
                when = find_date(raw.replace("-", " ").title())
                if when:
                    break
        updated = None
        try:
            updated = datetime.fromisoformat(g("last_update_iso_8601")[:19]).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        bills = []
        for d in m.iter("AssociatedDocument"):
            pre, num = d.get("document_prefix", ""), d.get("document_num", "")
            if pre and num.isdigit():
                bills.append(f"{d.get('congress') or congress}-{_norm_type(pre)}-{int(num)}")
        ident = g("identifier") or f"{committee}-{g('date')}-{g('time')}"
        sub = g("sub_cmte")
        kind = g("type") or "Meeting"
        title = f"Senate {committee}{' / ' + sub if sub else ''}: {matter or kind}"
        out.append({
            "uid": f"senate-meeting:{ident}",       # several meetings can share one page URL
            "title": clean_text(title, 300),
            "url": g("video_url") or "https://www.senate.gov/committees/hearings_meetings.htm",
            "summary": f"{kind}. {g('day_of_week')} {g('date')} {g('time')}, {g('room')}".strip(),
            "published": updated or when,
            "doc_type": "senate_markup" if "business meeting" in kind.lower() else "senate_hearing",
            "meta": {"event_date": when.isoformat() if when else None, "committee": committee,
                     "bills": bills, "chamber": "senate", "meeting_type": kind,
                     "source_updated": g("last_update_iso_8601")},
        })
    return out


# ── House committee repository RSS (one feed per committee) ──────────────

def house_meeting_meta(item: dict, entry_enclosure: str | None) -> dict:
    enc = entry_enclosure or ""
    kind = "house_markup" if "/HMKP-" in enc else "house_hearing" if "/HHRG-" in enc else "house_meeting"
    d = re.search(r"/(\d{8})/\d+/", enc)
    ev = f"{d.group(1)[:4]}-{d.group(1)[4:6]}-{d.group(1)[6:]}" if d else None
    return {"doc_type": kind, "event_date": ev, "meeting_xml": enc or None, "chamber": "house"}


# ── Congress.gov API (optional, needs a free api.data.gov key) ───────────

def parse_congress_bills(text: str, base_url: str) -> list[dict]:
    import json
    data = json.loads(text)
    out = []
    for b in data.get("bills", []):
        t, n, c = (b.get("type") or "").lower(), b.get("number"), b.get("congress")
        if not (t and n and c):
            continue
        key = f"{c}-{t}-{int(n)}"
        la = b.get("latestAction") or {}
        out.append({
            "title": f"{TYPE_LABEL.get(t, t.upper())} {n}: {clean_text(b.get('title'), 260)}",
            "url": bill_url(key),
            "summary": f"Latest action {la.get('actionDate', '')}: {clean_text(la.get('text'), 300)}",
            "published": None,
            "doc_type": "bill:update",
            "meta": {"bills": [key], "latest_action": la.get("text"), "latest_action_date": la.get("actionDate"),
                     "update_date": b.get("updateDate"), "text_updated": b.get("updateDateIncludingText"),
                     "stage": stage_from_action(la.get("text") or "")},
        })
    return out


def stage_from_action(text: str) -> int:
    t = text.lower()
    if "became public law" in t or "signed by president" in t:
        return 5
    if "presented to president" in t or "cleared for white house" in t or "resolving differences" in t:
        return 4
    if "passed house" in t or "passed senate" in t or "passed/agreed to" in t or "agreed to in" in t:
        return 3
    if "reported" in t or "markup" in t or "placed on" in t or "ordered to be reported" in t:
        return 2
    return 1


# ── quiet-publication detector ───────────────────────────────────────────

PRESS_WINDOW_DAYS = 7
LATE_POST_DAYS = 30


def annotate_quiet(items: list[dict], channels: dict, now: datetime, item_date) -> None:
    press_mentions: dict[str, list[datetime]] = {}
    for it in items:
        if channels.get(it["source_id"]) == "press":
            for b in it.get("meta", {}).get("bills", []):
                press_mentions.setdefault(b, []).append(item_date(it))
    for it in items:
        meta = it.get("meta", {})
        reasons = []
        if channels.get(it["source_id"]) == "record" and not meta.get("archival"):
            stage = meta.get("stage", 0)
            significant = stage >= 2 or it.get("doc_type") in ("house_markup", "senate_markup", "committee_report")
            if significant and meta.get("bills"):
                d = item_date(it)
                hit = any(abs((p - d).days) <= PRESS_WINDOW_DAYS
                          for b in meta["bills"] for p in press_mentions.get(b, []))
                if not hit:
                    young = (now - d).days < PRESS_WINDOW_DAYS
                    reasons.append({"code": "no_press", "text": "No White House or agency press item mentions "
                                    + ", ".join(bill_label(b) for b in meta["bills"][:3])
                                    + (" yet" if young else f" within {PRESS_WINDOW_DAYS} days")})
            lag = meta.get("pub_lag_days")
            if lag is not None and lag >= LATE_POST_DAYS:
                reasons.append({"code": "late_post", "text": f"Posted {lag} days after the date it covers"})
            if meta.get("silent_text"):
                reasons.append({"code": "silent_text", "text": "Bill text updated with no new recorded action"})
        if it.get("revisions"):
            reasons.append({"code": "revised", "text": f"Changed after first publication ({len(it['revisions'])}×)"})
        it["quiet_reasons"] = reasons
        it["quiet"] = bool(reasons)


# ── bill tracker ─────────────────────────────────────────────────────────

def build_bills(items: list[dict], item_date, limit: int = 400) -> list[dict]:
    bills: dict[str, dict] = {}
    for it in items:
        meta = it.get("meta", {})
        for i, key in enumerate(meta.get("bills", [])):
            b = bills.setdefault(key, {"id": key, "label": bill_label(key), "url": bill_url(key), "title": "",
                                       "stage": 0, "events": [], "quiet": False})
            d = item_date(it)
            primary = i == 0 and (meta.get("govinfo", "").startswith("BILLS-") or it["doc_type"] == "bill:update")
            if primary and not b["title"]:
                t = re.sub(r"^.*?\)\s*-\s*", "", it["title"]) if "(" in it["title"] else it["title"].split(": ", 1)[-1]
                b["title"] = t
            stage = meta.get("stage", 0) if (primary or meta.get("signed") or it["doc_type"] == "public_law") else 0
            if it["doc_type"] in ("house_markup", "senate_markup"):
                stage = max(stage, 2)
            b["stage"] = max(b["stage"], stage)
            b["events"].append({"date": d.isoformat(timespec="seconds"), "what": meta.get("version_label")
                                or meta.get("latest_action") or it["title"], "source": it["source_name"],
                                "org": it.get("org"), "url": it["url"], "item_id": it["id"],
                                "quiet": it.get("quiet", False), "doc_type": it["doc_type"]})
            b["quiet"] = b["quiet"] or it.get("quiet", False)
    out = []
    for b in bills.values():
        b["events"].sort(key=lambda e: e["date"], reverse=True)
        b["last_activity"] = b["events"][0]["date"]
        b["stage"] = b["stage"] or 1
        b["stage_label"] = STAGES[b["stage"]]
        if not b["title"]:
            b["title"] = "Title appears once GovInfo or Congress.gov posts this bill"
        out.append(b)
    out.sort(key=lambda b: (b["last_activity"], b["stage"]), reverse=True)
    return out[:limit]
