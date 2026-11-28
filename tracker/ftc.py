"""FTC watch: which publicly traded companies appear in recent FTC actions, and why it matters.

Inputs are the FTC items already collected (press releases and HSR early
termination notices). Each item is classified by the kind of action, then
company names in it are matched against SEC's list of public companies
(company_tickers.json). A short, plain "why it matters" explains what that kind
of action usually means for a company. It describes the action, not where the
stock will go.

Name matching is automatic and can miss or mis-match; ftc_aliases in
sources.yaml lets you pin a name to a ticker (for example MWI -> COR, because
MWI Animal Health is a unit of Cencora).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

ACTIONS = [
    ("merger_challenge", r"sues? to block|seeks? to block|challeng\w* .{0,40}(merger|acquisition|deal)|"
                         r"administrative complaint .{0,60}(merger|acquisition)",
     "Merger challenge",
     "The FTC is trying to stop a deal. Expect delay; the deal may be restructured or abandoned, which changes the "
     "seller's expected cash and the buyer's growth plan."),
    ("merger_order", r"(finaliz|approv|accept)\w* .{0,40}(order|consent).{0,80}(acquisition|merger|deal|purchase)|"
                     r"resolving antitrust concerns|requires? .{0,30}divest",
     "Merger cleared with conditions",
     "The deal goes ahead under conditions such as selling off parts of the business or following conduct rules."),
    ("order_change", r"petition .{0,40}(set aside|modify|reopen)|modif\w* .{0,20}order",
     "Existing FTC order changed",
     "An older FTC order was loosened, tightened or extended; this changes the company's compliance obligations."),
    ("settlement", r"\bto pay\b|ordered to pay|settle|settlement|refund|agree\w* to",
     "Settlement or penalty",
     "A payment or conduct order. It usually removes uncertainty; the size of the payment and any business "
     "restrictions are what to check."),
    ("lawsuit", r"\bsues?\b|lawsuit|complaint|\bcharges?\b|alleg\w*|takes? .{0,20}action|joins? .{0,30}(suit|case)",
     "Enforcement action",
     "Active litigation: possible penalties, refunds or required business changes. More states joining widens the "
     "exposure."),
    ("warning", r"warning letters?", "Warning letters", "A warning before any formal action."),
    ("publication", r"\breport\b|data spotlight|staff paper|study|workshop", "Publication", ""),
]
HSR_TEXT = ("The antitrust waiting period for this deal was ended early by the FTC and Justice Department. One "
            "regulatory hurdle is gone, so the deal can close sooner.")

SUFFIX = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp", "lc",
          "holdings", "holding", "group", "the", "sa", "nv", "ag", "se", "de", "trust", "class", "a", "b", "new"}
COMMON = {"target", "apple", "general", "american", "united", "national", "first", "global", "energy", "health",
          "capital", "financial", "international", "american", "dollar", "security", "pacific", "atlantic"}


def norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"/[a-z]{2}/", " ", s)          # SEC state tags like /DE/
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s)).strip()


def name_keys(title: str) -> list[str]:
    toks = [t for t in norm(title).split()]
    while toks and toks[-1] in SUFFIX | {"and"}:
        toks.pop()
    while toks and toks[0] in {"the"}:
        toks.pop(0)
    if not toks:
        return []
    keys = [" ".join(toks)]
    if len(toks) >= 3 and len(" ".join(toks[:-1])) >= 8:
        keys.append(" ".join(toks[:-1]))          # "hims and hers health" -> "hims and hers"
    return keys


class Matcher:
    def __init__(self, tickers_json: dict, aliases: dict | None = None):
        self.multi, self.single = {}, {}
        for v in tickers_json.values():
            for k in name_keys(v.get("title", "")):
                entry = (v["ticker"].upper(), v.get("title"))
                if " " in k:
                    self.multi.setdefault(k, entry)
                elif len(k) >= 5 and k not in COMMON:
                    self.single.setdefault(k, entry)
        self.aliases = {norm(k): v for k, v in (aliases or {}).items()}

    def find(self, text: str) -> list[dict]:
        t = f" {norm(text)} "
        out, seen = [], set()
        for alias, tk in self.aliases.items():
            if f" {alias} " in t and tk not in seen:
                seen.add(tk)
                out.append({"ticker": tk, "company": None, "how": "alias"})
        for k, (tk, title) in self.multi.items():
            if f" {k} " in t and tk not in seen:
                seen.add(tk)
                out.append({"ticker": tk, "company": title, "how": "name"})
        words = set(re.findall(r"\b[A-Z][A-Za-z0-9]{4,}\b", text))   # single-word names must be capitalized
        for w in words:
            hit = self.single.get(w.lower())
            if hit and hit[0] not in seen:
                seen.add(hit[0])
                out.append({"ticker": hit[0], "company": hit[1], "how": "name"})
        return out


def classify(item: dict) -> tuple[str, str, str]:
    if item["source_id"] == "ftc-hsr":
        return "hsr_early", "Merger cleared early (HSR)", HSR_TEXT
    text = f"{item['title']} {item.get('summary', '')}"
    for code, rx, label, why in ACTIONS:
        if re.search(rx, text, re.I):
            return code, label, why
    return "other", "Other FTC news", ""


def hsr_parties(title: str) -> list[str]:
    # "20270047: Teradyne, Inc.; FormFactor, Inc." -> ["Teradyne, Inc.", "FormFactor, Inc."]
    body = title.split(":", 1)[-1]
    return [p.strip() for p in body.split(";") if p.strip()]


def build(items: list[dict], matcher: Matcher | None, item_date) -> dict:
    rows = []
    for it in items:
        if not it["source_id"].startswith("ftc"):
            continue
        code, label, why = classify(it)
        companies = matcher.find(f"{it['title']} {it.get('summary', '')}") if matcher else []
        if code == "hsr_early":
            parties = hsr_parties(it["title"])
            for c in companies:
                idx = next((i for i, p in enumerate(parties) if norm(p).startswith(norm(c.get("company") or "")[:10])), None)
                c["role"] = "buyer" if idx == 0 else "target" if idx == 1 else None
        rows.append({"id": it["id"], "title": it["title"], "url": it["url"], "date": item_date(it).date().isoformat(),
                     "action": code, "action_label": label, "why": why, "companies": companies,
                     "crypto": bool(re.search(r"crypto|bitcoin|digital asset|stablecoin|celsius", it["title"], re.I))})
    rows.sort(key=lambda r: r["date"], reverse=True)
    watch = [r for r in rows if r["companies"] and r["action"] != "publication"]
    return {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "watch": watch[:60], "all": rows[:150],
            "crypto": [r for r in rows if r["crypto"]][:20]}
