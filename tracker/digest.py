"""Congress digest: rule-based bullets for transcripts, committee reports and the daily Record.

No AI model. Every bullet comes from counting:
  about       title + the themes (themes.yaml) whose phrases appear most per 10,000 words
  witnesses   "Statement of <Name>, <Title>" lines in the table of contents
  speakers    who took the most turns ("Mr. Huizenga.", "Senator Warren.")
  terms       two- and three-word phrases used most, minus procedural phrases (digest.yaml)
  key_lines   sentences that pack the most top terms and theme words (numbers get a small bonus)
  side_topics alert words (digest.yaml) that appear only briefly in a session about something else,
              quoted in the sentence where they came up
For the daily Congressional Record the index (MODS) is read instead: the debated topics and who spoke.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime

from bs4 import BeautifulSoup

from .infer import _compile

STOP = set("""a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further had has have
having he her here hers herself him himself his how i if in into is it its itself just me more most my myself
no nor not now of off on once only or other our ours ourselves out over own same she should so some such than
that the their theirs them themselves then there these they this those through to too under until up very was
we were what when where which while who whom why will with would you your yours yourself yourselves mr ms mrs
dr hon chairman chairwoman senator representative let us one two get got going go think know want say said
says well really just like lot also may might must shall upon within without whether yes okay sir madam
very much many make made way thing things people time today year years number percent""".split())
BOILER = re.compile(r"^(Content Files PDF )?Metadata download|^Descriptive Metadata", re.I)
WORD = re.compile(r"[A-Za-z][A-Za-z'\-]+")
SPEAKER = re.compile(r"(?m)^\s{2,}((?:Mr|Ms|Mrs|Dr|Senator|Chairman|Chairwoman|Secretary|General|Admiral)\.?"
                     r" (?:[A-Z][A-Za-z'\-]+ ?){1,3})\.\s")
WITNESS = re.compile(r"Statement of ([A-Z][A-Za-z.'\- ]{2,40}?), ([^.\n]{3,140}?)\s*\.{3,}")


def is_boilerplate(summary: str) -> bool:
    return bool(BOILER.search(summary or ""))


def text_url(item: dict) -> str | None:
    """Where the full text lives on GovInfo, by package type."""
    m = re.search(r"govinfo\.gov/app/details/((CHRG|CRPT|CREC)-[A-Za-z0-9\-]+)", item.get("url", ""))
    if not m:
        return None
    pkg, kind = m.group(1), m.group(2)
    if kind == "CREC":
        return f"https://www.govinfo.gov/metadata/pkg/{pkg}/mods.xml"
    return f"https://www.govinfo.gov/content/pkg/{pkg}/html/{pkg}.htm"


class Scanner:
    def __init__(self, cfg: dict, theme_cfg: dict):
        self.cfg = cfg
        # any edit to digest.yaml or themes.yaml changes this, so saved digests are rebuilt
        self.version = hashlib.sha1((json.dumps(cfg, sort_keys=True) + json.dumps(theme_cfg, sort_keys=True))
                                    .encode()).hexdigest()[:10]
        self.alerts = {k: {"label": v["label"], "rx": [(p, _compile(p)) for p in v["phrases"]],
                           "ex": [re.compile(e, re.I) for e in v.get("exclude", [])]}
                       for k, v in cfg["alerts"].items()}
        self.name_words = {w.lower() for w in cfg.get("name_words", [])}
        self.procedural = [p.lower() for p in cfg.get("procedural", [])]
        self.record_skip = {p.lower() for p in cfg.get("record_skip", [])}
        self.themes = {tid: (t["label"], [_compile(p) for p in t["phrases"]]) for tid, t in theme_cfg["themes"].items()}

    # ── transcripts and reports ──────────────────────────────────────────
    def transcript(self, html: str, title: str) -> dict:
        soup = BeautifulSoup(html, "lxml")
        raw = (soup.find("pre") or soup).get_text("\n")[: self.cfg.get("max_chars", 600000)]
        raw = re.sub(r"\[(GRAPHICS?|TABLE) NOT AVAILABLE IN TIFF FORMAT\]", " ", raw)
        witnesses = [{"name": n.strip(), "role": re.sub(r"\s+", " ", r).strip()}
                     for n, r in WITNESS.findall(re.sub(r"\s+", " ", raw))][:8]
        speakers = Counter(re.sub(r"\s+", " ", s).strip() for s in SPEAKER.findall(raw))
        flat = re.sub(r"\s+", " ", raw)
        # skip the cover page and member roster: start where the session itself starts
        start = re.search(r"(met, pursuant to (notice|call)|The (Committee|Subcommittee|Senate|House) met)", flat)
        body = flat[start.start():] if start else flat
        words = WORD.findall(body)
        n_words = max(1, len(words))
        if n_words < 300:      # the HTML is a cover page; the transcript is only in the PDF so far
            return {"kind": "stub", "words": n_words}

        names = {w.lower() for s in speakers for w in s.split()[1:]} | \
                {w.lower() for x in witnesses for w in x["name"].split()}
        terms = self._terms(words, names)
        caps = Counter(m for m in re.findall(r"\b([A-Z][A-Za-z&\-]{2,}(?: [A-Z][A-Za-z&\-]+){0,3})", body)
                       if m.split()[0] not in ("The", "This", "That", "And", "But", "Mr", "Ms", "Senator", "Chairman")
                       and m.lower() not in names)
        orgs = [m for m, c in caps.most_common(80) if c >= 2][:40]
        about = self._themes(body, n_words)
        sentences = self._sentences(body)
        key_lines = self._key_lines(sentences, [t for t, _ in terms[:10]], about)
        side = self._side_topics(sentences, title, n_words)
        return {"kind": "transcript", "words": n_words, "about": about, "witnesses": witnesses,
                "speakers": [{"name": k, "turns": v} for k, v in speakers.most_common(5)],
                "terms": [{"term": t, "count": c} for t, c in terms[:8]],
                "key_lines": key_lines, "side_topics": side["side"], "main_alerts": side["main"], "orgs": orgs}

    def _terms(self, words: list[str], names: set = frozenset()) -> list[tuple[str, int]]:
        low = [w.lower() for w in words]
        grams = Counter()
        for n in (2, 3):
            for i in range(len(low) - n + 1):
                g = low[i:i + n]
                if g[0] in STOP or g[-1] in STOP or any(len(w) < 3 for w in (g[0], g[-1])):
                    continue
                if n == 3 and g[1] in STOP and g[1] not in ("of", "and"):
                    continue
                phrase = " ".join(g)
                if any(w in self.name_words or w in names for w in g) or any(p in phrase for p in self.procedural):
                    continue
                grams[phrase] += 1
        # a three-word phrase replaces its two-word parts when it is nearly as common
        out = []
        for g, c in grams.most_common(60):
            if c < 3:
                break
            if any(g in o and oc >= c * 0.7 for o, oc in out):
                continue
            out = [(o, oc) for o, oc in out if not (o in g and c >= oc * 0.7)]
            out.append((g, c))
        return sorted(out, key=lambda x: -x[1])

    def _themes(self, body: str, n_words: int) -> list[dict]:
        rows = []
        for tid, (label, rxs) in self.themes.items():
            hits = sum(len(rx.findall(body)) for rx in rxs)
            per10k = hits * 10000 / n_words
            if hits >= 3 and per10k >= 5:
                rows.append({"id": tid, "label": label, "mentions": hits, "per_10k_words": round(per10k, 1)})
        return sorted(rows, key=lambda r: -r["per_10k_words"])[:3]

    @staticmethod
    def _sentences(body: str) -> list[str]:
        parts = re.split(r"(?<=[.?!])\s+(?=[A-Z\"`(])", body)
        out = []
        for s in parts:
            s = re.sub(r"^((Mr|Ms|Mrs|Dr|Senator|Chairman|Chairwoman)\.? [A-Z][A-Za-z'\-]+(?: [A-Z][A-Za-z'\-]+)?\.)\s*",
                       "", s.strip())
            if s:
                out.append(s)
        return out

    def _key_lines(self, sentences: list[str], top_terms: list[str], about: list[dict]) -> list[str]:
        theme_rx = [rx for a in about for rx in self.themes[a["id"]][1]]
        scored = []
        for s in sentences:
            n = len(s.split())
            low = s.lower()
            if not 12 <= n <= 45 or any(p in low for p in self.procedural) or "?" in s:
                continue
            score = sum(2 for t in top_terms if t in low) + sum(1 for rx in theme_rx if rx.search(s))
            score += 1 if re.search(r"\$\s?\d|\d+ percent|\d{2,}", s) else 0
            if score >= 3:
                scored.append((score, s))
        picks, seen = [], []
        for score, s in sorted(scored, key=lambda x: -x[0]):
            ws = set(s.lower().split())
            if any(len(ws & o) / max(1, len(ws | o)) > 0.4 for o in seen):
                continue
            picks.append(s)
            seen.append(ws)
            if len(picks) == 3:
                break
        return picks

    def _side_topics(self, sentences: list[str], title: str, n_words: int = 0) -> dict:
        # long sessions get a higher bar: 2 mentions per 10,000 words still counts as "brief"
        limit = max(self.cfg.get("side_topic_max", 4), round(n_words / 10000 * 2))
        found = defaultdict(list)
        for s in sentences:
            if re.search(r"https?://|www\.|Press Release|Retrieved from|Ibid", s):
                continue          # footnotes and citations are not things anyone said
            for cid, a in self.alerts.items():
                clean = s
                for ex in a["ex"]:
                    clean = ex.sub(" ", clean)
                for phrase, rx in a["rx"]:
                    if rx.search(clean):
                        found[cid].append((phrase, s))
                        break
        side, main = [], []
        for cid, hits in found.items():
            in_title = any(rx.search(title) for _, rx in self.alerts[cid]["rx"])
            row = {"category": cid, "label": self.alerts[cid]["label"], "mentions": len(hits)}
            if in_title or len(hits) > limit:
                main.append(row)
            else:
                phrase, s = hits[0]
                words = s.split()
                row.update({"word": phrase, "quote": " ".join(words[:40]) + (" …" if len(words) > 40 else "")})
                side.append(row)
        return {"side": sorted(side, key=lambda r: r["mentions"])[:5],
                "main": sorted(main, key=lambda r: -r["mentions"])}

    # ── daily Congressional Record (index only) ──────────────────────────
    def record(self, mods_xml: str) -> dict:
        soup = BeautifulSoup(mods_xml, "lxml-xml")
        topics, speakers = Counter(), Counter()
        for rel in soup.find_all("relatedItem", attrs={"type": "constituent"}):
            t = rel.find("title")
            if not t:
                continue
            title = re.sub(r"\s+", " ", t.get_text()).strip().rstrip(".")
            if not title or title.lower() in self.record_skip or title.lower().startswith(tuple(self.record_skip)):
                continue
            topics[title] += 1
            for nm in rel.find_all("name", attrs={"type": "personal"}):
                part = nm.find("namePart")
                if part and part.get_text(strip=True):
                    speakers[part.get_text(strip=True)] += 1
        joined = " . ".join(topics)
        ranked = sorted(topics.items(), key=lambda kv: (-sum(1 for _, (l, rxs) in self.themes.items()
                                                               for rx in rxs if rx.search(kv[0])), -kv[1]))
        side = []
        for cid, a in self.alerts.items():
            titles = [t for t in topics if any(rx.search(t) for _, rx in a["rx"])]
            if titles:
                side.append({"category": cid, "label": a["label"], "mentions": len(titles), "quote": titles[0]})
        return {"kind": "record", "sections": len(topics),
                "about": self._themes(joined, max(1, len(joined.split()))) if joined else [],
                "topics": [t for t, _ in ranked[:10]],
                "speakers": [{"name": k, "turns": v} for k, v in speakers.most_common(6)],
                "flags": side}


def bullets(d: dict) -> list[str]:
    """Plain-English bullets for the card (the page builds the same from the JSON)."""
    out = []
    if d.get("about"):
        out.append("Mostly about: " + ", ".join(a["label"] for a in d["about"]))
    if d.get("witnesses"):
        out.append("Testified: " + "; ".join(f"{w['name']} ({w['role'][:60]})" for w in d["witnesses"][:4]))
    if d.get("terms"):
        out.append("Most-used terms: " + ", ".join(t["term"] for t in d["terms"][:6]))
    if d.get("topics"):
        out.append("On the floor: " + "; ".join(d["topics"][:5]))
    for s in d.get("side_topics", []):
        out.append(f"Side topic ({s['label']}, {s['mentions']}×): “{s['quote']}”")
    return out


def run(items: list[dict], fetcher, scanner: Scanner, cache: dict, now: datetime, log=print) -> dict:
    """Attach a digest to each Congress item with readable text. Fetches at most max_new_per_run."""
    budget = scanner.cfg.get("max_new_per_run", 25)
    stats = Counter()
    order = sorted(items, key=lambda i: i.get("published") or "", reverse=True)
    order.sort(key=lambda i: i.get("doc_type", "").endswith("archival"))   # current Congress first
    for it in order:
        url = text_url(it)
        if is_boilerplate(it.get("summary", "")):
            it["summary"] = ""
        if not url:
            continue
        c = cache.get(it["id"])
        if c and ((c["digest"].get("kind") == "stub" and (now - datetime.fromisoformat(c["at"])).days >= 7)
                  or c.get("rules") != scanner.version):
            del cache[it["id"]]           # stub: check weekly for the text version; rules changed: rebuild
        if it["id"] not in cache:
            if budget <= 0:
                stats["waiting"] += 1
                continue
            budget -= 1
            try:
                resp = fetcher.get(url)
                d = scanner.record(resp.text) if "mods.xml" in url else scanner.transcript(resp.text, it["title"])
                cache[it["id"]] = {"at": now.isoformat(timespec="seconds"), "url": url, "digest": d,
                                  "rules": scanner.version}
                stats["read"] += 1
            except Exception as e:   # not published yet, too big, blocked: try again tomorrow
                stats["failed"] += 1
                log(f"  digest skipped {it['id']}: {str(e)[:90]}")
                continue
        if cache[it["id"]]["digest"].get("kind") == "stub":
            stats["pdf_only"] += 1
        it["digest"] = cache[it["id"]]["digest"]
        it["digest"]["text_url"] = cache[it["id"]]["url"]
        if not it.get("summary"):
            it["summary"] = " · ".join(bullets(it["digest"])[:2])[:400]
        stats["attached"] += 1
    keep = {i["id"] for i in items}
    for k in [k for k in cache if k not in keep]:
        del cache[k]
    return dict(stats)
