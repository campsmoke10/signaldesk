"""Inference engine v1: transparent, rule-based scoring.

Every number this module produces is defined here and shown in the interface's
Method tab, with the formula, so you can check how a signal was reached.

Item level
  theme_score(t)  = sum over phrases p of theme t that appear:
                      weight(p) x 3 if p is in the title, else weight(p) x 1 if in the summary
  theme_strength  = sum of theme scores that pass min_theme_score, capped at 10
  importance      = source_weight x doc_type_boost x theme_strength
  recency         = 0.5 ^ (age_days / recency_half_life_days)
  rank_score      = importance x recency      (used only to sort the feed)

Theme level (the "signals")
  heat       = sum of importance for the theme's items in the last window_days
  baseline   = sum of importance in the baseline_days before the window, scaled to one window
  momentum   = heat / baseline           (1.0 = normal pace, 2.0 = twice the usual pace)
  breadth    = number of different sources with a tagged item in the window
  convergence= number of different source groups (US federal, corporate, international)
  flagged    = momentum >= momentum_alert AND breadth >= breadth_alert
Momentum is marked provisional until the tracker itself has collected for
window_days + baseline_days, because feeds only expose their latest entries and
that thin early history would overstate momentum.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone


def _compile(phrase: str) -> re.Pattern:
    """Whole-word, case-insensitive. A * at the end of any word means 'starts with'."""
    parts = []
    for w in phrase.split():
        parts.append(re.escape(w[:-1]) + r"[\w-]*" if w.endswith("*") else re.escape(w) + r"(?![\w-])")
    return re.compile(r"(?<![\w-])" + r"\s+".join(parts), re.I)


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.sc = cfg["scoring"]
        self.boost = cfg.get("doc_type_boost", {})
        self.themes = {
            tid: {"label": t["label"],
                  "phrases": [(p, float(w), _compile(p)) for p, w in t["phrases"].items()]}
            for tid, t in cfg["themes"].items()
        }
        self.dir_rx = {k: [_compile(p) for p in v] for k, v in cfg.get("direction", {}).items()}

    # ── item scoring ───────────────────────────────────────────────────────
    def score_item(self, item: dict, source_weight: float, now: datetime) -> dict:
        title, summary = item.get("title", ""), item.get("summary", "")
        tags = []
        for tid, t in self.themes.items():
            score, hits = 0.0, []
            for phrase, w, rx in t["phrases"]:
                if rx.search(title):
                    score += w * self.sc["title_multiplier"]
                    hits.append(f"{phrase} (title, +{w * self.sc['title_multiplier']:g})")
                elif summary and rx.search(summary):
                    score += w * self.sc["summary_multiplier"]
                    hits.append(f"{phrase} (summary, +{w * self.sc['summary_multiplier']:g})")
            if score >= self.sc["min_theme_score"]:
                tags.append({"id": tid, "label": t["label"], "score": round(score, 2), "hits": hits})
        tags.sort(key=lambda x: -x["score"])
        strength = min(10.0, sum(t["score"] for t in tags))
        boost = float(self.boost.get(item.get("doc_type", ""), 1.0))
        importance = source_weight * boost * strength
        age = max(0.0, (now - item_date(item)).total_seconds() / 86400)
        recency = 0.5 ** (age / self.sc["recency_half_life_days"])

        text = f"{title} {summary}"
        lean = {k: sum(1 for rx in rxs if rx.search(text)) for k, rxs in self.dir_rx.items()}
        lean_label = "neutral"
        if lean.get("tightening", 0) > lean.get("easing", 0):
            lean_label = "tightening"
        elif lean.get("easing", 0) > lean.get("tightening", 0):
            lean_label = "easing"

        item["themes"] = tags
        item["importance"] = round(importance, 2)
        item["rank_score"] = round(importance * recency, 3)
        item["lean"] = lean_label
        item["breakdown"] = {
            "source_weight": source_weight, "doc_type": item.get("doc_type"), "doc_type_boost": boost,
            "theme_strength": round(strength, 2), "age_days": round(age, 1), "recency": round(recency, 3),
            "formula": f"{source_weight:g} x {boost:g} x {strength:.1f} = {importance:.2f} importance; "
                       f"x {recency:.2f} recency = {importance * recency:.2f} rank",
            "lean_counts": lean,
        }
        return item

    # ── theme signals ──────────────────────────────────────────────────────
    def signals(self, items: list[dict], now: datetime, tracking_since: datetime) -> dict:
        W, B = self.sc["window_days"], self.sc["baseline_days"]
        w_start, b_start = now - timedelta(days=W), now - timedelta(days=W + B)
        tracked_days = (now - tracking_since).days
        provisional = tracked_days < W + B
        by_theme = defaultdict(list)
        for it in items:
            for t in it.get("themes", []):
                by_theme[t["id"]].append(it)

        out = []
        for tid, t in self.themes.items():
            its = by_theme.get(tid, [])
            win = [i for i in its if item_date(i) >= w_start]
            base = [i for i in its if b_start <= item_date(i) < w_start]
            heat = sum(i["importance"] for i in win)
            base_per_window = sum(i["importance"] for i in base) * W / B
            momentum = round(heat / base_per_window, 2) if base_per_window > 0 else None
            sources = {i["source_id"] for i in win}
            groups = {i["group"] for i in win}
            meets = bool(momentum and momentum >= self.sc["momentum_alert"]
                         and len(sources) >= self.sc["breadth_alert"])
            # While the baseline is still filling in, a hit is only an "early signal".
            flagged = meets and not provisional
            early = meets and provisional
            phrases = Counter()
            for i in win:
                for tag in i["themes"]:
                    if tag["id"] == tid:
                        phrases.update(h.split(" (")[0] for h in tag["hits"])
            leans = Counter(i["lean"] for i in win)
            daily = []
            for d in range(34, -1, -1):
                day = (now - timedelta(days=d)).date()
                daily.append(round(sum(i["importance"] for i in its if item_date(i).date() == day), 2))
            out.append({
                "id": tid, "label": t["label"], "heat": round(heat, 2),
                "baseline_per_window": round(base_per_window, 2), "momentum": momentum,
                "breadth": len(sources), "convergence": len(groups), "groups": sorted(groups),
                "items_in_window": len(win), "flagged": flagged, "early_signal": early,
                "top_phrases": phrases.most_common(6),
                "lean": dict(leans),
                "top_items": [i["id"] for i in sorted(win, key=lambda x: -x["importance"])[:6]],
                "daily": daily,
            })
        out.sort(key=lambda s: (-int(s["flagged"] or s["early_signal"]), -s["heat"]))
        return {
            "generated": now.isoformat(timespec="seconds"),
            "tracking_since": tracking_since.isoformat(timespec="seconds"),
            "tracked_days": tracked_days, "provisional": provisional,
            "version": self.cfg.get("version", 1), "params": self.sc, "themes": out,
        }


def item_date(it: dict) -> datetime:
    """Published date when believable, else the date the tracker first saw it."""
    fs = datetime.fromisoformat(it["first_seen"])
    pub = it.get("published")
    if pub:
        p = datetime.fromisoformat(pub)
        if p <= fs + timedelta(days=1):       # ignore future-dated entries
            return p
    return fs


# ── emerging-terms radar ──────────────────────────────────────────────────
# A custom metric. It finds words and two-word phrases whose rate of appearance
# in titles jumped recently, including ones no theme lists yet: that's how a new
# technology, program or treaty shows up before anyone writes a rule for it.
#
#   recent rate   = (count in last RECENT days + 0.5) / RECENT
#   baseline rate = (count in the BASE days before that + 0.5) / BASE
#   lift          = recent rate / baseline rate     (the 0.5 keeps one-off words from exploding)
#   score         = lift x log(1 + recent count)   (rewards terms that are both rising and repeated)
# A term must appear in at least 2 different items in the recent window.
# "new" = never seen in the baseline window.

import math as _math
import re as _re

RECENT, BASE = 14, 56
STOP = set("""a an and are as at be by for from has have in into is it its of on or that the this to was were will with
new news update updates announces announced announce statement remarks release releases press today week weekly
department dept office secretary deputy assistant administrator director u.s us united states america american
federal government national committee senate house hearing meeting business congress bill act h.r. s. hr res
report reports fact sheet first second third more than over about after before during under across says said
day days year years month 2024 2025 2026 2027 2028 nov november dec december jan january feb february mar march
apr april may jun june jul july aug august sep sept september oct october mr ms dr un nations general
president presidential white trump vote votes secretary-general sec international global economic agencies agency
program programs issues issued issue conference opening held calls call says honouring honoring marking marks
dollar dollars million billion percent public official officials work works new-york washington""".split())
WORD = _re.compile(r"[a-z][a-z0-9\-]{2,}")


def _terms(title: str) -> set[str]:
    raw = [w.strip("-") for w in WORD.findall(title.lower())]
    keep = [bool(w) and w not in STOP and not w.isdigit() for w in raw]
    out = {w for w, k in zip(raw, keep) if k}
    # phrases only from words that were actually adjacent in the title
    out.update(f"{a} {b}" for (a, ka), (b, kb) in zip(zip(raw, keep), zip(raw[1:], keep[1:])) if ka and kb)
    return out


def emerging_terms(items: list[dict], now: datetime, lenses: dict, top: int = 15) -> dict:
    r_start, b_start = now - timedelta(days=RECENT), now - timedelta(days=RECENT + BASE)
    out = {}
    for lens, test in lenses.items():
        rec, base, examples = Counter(), Counter(), defaultdict(list)
        for it in items:
            if not test(it):
                continue
            d = item_date(it)
            if d < b_start:
                continue
            terms = _terms(it["title"])
            if d >= r_start:
                rec.update(terms)
                for t in terms:
                    if len(examples[t]) < 3:
                        examples[t].append(it["id"])
            else:
                base.update(terms)
        rows = []
        for t, n in rec.items():
            if n < 2:
                continue
            lift = ((n + 0.5) / RECENT) / ((base.get(t, 0) + 0.5) / BASE)
            if lift < 1.5:
                continue
            phrase_weight = 1.0 if " " in t else 0.7    # phrases name specific things; single words are vaguer
            rows.append({"term": t, "recent": n, "baseline": base.get(t, 0), "lift": round(lift, 1),
                         "score": round(lift * _math.log1p(n) * phrase_weight, 2), "new": base.get(t, 0) == 0,
                         "examples": examples[t]})
        rows.sort(key=lambda r: (-r["score"], -len(r["term"])))
        # drop a single word when a phrase containing it ranks with the same count
        kept = []
        for r in rows:
            if " " not in r["term"] and any(r["term"] in k["term"].split() and k["recent"] == r["recent"] for k in kept):
                continue
            kept.append(r)
        out[lens] = kept[:top]
    return {"recent_days": RECENT, "baseline_days": BASE, "lenses": out}
