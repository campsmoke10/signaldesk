"""Corporate insider trades (SEC Form 4) and House member trades (STOCK Act
Periodic Transaction Reports), with the committee-overlap check.

Sources (all official, no keys):
  SEC EDGAR submissions JSON and Form 4 XML      insider name, role, code, shares, price
  House Clerk annual disclosure index (ZIP/XML)  every PTR filed: member, district, date, DocID
  House Clerk PTR PDFs                            the transactions (e-filed PDFs carry text;
                                                  scanned paper filings are listed, not parsed)
  congress-legislators (GitHub, community-run)   members, parties, committee assignments
  SEC company_tickers.json + submissions          ticker -> company -> SIC industry code

Committee-overlap levels (a custom metric, explained in the Method tab):
  0  no overlap found
  1  jurisdiction: the member sits on a committee whose jurisdiction covers the
     company's industry (jurisdiction.yaml maps SIC codes to committees)
  2  jurisdiction + timing: that committee also held a hearing or markup within
     30 days before or after the trade
Broad committees (taxes, spending, oversight) are shown but never counted.
This describes a coincidence of role, industry and timing. It is not evidence
of wrongdoing: trades are often made by spouses or advisers, amounts are ranges,
and many members hold diversified portfolios.
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import yaml

from .fetch import FetchError, Fetcher

FORM4_CODES = {"P": "Open-market purchase", "S": "Open-market sale", "A": "Grant or award", "M": "Option exercise",
               "F": "Tax withholding", "G": "Gift", "C": "Conversion", "D": "Disposition to issuer",
               "X": "Option exercise", "J": "Other", "W": "Inheritance"}
PTR_TYPES = {"P": "Purchase", "S": "Sale", "S (partial)": "Partial sale", "E": "Exchange"}
OWNERS = {"SP": "Spouse", "JT": "Joint", "DC": "Dependent child"}


def _d(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s[:10], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _txt(node, path):
    el = node.find(path) if node is not None else None
    return (el.text or "").strip() if el is not None and el.text else ""


# ── SEC Form 4 ───────────────────────────────────────────────────────────

def form4_url(cik: int, accession: str, primary_doc: str) -> str:
    raw = re.sub(r"^xsl[^/]+/", "", primary_doc or "")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{raw}"


def parse_form4(xml_text: str, url: str, filed: str) -> list[dict]:
    root = ET.fromstring(xml_text.encode() if isinstance(xml_text, str) else xml_text)
    issuer = root.find("issuer")
    ticker = _txt(issuer, "issuerTradingSymbol").upper()
    company = _txt(issuer, "issuerName")
    owners = []
    for ro in root.findall("reportingOwner"):
        rel = ro.find("reportingOwnerRelationship")
        roles = []
        if _txt(rel, "isDirector") in ("1", "true"):
            roles.append("Director")
        if _txt(rel, "isOfficer") in ("1", "true"):
            roles.append(_txt(rel, "officerTitle") or "Officer")
        if _txt(rel, "isTenPercentOwner") in ("1", "true"):
            roles.append("10% owner")
        owners.append({"name": _txt(ro, "reportingOwnerId/rptOwnerName"), "role": ", ".join(roles) or "Other"})
    plan = _txt(root, "aff10b5One") in ("1", "true")
    out = []
    for t in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _txt(t, "transactionCoding/transactionCode")
        shares = _num(_txt(t, "transactionAmounts/transactionShares/value"))
        price = _num(_txt(t, "transactionAmounts/transactionPricePerShare/value"))
        ad = _txt(t, "transactionAmounts/transactionAcquiredDisposedCode/value")
        for o in owners[:1]:
            out.append({"kind": "insider", "ticker": ticker, "company": company, "insider": o["name"], "role": o["role"],
                        "date": _d(_txt(t, "transactionDate/value")), "filed": filed, "code": code,
                        "code_label": FORM4_CODES.get(code, code), "shares": shares, "price": price,
                        "value": round(shares * price, 2) if shares and price else None,
                        "direction": "buy" if ad == "A" else "sell" if ad == "D" else "",
                        "owned_after": _num(_txt(t, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")),
                        "plan_10b5_1": plan, "security": _txt(t, "securityTitle/value"), "url": url})
    return out


def _num(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def cluster_buys(rows: list[dict], window_days: int = 30) -> dict:
    """Ticker -> list of insiders when 2+ different insiders made open-market purchases within the window."""
    buys = defaultdict(list)
    for r in rows:
        if r["code"] == "P" and r["date"]:
            buys[r["ticker"]].append(r)
    out = {}
    for tk, rs in buys.items():
        rs.sort(key=lambda r: r["date"])
        for i, r in enumerate(rs):
            start = datetime.fromisoformat(r["date"])
            names = {x["insider"] for x in rs[i:] if datetime.fromisoformat(x["date"]) - start <= timedelta(days=window_days)}
            if len(names) >= 2:
                out[tk] = sorted(names)
                break
    return out


def collect_insiders(fetcher: Fetcher, watchlist: list, sub_url: str, cache: dict, cfg: dict, now: datetime,
                     attempts: list) -> list[dict]:
    rows = []
    since = (now - timedelta(days=cfg.get("lookback_days", 45))).date()
    for co in watchlist:
        url = sub_url.replace("{cik}", f"{int(co['cik']):010d}")
        try:
            d = json.loads(fetcher.get(url).text)
        except (FetchError, ValueError) as e:
            attempts.append({"strategy": "form4", "url": url, "result": "error", "detail": f"{co['name']}: {str(e)[:100]}"})
            continue
        rec = d.get("filings", {}).get("recent", {})
        forms = rec.get("form", [])
        n = 0
        for i, f in enumerate(forms):
            if f not in ("4", "4/A"):
                continue
            filed = rec["filingDate"][i]
            if datetime.fromisoformat(filed).date() < since or n >= cfg.get("max_filings_per_company", 10):
                continue
            n += 1
            acc = rec["accessionNumber"][i]
            if acc in cache:
                rows += cache[acc]
                continue
            doc = (rec.get("primaryDocument") or [""] * len(forms))[i]
            if not doc.endswith(".xml"):
                continue
            furl = form4_url(co["cik"], acc, doc)
            try:
                parsed = parse_form4(fetcher.get(furl).text, furl, filed)
                cache[acc] = parsed
                rows += parsed
            except (FetchError, ET.ParseError) as e:
                attempts.append({"strategy": "form4", "url": furl, "result": "error", "detail": str(e)[:120]})
        attempts.append({"strategy": "form4", "url": url, "result": "ok", "detail": f"{co['name']}: {n} Form 4 filings"})
    return rows


# ── House Periodic Transaction Reports ───────────────────────────────────

def parse_fd_index(zip_bytes: bytes) -> list[dict]:
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    name = next((n for n in zf.namelist() if n.lower().endswith(".xml")), None)
    if not name:
        raise ValueError("no XML index in ZIP")
    root = ET.fromstring(zf.read(name))
    out = []
    for m in root.iter():
        kids = {c.tag.lower(): (c.text or "").strip() for c in m}
        if "docid" in kids and "filingtype" in kids:
            out.append({"last": kids.get("last", ""), "first": kids.get("first", ""), "prefix": kids.get("prefix", ""),
                        "suffix": kids.get("suffix", ""), "type": kids.get("filingtype", ""),
                        "state_dst": kids.get("statedst", ""), "year": kids.get("year", ""),
                        "filed": _d(kids.get("filingdate")), "doc_id": kids.get("docid", "")})
    return out


TAIL = re.compile(r"\[(?P<atype>[A-Z]{2,4})\]\s*(?P<type>S\s*\(partial\)|P|S|E)\s+(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+"
                  r"(?P<notif>\d{1,2}/\d{1,2}/\d{4})\s*(?P<amount>\$[\d,]+\s*-\s*(?:\$[\d,]+)?|Over\s+\$[\d,]+|\$[\d,]+)?")
NOISE = re.compile(r"^(F\s*S|S\s*O|D|Filing Status|Subholding Of|Description|Comments?|ID\b|Owner\b|Asset\b|"
                   r"\* For the complete|Cap\.|Name:|Status:|State/District|Digitally Signed|Filing ID|I CERTIFY|"
                   r"Transactions|Clerk of the House|Periodic Transaction Report)", re.I)
TICKER = re.compile(r"\(([A-Z][A-Z0-9.\-]{0,6})\)\s*$")


def parse_ptr_text(text: str) -> list[dict]:
    lines = [re.sub(r"\s+", " ", l).strip() for l in (text or "").splitlines()]
    lines = [l for l in lines if l]
    out = []
    for i, line in enumerate(lines):
        m = TAIL.search(line)
        if not m:
            continue
        asset = line[: m.start()].strip()
        # asset names often wrap: pull in up to 2 preceding lines that are part of this row
        j = i - 1
        while j >= 0 and j >= i - 2 and not NOISE.match(lines[j]) and not TAIL.search(lines[j]) \
                and not re.match(r"^\$[\d,]+$", lines[j]) and not lines[j].endswith(("?", ":")):
            asset = f"{lines[j]} {asset}".strip()
            j -= 1
        owner = ""
        om = re.match(r"^(SP|JT|DC)\s+", asset)
        if om:
            owner, asset = OWNERS[om.group(1)], asset[om.end():]
        amount = (m.group("amount") or "").strip()
        if amount.endswith("-") and i + 1 < len(lines):
            nm = re.match(r"^\$[\d,]+", lines[i + 1])
            if nm:
                amount = f"{amount} {nm.group(0)}"
        tk = TICKER.search(asset)
        typ = re.sub(r"\s+", " ", m.group("type"))
        out.append({"owner": owner or "Self", "asset": asset[:160], "ticker": tk.group(1) if tk else None,
                    "asset_type": m.group("atype"), "type": PTR_TYPES.get(typ, typ),
                    "date": _d(m.group("date")), "notified": _d(m.group("notif")), "amount": amount or None})
    return out


def pdf_text(pdf_bytes: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(pdf_bytes)).pages)


def collect_house(fetcher: Fetcher, cfg: dict, cache: dict, now: datetime, attempts: list) -> list[dict]:
    years = {now.year} | ({now.year - 1} if now.month <= 2 else set())
    since = (now - timedelta(days=cfg.get("lookback_days", 90))).date().isoformat()
    filings = []
    for y in sorted(years):
        url = cfg["index_url"].replace("{year}", str(y))
        try:
            idx = parse_fd_index(fetcher.get_bytes(url))
            ptrs = [f for f in idx if f["type"].upper() == "P" and (f["filed"] or "") >= since]
            filings += ptrs
            attempts.append({"strategy": "house_fd_index", "url": url, "result": "ok",
                             "detail": f"{len(idx)} filings in index, {len(ptrs)} transaction reports in window"})
        except (FetchError, ValueError, zipfile.BadZipFile, ET.ParseError) as e:
            attempts.append({"strategy": "house_fd_index", "url": url, "result": "error", "detail": str(e)[:160]})
    fresh = 0
    for f in sorted(filings, key=lambda f: f["filed"] or "", reverse=True):
        key = f["doc_id"]
        if key in cache:
            continue
        if fresh >= cfg.get("max_new_pdfs_per_run", 60):
            break
        url = cfg["pdf_url"].replace("{year}", f["year"] or str(now.year)).replace("{docid}", key)
        fresh += 1
        try:
            text = pdf_text(fetcher.get_bytes(url))
            txns = parse_ptr_text(text)
            status = "parsed" if txns else ("scanned" if len(text.strip()) < 40 else "unparsed")
        except (FetchError, Exception) as e:   # a bad PDF must not stop the run
            txns, status = [], f"error: {str(e)[:80]}"
        cache[key] = {**f, "url": url, "status": status, "txns": txns}
    attempts.append({"strategy": "house_ptr_pdf", "url": cfg["pdf_url"], "result": "ok",
                     "detail": f"{fresh} new reports read, {len(filings)} in window"})
    return [cache[f["doc_id"]] for f in filings if f["doc_id"] in cache]


# ── roster, industries, overlap ──────────────────────────────────────────

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", s)


class Roster:
    def __init__(self, legislators: list, committees: list, membership: dict):
        self.by_last = defaultdict(list)
        for p in legislators:
            t = p["terms"][-1]
            rec = {"bioguide": p["id"]["bioguide"], "name": p["name"].get("official_full") or
                   f"{p['name']['first']} {p['name']['last']}", "party": t.get("party", ""), "chamber":
                   "House" if t["type"] == "rep" else "Senate", "state": t.get("state"), "district": t.get("district")}
            self.by_last[_norm(p["name"]["last"])].append(rec)
        self.names = {}
        for c in committees:
            self.names[c["thomas_id"]] = c["name"]
            for sc in c.get("subcommittees", []) or []:
                self.names[c["thomas_id"] + sc["thomas_id"]] = f"{c['name']}: {sc['name']}"
        self.member_of = defaultdict(set)
        for cid, members in membership.items():
            for m in members or []:
                self.member_of[m["bioguide"]].add(cid)

    def match(self, last: str, state_dst: str, chamber: str = "House") -> dict | None:
        cands = [c for c in self.by_last.get(_norm(last), []) if c["chamber"] == chamber]
        st = (state_dst or "")[:2]
        dist = re.sub(r"\D", "", (state_dst or "")[2:])
        cands = [c for c in cands if not st or c["state"] == st] or cands
        if len(cands) > 1 and dist:
            cands = [c for c in cands if str(c.get("district")) == str(int(dist))] or cands
        return cands[0] if len(cands) == 1 else None

    def committees(self, bioguide: str) -> list[str]:
        return sorted(c for c in self.member_of.get(bioguide, set()) if len(c) == 4)


def load_roster(fetcher: Fetcher, cfg: dict) -> Roster:
    get = lambda k: yaml.safe_load(fetcher.get(cfg[k]).text)
    return Roster(get("legislators"), get("committees"), get("membership"))


class Jurisdiction:
    def __init__(self, cfg: dict):
        self.broad = set(cfg.get("broad", []))
        self.rules = []
        for r in cfg["rules"]:
            lo, hi = (int(x) for x in str(r["sic"]).split("-"))
            self.rules.append((lo, hi, r["label"], set(r["committees"])))

    def for_sic(self, sic) -> tuple[str | None, set]:
        try:
            s = int(sic)
        except (TypeError, ValueError):
            return None, set()
        for lo, hi, label, cs in self.rules:
            if lo <= s <= hi:
                return label, cs
        return None, set()


def house_code_to_thomas(code: str) -> str:
    return "HLIG" if code.startswith("IG") else "HS" + code[:2]


def overlap(trade_date: str | None, member_committees: list, sic, juris: Jurisdiction, meetings: list,
            window: int = 30) -> dict:
    industry, cs = juris.for_sic(sic)
    hits = [c for c in member_committees if c in cs]
    broad = [c for c in member_committees if c in juris.broad]
    near = []
    if hits and trade_date:
        td = datetime.fromisoformat(trade_date)
        for m in meetings:
            if m["committee"] in hits and m["date"]:
                gap = (datetime.fromisoformat(m["date"][:10]) - td).days
                if abs(gap) <= window:
                    near.append({**m, "days_from_trade": gap})
    level = 2 if near else 1 if hits else 0
    return {"level": level, "industry": industry, "committees": hits, "broad": broad,
            "meetings": sorted(near, key=lambda m: abs(m["days_from_trade"]))[:5]}


def sic_for_tickers(fetcher: Fetcher, tickers: set, cfg: dict, cache: dict, attempts: list) -> dict:
    tmap = cache.setdefault("ticker_cik", {})
    if tickers - set(tmap) and not cache.get("_tickers_loaded"):
        try:
            data = json.loads(fetcher.get(cfg["sec_tickers"]).text)
            for v in data.values():
                tmap[v["ticker"].upper()] = v["cik_str"]
            cache["_tickers_loaded"] = True
        except (FetchError, ValueError) as e:
            attempts.append({"strategy": "sec_tickers", "url": cfg["sec_tickers"], "result": "error", "detail": str(e)[:120]})
    sics = cache.setdefault("cik_sic", {})
    budget = cfg.get("max_sic_lookups", 80)
    for tk in tickers:
        cik = tmap.get(tk)
        if not cik or str(cik) in sics or budget <= 0:
            continue
        budget -= 1
        try:
            d = json.loads(fetcher.get(cfg["sec_submissions"].replace("{cik}", f"{int(cik):010d}")).text)
            sics[str(cik)] = {"sic": d.get("sic"), "desc": d.get("sicDescription"), "name": d.get("name")}
        except (FetchError, ValueError):
            sics[str(cik)] = {"sic": None, "desc": None, "name": None}
    return {tk: sics.get(str(tmap.get(tk)), {}) for tk in tickers}


def build_congress_rows(filings: list[dict], roster: Roster | None, sic_info: dict, juris: Jurisdiction,
                        meetings: list, cfg: dict) -> list[dict]:
    rows = []
    for f in filings:
        member = roster.match(f["last"], f["state_dst"]) if roster else None
        cms = roster.committees(member["bioguide"]) if (roster and member) else []
        for t in f["txns"] or [{}]:
            info = sic_info.get(t.get("ticker") or "", {}) if t else {}
            ov = overlap(t.get("date"), cms, info.get("sic"), juris, meetings, cfg.get("overlap_window_days", 30)) \
                if t else {"level": 0, "committees": [], "broad": [], "meetings": [], "industry": None}
            days = None
            if t.get("date") and f.get("filed"):
                days = (datetime.fromisoformat(f["filed"]) - datetime.fromisoformat(t["date"])).days
            rows.append({
                "kind": "congress", "chamber": "House", "member": member["name"] if member else
                f"{f['first']} {f['last']}".strip(), "matched": bool(member), "party": member["party"] if member else "",
                "state_dst": f["state_dst"], "committees": [{"id": c, "name": roster.names.get(c, c)} for c in cms] if roster else [],
                "filed": f["filed"], "doc_url": f["url"], "report_status": f["status"],
                **({k: t.get(k) for k in ("owner", "asset", "ticker", "asset_type", "type", "date", "amount")} if t else {}),
                "company": info.get("name"), "sic": info.get("sic"), "sic_desc": info.get("desc"),
                "days_to_file": days, "late": days is not None and days > cfg.get("filing_deadline_days", 45),
                "overlap": ov,
            })
    rows.sort(key=lambda r: (r.get("filed") or "", r.get("date") or ""), reverse=True)
    return rows


def collect(fetcher: Fetcher, cfg: dict, watchlist: list, sub_url: str, items: list, juris_cfg: dict,
            cache: dict, now: datetime) -> tuple[dict, list]:
    attempts, health = [], []
    insiders, congress = [], []
    if cfg.get("insiders", {}).get("enabled", True):
        insiders = collect_insiders(fetcher, watchlist, sub_url, cache.setdefault("form4", {}), cfg["insiders"], now, attempts)
        insiders = [r for r in insiders if r["date"]]
        insiders.sort(key=lambda r: (r["date"], r["filed"]), reverse=True)
    clusters = cluster_buys(insiders)
    hc = cfg.get("house_ptr", {})
    if hc.get("enabled", True):
        filings = collect_house(fetcher, hc, cache.setdefault("ptr", {}), now, attempts)
        roster = None
        try:
            roster = load_roster(fetcher, cfg["roster"])
        except (FetchError, yaml.YAMLError, KeyError) as e:
            attempts.append({"strategy": "roster", "url": "", "result": "error", "detail": str(e)[:120]})
        tickers = {t["ticker"] for f in filings for t in f["txns"] if t.get("ticker")}
        sic_info = sic_for_tickers(fetcher, tickers, {**cfg, "sec_submissions": sub_url}, cache, attempts)
        meetings = [{"committee": house_code_to_thomas(i["meta"]["committee_code"]), "date": i["meta"].get("event_date"),
                     "title": i["title"], "url": i["url"], "kind": i["doc_type"]}
                    for i in items if i.get("meta", {}).get("committee_code") and i["meta"].get("event_date")]
        congress = build_congress_rows(filings, roster, sic_info, Jurisdiction(juris_cfg), meetings, hc)
    ok = bool(insiders) or bool(congress)
    health.append({"id": "trades", "name": "Insider and congressional trades", "org": "SEC EDGAR / House Clerk",
                   "group": "markets", "type": "trades", "status": "ok" if ok else "failing",
                   "message": f"{len(insiders)} insider transactions, {len(congress)} House transaction rows."
                   if ok else "No trades collected; see the attempt log.",
                   "strategy": "official filings", "url_used": None, "items_found": len(insiders) + len(congress),
                   "new_items": 0, "consecutive_failures": 0, "last_success": now.isoformat(timespec="seconds") if ok else None,
                   "last_new_item": None, "usual_items": None, "attempts": attempts[-14:]})
    return {"generated": now.isoformat(timespec="seconds"), "insiders": insiders[:400], "clusters": clusters,
            "congress": congress[:600]}, health
