"""Parsers that turn a fetched page into raw items.

Each parser returns a list of dicts:
  {title, url, summary, published (datetime|None), doc_type, meta}
An empty list means "this strategy found nothing", which the healing ladder
treats as a failure and moves on to the next strategy.
"""
from __future__ import annotations

import html
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import feedparser
from bs4 import BeautifulSoup

# ── text helpers ──────────────────────────────────────────────────────────

def clean_text(s: str | None, limit: int = 500) -> str:
    if not s:
        return ""
    s = BeautifulSoup(s, "html.parser").get_text(" ") if "<" in s else s
    s = html.unescape(html.unescape(s))          # some feeds double-escape (&amp;amp;)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[: limit - 1].rsplit(" ", 1)[0] + "…"


MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

DATE_PATTERNS = [
    # November 23, 2026  /  Nov. 23, 2026
    (re.compile(r"\b([A-Z][a-z]{2,8})\.? (\d{1,2}),? (\d{4})\b"), "mdy"),
    # 23 November 2026
    (re.compile(r"\b(\d{1,2}) ([A-Z][a-z]{2,8}) (\d{4})\b"), "dmy"),
    # 2026-11-23
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "iso"),
    # 11/23/2026
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "us"),
]


def find_date(text: str) -> datetime | None:
    for rx, kind in DATE_PATTERNS:
        for m in rx.finditer(text or ""):
            try:
                if kind == "mdy":
                    mon = MONTHS.get(m.group(1)[:3].lower())
                    d = datetime(int(m.group(3)), mon, int(m.group(2))) if mon else None
                elif kind == "dmy":
                    mon = MONTHS.get(m.group(2)[:3].lower())
                    d = datetime(int(m.group(3)), mon, int(m.group(1))) if mon else None
                elif kind == "iso":
                    d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                else:
                    d = datetime(int(m.group(3)), int(m.group(1)), int(m.group(2)))
                if d and 2000 <= d.year <= 2100:
                    return d.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return None


FUNDING_RX = re.compile(r"funding opportunit|notice of funding|\bnofo\b|\bfoa\b|notice of intent to (issue|fund)|"
                        r"request for (information|applications|proposals)|\bsbir\b|\bsttr\b|"
                        r"(announces|invests|awards?|selects|available|opens applications for)\b.{0,60}\$\s?[\d.,]+\s?(million|billion)|"
                        r"\$\s?[\d.,]+\s?(million|billion)\b.{0,40}\b(for|to)\b.{0,40}(projects|research|grants|awards)", re.I)
AWARD_RX = re.compile(r"\b(selects|selected|selections|awards|awarded|invests|recipients)\b", re.I)


def classify_doc_type(title: str) -> str:
    t = title.lower()
    if FUNDING_RX.search(title):
        return "funding_award" if AWARD_RX.search(title) else "funding_opportunity"
    if "fomc statement" in t or ("federal reserve issues fomc" in t):
        return "fomc_statement"
    if t.startswith("executive order") or "executive order" in t:
        return "executive_order"
    if "sanction" in t or "ofac" in t or "designat" in t:
        return "sanctions_action"
    if "speech" in t or "remarks" in t or "testimony" in t:
        return "speech"
    return "release"


# ── strategy 1: RSS / Atom ────────────────────────────────────────────────

def parse_feed(text: str, base_url: str) -> list[dict]:
    fp = feedparser.parse(text)
    if fp.bozo and not fp.entries:
        return []
    items = []
    for e in fp.entries:
        title = clean_text(e.get("title"), 300)
        link = e.get("link") or e.get("id") or ""
        if not title or not link.startswith("http"):
            continue
        pub = None
        for key in ("published_parsed", "updated_parsed"):
            if e.get(key):
                pub = datetime(*e[key][:6], tzinfo=timezone.utc)
                break
        items.append({
            "title": title,
            "url": link.strip(),
            "summary": clean_text(e.get("summary") or e.get("description")),
            "published": pub,
            "doc_type": classify_doc_type(title),
            "meta": {"enclosure": e.enclosures[0].get("href")} if e.get("enclosures") else {},
        })
    return items


# ── strategy: Federal Register API ────────────────────────────────────────

def parse_federal_register(text: str, base_url: str) -> list[dict]:
    data = json.loads(text)
    out = []
    for r in data.get("results", []):
        if not r.get("title") or not r.get("html_url"):
            continue
        pub = None
        if r.get("publication_date"):
            pub = datetime.fromisoformat(r["publication_date"]).replace(tzinfo=timezone.utc)
        agencies = [a.get("name") for a in r.get("agencies", []) if a.get("name")]
        out.append({
            "title": clean_text(r["title"], 300),
            "url": r["html_url"],
            "summary": clean_text(r.get("abstract") or ""),
            "published": pub,
            "doc_type": classify_doc_type(r["title"]) if r.get("type") != "Rule" else "final_rule",
            "meta": {"agencies": agencies, "fr_type": r.get("type")},
        })
    return out


# ── strategy: SEC EDGAR submissions JSON (8-K) ────────────────────────────

ITEMS_8K = {
    "1.01": "Material definitive agreement", "1.02": "Termination of material agreement",
    "1.03": "Bankruptcy or receivership", "1.05": "Material cybersecurity incident",
    "2.01": "Completed acquisition or disposition", "2.02": "Results of operations",
    "2.03": "New direct financial obligation", "2.04": "Triggering event on obligation",
    "2.05": "Exit or restructuring costs", "2.06": "Material impairments",
    "3.01": "Delisting notice", "3.02": "Unregistered equity sale",
    "4.01": "Auditor change", "4.02": "Non-reliance on prior financials",
    "5.01": "Change in control", "5.02": "Officer/director departure or appointment",
    "5.03": "Bylaw or fiscal-year amendment", "5.07": "Shareholder vote results",
    "7.01": "Regulation FD disclosure", "8.01": "Other events", "9.01": "Financial statements and exhibits",
}


def parse_sec_submissions(text: str, base_url: str, company: dict, lookback_days: int = 30,
                          now: datetime | None = None) -> list[dict]:
    data = json.loads(text)
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    now = now or datetime.now(timezone.utc)
    cik = int(data.get("cik") or company["cik"])
    name = data.get("name") or company["name"]
    out = []
    for i, form in enumerate(forms):
        if form not in ("8-K", "8-K/A"):
            continue
        filed = datetime.fromisoformat(recent["filingDate"][i]).replace(tzinfo=timezone.utc)
        if (now - filed).days > lookback_days:
            continue
        acc = recent["accessionNumber"][i]
        acc_nodash = acc.replace("-", "")
        doc = (recent.get("primaryDocument") or [""] * len(forms))[i]
        url = (f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{doc}" if doc
               else f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/")
        codes = [c.strip() for c in (recent.get("items") or [""] * len(forms))[i].split(",") if c.strip()]
        material = [c for c in codes if c != "9.01"] or codes
        described = "; ".join(ITEMS_8K.get(c, f"Item {c}") for c in material) or "Current report"
        primary = material[0] if material else ""
        out.append({
            "title": f"{name} ({company.get('ticker', '')}) {form}: {described}",
            "url": url,
            "summary": f"Filed {filed.date().isoformat()}. Items: {', '.join(codes) or 'not listed'}.",
            "published": filed,
            "doc_type": f"8k:{primary}" if primary else "8k",
            "meta": {"company": name, "ticker": company.get("ticker"), "items_8k": codes},
        })
    return out


# ── strategy: configured CSS selectors ────────────────────────────────────

def parse_with_selectors(text: str, base_url: str, item_sel: str, title_sel: str | None,
                         date_sel: str | None) -> list[dict]:
    soup = BeautifulSoup(text, "lxml")
    out = []
    for node in soup.select(item_sel):
        a = node.select_one(title_sel) if title_sel else node.find("a", href=True)
        if a is None:
            continue
        if a.name != "a":
            a = a.find("a", href=True) or a.find_parent("a")
        if a is None or not a.get("href"):
            continue
        title = clean_text(a.get_text(" "), 300)
        if len(title) < 8:
            continue
        date_txt = node.select_one(date_sel).get_text(" ") if date_sel and node.select_one(date_sel) else node.get_text(" ")
        out.append({"title": title, "url": urljoin(base_url, a["href"]), "summary": "",
                    "published": find_date(date_txt), "doc_type": classify_doc_type(title), "meta": {}})
    return out


# ── strategy: feed autodiscovery ──────────────────────────────────────────

COMMON_FEED_PATHS = ["/feed/", "/rss", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml"]


def discover_feed_urls(text: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(text, "lxml")
    found = []
    for link in soup.find_all("link", href=True):
        rel = " ".join(link.get("rel", [])).lower()
        typ = (link.get("type") or "").lower()
        if "alternate" in rel and ("rss" in typ or "atom" in typ):
            found.append(urljoin(base_url, link["href"]))
    for a in soup.find_all("a", href=True):
        h = a["href"].lower()
        if (h.endswith(".rss") or h.endswith(".xml") or "/rss" in h or "/feed" in h) and "mailto" not in h:
            found.append(urljoin(base_url, a["href"]))
    root = f"{urlparse(base_url).scheme}://{urlparse(base_url).netloc}"
    found += [root + p for p in COMMON_FEED_PATHS]
    seen, ordered = set(), []
    for u in found:
        if u not in seen:
            seen.add(u)
            ordered.append(u)
    return ordered[:8]


# ── strategy: heuristic list extraction (layout-agnostic) ─────────────────

NAV_WORDS = re.compile(r"/(about|contact|careers|jobs|privacy|login|sign-?in|search|subscribe|"
                       r"accessibility|sitemap|faq|help|terms)(/|$)", re.I)


def _dom_signature(a) -> tuple:
    sig = []
    node = a
    for _ in range(4):
        node = node.parent
        if node is None or node.name in ("body", "html", "[document]"):
            break
        cls = ".".join(sorted(node.get("class", [])))[:40]
        sig.append(f"{node.name}.{cls}")
    return tuple(sig)


def _container_text(a, max_len: int = 600) -> str:
    node = a
    for _ in range(4):
        if node.parent is None:
            break
        node = node.parent
        txt = node.get_text(" ", strip=True)
        if len(txt) > max_len:
            break
        if find_date(txt):
            return txt
    return a.parent.get_text(" ", strip=True) if a.parent else ""


def heuristic_extract(text: str, base_url: str, link_pattern: str | None = None) -> tuple[list[dict], dict]:
    """Find the dominant repeated list of article links on any page.

    How it works:
    1. Drop page chrome (nav, header, footer, aside, scripts).
    2. Keep links on the same site whose text looks like a headline (20 to 250 characters).
    3. Group links by their DOM "signature" (the tag and class names of their 4 parents).
       A real article list repeats one signature; menus and footers repeat different ones.
    4. Pick the group with the best score: size, plus a bonus for links that have a date nearby.
    Returns (items, diagnostics) so the health tab can show why a choice was made.
    """
    soup = BeautifulSoup(text, "lxml")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "noscript", "form"]):
        tag.decompose()
    host = urlparse(base_url).netloc.replace("www.", "")
    rx = re.compile(link_pattern) if link_pattern else None
    groups: dict[tuple, list] = defaultdict(list)
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        p = urlparse(href)
        if p.scheme not in ("http", "https") or host not in p.netloc:
            continue
        if NAV_WORDS.search(p.path) or p.path.rstrip("/") == urlparse(base_url).path.rstrip("/"):
            continue
        if rx and not rx.search(href):
            continue
        title = clean_text(a.get_text(" "), 300)
        if not (20 <= len(title) <= 250):
            continue
        groups[_dom_signature(a)].append((a, href, title))

    best, best_score, scored = None, 0.0, []
    for sig, links in groups.items():
        uniq = {h for _, h, _ in links}
        if len(uniq) < 3 and not rx:
            continue
        dated = sum(1 for a, _, _ in links if find_date(_container_text(a)))
        score = len(uniq) + 2 * dated
        scored.append({"signature": " > ".join(reversed(sig)), "links": len(uniq), "dated": dated, "score": score})
        if score > best_score:
            best, best_score = sig, score

    diag = {"candidate_groups": sorted(scored, key=lambda g: -g["score"])[:5]}
    if best is None:
        return [], diag
    items, seen = [], set()
    for a, href, title in groups[best]:
        if href in seen:
            continue
        seen.add(href)
        items.append({"title": title, "url": href, "summary": "",
                      "published": find_date(_container_text(a)),
                      "doc_type": classify_doc_type(title), "meta": {}})
    diag["chosen_signature"] = " > ".join(reversed(best))
    return items, diag


# ── strategy: OSTI.gov records API (DOE-funded research output) ───────────

def parse_osti(text: str, base_url: str) -> list[dict]:
    data = json.loads(text)
    out = []
    for r in data if isinstance(data, list) else data.get("records", []):
        title = clean_text(r.get("title"), 300)
        url = ""
        for l in r.get("links", []) or []:
            if l.get("rel") == "citation":
                url = l.get("href", "")
                break
        if not url and r.get("osti_id"):
            url = f"https://www.osti.gov/biblio/{r['osti_id']}"
        if not title or not url:
            continue
        pub = None
        for k in ("entry_date", "publication_date"):
            if r.get(k):
                try:
                    pub = datetime.fromisoformat(str(r[k]).replace("Z", "+00:00"))
                    pub = pub if pub.tzinfo else pub.replace(tzinfo=timezone.utc)
                    break
                except ValueError:
                    continue
        subjects = r.get("subjects") or []
        out.append({"title": title, "url": url, "summary": clean_text(r.get("description"), 400),
                    "published": pub, "doc_type": "research_output",
                    "meta": {"subjects": subjects[:12], "product_type": r.get("product_type"),
                             "research_orgs": (r.get("research_orgs") or [])[:3],
                             "sponsor_orgs": (r.get("sponsor_orgs") or [])[:3]}})
    return out


# ── strategy: data table (for listing pages such as ARPA-E's Investor Hub) ─

def parse_table(text: str, base_url: str, table_selector: str | None = None,
                drop_columns: tuple = ()) -> list[dict]:
    """Each table row becomes an item: first column = title, first non-mail link = URL,
    other columns = summary and meta. Email addresses are never kept."""
    soup = BeautifulSoup(text, "lxml")
    tables = soup.select(table_selector) if table_selector else soup.find_all("table")
    # the biggest table wins (pages often hold a placeholder or layout table too)
    table = max(tables, key=lambda t: len(t.find_all("tr")), default=None)
    if table is None:
        return []
    heads = [clean_text(th.get_text(" "), 80) for th in table.select("thead th")] or \
            [clean_text(td.get_text(" "), 80) for td in table.find("tr").find_all(["th", "td"])]
    body_rows = table.select("tbody tr") or table.find_all("tr")[1:]
    out = []
    for tr in body_rows:
        cells = tr.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        vals = {}
        for h, c in zip(heads, cells):
            if h in drop_columns:
                continue
            links = [a for a in c.find_all("a", href=True) if not a["href"].startswith("mailto:")]
            vals[h] = clean_text(c.get_text(" "), 160)
            if links and h != heads[0]:
                vals[h + " link"] = urljoin(base_url, links[0]["href"])
        title = clean_text(cells[0].get_text(" "), 200)
        first = next((a for a in cells[0].find_all("a", href=True) if not a["href"].startswith("mailto:")), None)
        if not title:
            continue
        summary = "; ".join(f"{h}: {v}" for h, v in vals.items() if h != heads[0] and not h.endswith(" link") and v)
        out.append({"uid": f"{base_url.rstrip('/')}/row/{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}", "title": title,
                    "url": urljoin(base_url, first["href"]) if first else base_url, "summary": summary,
                    "published": None, "doc_type": "investor_listing", "meta": {"table": vals}})
    return out
