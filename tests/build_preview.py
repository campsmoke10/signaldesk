"""Inline demo/data/*.json into a standalone preview page: demo/preview.html"""
import json
from pathlib import Path
R = Path(__file__).resolve().parent.parent
d = {k: json.loads((R / "demo" / "data" / f"{k}.json").read_text()) for k in ("items", "signals", "health", "bills", "markets", "trades", "fiscal", "ftc")}
blob = json.dumps(d, ensure_ascii=False).replace("</", "<\\/")
html = (R / "docs" / "index.html").read_text()
html = html.replace("<script>\n/* SignalDesk interface.", f"<script>window.__SIGNALDESK__={blob};</script>\n<script>\n/* SignalDesk interface.", 1)
(R / "demo" / "preview.html").write_text(html)
print("ok", len(html))
