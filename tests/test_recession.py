"""Economic health indicators: rules and math on synthetic data (offline)."""
import io
import math
from datetime import date, datetime, timedelta, timezone

from openpyxl import Workbook

from tracker import recession as R

NOW = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)


def days(n, fn, step=1):
    d0 = NOW.date() - timedelta(days=n)
    return [((d0 + timedelta(days=i)).isoformat(), fn(i)) for i in range(0, n, step)]


def months(n, fn):
    out, y, m = [], NOW.year - (n // 12) - 1, NOW.month
    for i in range(n):
        out.append((date(y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1, 1).isoformat(), fn(i)))
    return out


SERIES = {
    "VIXCLS": days(400, lambda i: 18 if i < 380 else 34),                    # spike at the end
    "T10Y3M": days(1000, lambda i: -0.8 if 300 < i < 900 else 0.4),          # inverted, now positive
    "T10Y2Y": days(1000, lambda i: 0.5),
    "CPIAUCSL": months(48, lambda i: 300 * 1.025 ** (i / 12)),               # 2.5%/yr
    "CPILFESL": months(48, lambda i: 310 * 1.03 ** (i / 12)),
    "UMCSENT": months(72, lambda i: 55.0),
    "SAHMREALTIME": months(48, lambda i: 0.2),
    "ICSA": [(d, 220000 if i < 90 else 300000) for i, (d, _) in enumerate(days(730, lambda i: 0, 7))],
    "A679RC1Q027SBEA": [(d, 1000 * 1.2 ** (i / 4)) for i, (d, _) in enumerate(months(72, lambda i: 0)[::3])],
    "HOUST": months(48, lambda i: 1500 if i < 36 else 1100),
    "TEMPHELPS": months(48, lambda i: 2500.0),
    "DFF": days(450, lambda i: 4.5 if i < 300 else 3.75),
    "SP500": days(1500, lambda i: 4000 + 3 * i),                              # steady climb
    "NASDAQCOM": days(1500, lambda i: 15000 + 5 * i - (0 if i < 1400 else 60 * (i - 1400))),  # late slide
    "DJIA": days(1500, lambda i: 30000 + 50 * math.sin(i / 9)),
}


def xlsx():
    wb = Workbook()
    ws = wb.active
    ws.append(["Private construction, SAAR"])
    ws.append(["Date", "Total", "Data center", "Office"])
    for i in range(30):
        ws.append([datetime(2024, 6, 1) + timedelta(days=31 * i), 1, 40000 * 1.05 ** i, 1])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


BIGMAC = "date,iso_a3,currency_code,name,local_price,dollar_ex,dollar_price,USD_raw\n" + \
    "2026-07-01,USA,USD,United States,6.0,1,6.0,0\n2026-07-01,JPN,JPY,Japan,480,150,3.2,-0.47\n" + \
    "2026-07-01,EUZ,EUR,Euro area,5.6,0.9,6.2,0.03\n2025-07-01,USA,USD,United States,5.8,1,5.8,0\n"


class Resp:
    def __init__(self, t): self.text = t


class FakeFetcher:
    def get(self, url, **kw):
        sid = url.split("id=")[1].split("&")[0]
        return Resp("observation_date," + sid + "\n" + "\n".join(f"{d},{v}" for d, v in SERIES[sid]))

    def get_bytes(self, url):
        return xlsx()


def test_all_indicators_and_rules():
    data, health = R.collect(FakeFetcher(), {}, {}, NOW)
    by = {i["id"]: i for i in data["indicators"]}
    assert not data["errors"], data["errors"]
    assert by["vix"]["status"] == "warning" and by["vix"]["value"] == 34
    assert by["t10y3m"]["status"] == "watch"            # un-inverted after a long inversion
    assert by["t10y2y"]["status"] == "clear"
    assert by["cpi"]["status"] == "clear" and abs(by["cpi"]["value"] - 2.5) < 0.2
    assert by["sentiment"]["status"] == "warning"
    assert by["sahm"]["status"] == "clear"
    assert by["claims"]["status"] == "warning"          # +36% off the low
    assert by["ai_capex"]["status"] == "watch"          # 20%/yr = boom pace
    assert by["datacenters"]["status"] == "watch"       # ~80%/yr
    assert by["tech_sp500"]["status"] == "watch" and by["tech_sp500"]["detail"]["rsi"] > 70
    assert by["tech_nasdaqcom"]["status"] == "warning"
    assert "bigmac" not in by
    assert by["housing"]["status"] == "warning" and by["temp_help"]["status"] == "clear"
    assert by["fed"]["m"]["trend"] == "cutting"
    rules = {r["id"]: r for r in data["inferences"]}
    assert rules["curve_cuts"]["state"] == "off" and rules["uninversion"]["state"] == "on"
    assert rules["ai_bust"]["state"] == "off"            # still growing fast
    assert rules["early_movers"]["state"] == "near"      # housing down, temp jobs fine
    assert rules["why_cutting"]["state"] == "on"         # claims red + housing red
    assert data["inferences"][0]["state"] == "on"
    assert data["overall"] == "warning" and health["status"] == "ok"
    assert all(len(i.get("chart", {}).get("points", [])) <= 125 for i in data["indicators"])


def test_rsi_math_known_values():
    up = list(range(1, 40))
    assert R.rsi(up)[-1] == 100.0
    flat_then_down = [10] * 15 + [9]
    assert R.rsi(flat_then_down)[-1] == 0.0


def test_failure_keeps_yesterday_marked_stale():
    class Broken(FakeFetcher):
        def get(self, url, **kw):
            if "VIXCLS" in url:
                raise RuntimeError("down")
            return super().get(url)
    prev = {"indicators": [{"id": "vix", "status": "clear", "value": 15}]}
    data, health = R.collect(Broken(), {}, prev, NOW)
    v = next(i for i in data["indicators"] if i["id"] == "vix")
    assert v["stale"] and health["status"] == "degraded"


def test_ai_bust_rule_fires_when_spending_shrinks():
    by = {"ai_capex": {"value": -3.0, "m": {"peak_2y": 25.0}},
          "datacenters": {"value": 50, "m": {"growth": 10.0, "peak_growth_2y": 90.0}}}
    r = {x["id"]: x for x in R.inferences(by)}["ai_bust"]
    assert r["state"] == "on" and "shrinking" in r["if"]
    by["ai_capex"]["value"] = 12.0
    assert {x["id"]: x for x in R.inferences(by)}["ai_bust"]["state"] == "near"   # slowing hard from a boom
