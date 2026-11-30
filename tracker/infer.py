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
# Words that never make a topic: English function words (conjunctions, prepositions, pronouns,
# helper verbs), vague verbs and adverbs, and government-document filler.
STOP = set("""a about above across after again against all almost along already also although always am among
an and another any anyone anything are around as at away back be became because become been before being below
beneath beside besides between beyond both but by can cannot could did do does doing done down during each
either else enough even ever every few for from further get gets getting give given gives go goes going got had
has have having he her here hers herself him himself his how however i if in including inside instead into is
it its itself just least less let like made make makes making many may me might more most much must my myself
near need needs neither never next no nor not now of off often on once one only onto or other others otherwise
our ours ourselves out over own per perhaps put rather really same see seen several shall she should since so
some still such than that the their theirs them themselves then there therefore these they this those though
through throughout thus to together too toward towards under unless until up upon us use used uses using very
via was way ways we well were what whatever when whenever where whereas wherever whether which while who whoever
whom whose why will with within without would yet you your yours yourself
new news update updates announces announced announce announcing statement statements remarks release releases
press today week weekly daily monthly annual department dept office secretary deputy assistant administrator
director u.s united states america american federal government national committee subcommittee senate house
hearing hearings meeting meetings business congress bill bills act acts h.r. hr res report reports fact sheet
first second third last latest more than about says said say saying day days year years month months quarter
2023 2024 2025 2026 2027 2028 nov november dec december jan january feb february mar march apr april may jun
june jul july aug august sep sept september oct october mr ms mrs dr un nations general president presidential
white vote votes voted secretary-general international global economic agencies agency program programs issue
issues issued conference opening held calls call honouring honoring marking marks dollar dollars million
billion trillion percent public official officials work works working new-york washington hrg serial examine
examines examining purposes purpose inc llc corp corporation ltd plc co company companies joint related chief
building briefing briefings nominations nomination warns urges urge urged spokesperson protecting protect
opportunities opportunity efficiencies efficiency expeditious characterization systems system technologies
technology services service solutions efforts effort support supports supporting plan plans planning
part parts based level levels key important major minor amid among available continue continues continued
including include includes provide provides provided providing ensure ensuring help helps helping take takes
taking state states statewide nationwide local regional area areas group groups team teams member members
people person thing things time times number numbers total amount status information data review reviews
rule rules final proposed notice notices order orders docket comment comments request requests section page
pages volume vol no. number item items document documents letter letters regarding concerning pursuant
other-purposes related-agencies fiscal-year
defend detect disclose protect prevent respond address examine strengthen improve advance promote combat counter
expand reduce increase boost secure build modernize restore deliver discuss explore assess consider establish
maintain enhance enable implement require requires reform reforms broken lessons learned oversight hold holds
returns return keep keeps seek seeks seeking target targets join joins mark visit visits meet meets
live livestream webcast watch video photos photo""".split())
# capitalized single words that are not names
GENERIC_CAPS = set("""security appropriations council commission policy committee department office agency bureau
board administration program fund foreign domestic national federal state public financial energy economic
defense justice health labor treasury commerce interior education agriculture transportation housing peace
women children human rights resolution resolutions brief report statement update""".split())
# Event words: a phrase holding one of these is labelled an event
EVENT = set("""tariff tariffs sanction sanctions merger mergers acquisition acquisitions lawsuit settlement
strike strikes shutdown default auction auctions launch launches approval approves ban bans recall recalls
outage outages bankruptcy ipo offering investigation probe indictment ceasefire invasion attack attacks
deal deals agreement accord summit election elections cut cuts hike hikes spill explosion breach award awards
grant grants contract contracts loan loans subsidy subsidies""".split())
WORD = _re.compile(r"[a-z][a-z0-9\-]{2,}")
NAME = _re.compile(r"(?<![.:!?] )(?<!^)\b([A-Z][a-zA-Z\-]+(?: (?:of |de |la )?[A-Z][a-zA-Z\-]+){0,3})")


def _econ_words() -> set[str]:
    """Single words worth showing on their own: the vocabulary of themes.yaml."""
    global _ECON
    if _ECON is None:
        try:
            import yaml
            from pathlib import Path
            cfg = yaml.safe_load((Path(__file__).resolve().parent.parent / "themes.yaml").read_text())
            _ECON = {w.strip("*").lower() for t in cfg["themes"].values() for ph in t["phrases"]
                     for w in str(ph).split() if len(w.strip("*")) >= 4}
        except Exception:
            _ECON = set()
    return _ECON


_ECON = None
VERBISH = _re.compile(r"(ing|ed|ly)$")


def _terms(title: str) -> set[str]:
    raw = [w.strip("-") for w in WORD.findall(title.lower())]
    keep = [bool(w) and w not in STOP and not any(c.isdigit() for c in w) for w in raw]
    econ = _econ_words()
    # single words only when they are economic vocabulary (vague words alone are noise)
    def verbish(w):
        return "-" not in w and VERBISH.search(w) and w not in econ
    out = {w for w, k in zip(raw, keep) if k and len(w) >= 4 and not verbish(w)
           and any(w == e or (w.startswith(e) and len(w) - len(e) <= 3) for e in econ)}
    # phrases only from words that were next to each other in the title, never verb pairs or doubles
    out.update(f"{a} {b}" for (a, ka), (b, kb) in zip(zip(raw, keep), zip(raw[1:], keep[1:]))
               if ka and kb and a != b and not verbish(a) and not verbish(b))
    return out


def _names(title: str) -> dict[str, str]:
    """People, organizations and places: capitalized runs inside a normally cased title (lowercase key -> as written)."""
    letters = [c for c in title if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) / len(letters) > 0.5:
        return {}                      # ALL-CAPS titles (GovInfo) carry no name information
    long_words = [w for w in title.split() if len(w) > 3 and w[0].isalpha()]
    if long_words and sum(w[0].isupper() for w in long_words) / len(long_words) > 0.6:
        return {}                      # Title Case headlines capitalize everything: no name information
    out = {}
    for m in NAME.finditer(title):
        words = [w for w in m.group(1).split() if w.lower() not in STOP]
        if not words or (len(words) == 1 and len(words[0]) < 4):
            continue
        name = " ".join(words)
        if len(words) == 1 and (len(name) < 5 or name.lower() in GENERIC_CAPS or name.lower() in _econ_words()):
            continue                   # a capitalized common word, not a name
        out[name.lower()] = name
    return out


def _kind(term: str, names: dict) -> str:
    if term in names:
        return "name"
    return "event" if any(w in EVENT for w in term.split()) else "topic"


def emerging_terms(items: list[dict], now: datetime, lenses: dict, top: int = 15) -> dict:
    r_start, b_start = now - timedelta(days=RECENT), now - timedelta(days=RECENT + BASE)
    out = {}
    for lens, test in lenses.items():
        rec, base, examples, display = Counter(), Counter(), defaultdict(list), {}
        for it in items:
            if not test(it):
                continue
            d = item_date(it)
            if d < b_start:
                continue
            if not it.get("themes"):
                continue                     # no economic theme: not relevant to the radar
            nm = _names(it["title"])
            display.update(nm)
            terms = _terms(it["title"]) | set(nm)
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
            kind = _kind(t, display)
            phrase_weight = 1.0 if (" " in t or kind == "name") else 0.6   # specific beats vague
            rows.append({"term": display.get(t, t), "kind": kind, "recent": n, "baseline": base.get(t, 0), "lift": round(lift, 1),
                         "score": round(lift * _math.log1p(n) * phrase_weight, 2), "new": base.get(t, 0) == 0,
                         "examples": examples[t]})
        rows.sort(key=lambda r: (-r["score"], -len(r["term"])))
        # drop a single word when a phrase containing it ranks with the same count
        kept = []
        for r in rows:
            if " " not in r["term"] and any(r["term"].lower() in k["term"].lower().split() and k["recent"] == r["recent"]
                                            for k in kept):
                continue
            kept.append(r)
        out[lens] = kept[:top]
    return {"recent_days": RECENT, "baseline_days": BASE, "lenses": out}
