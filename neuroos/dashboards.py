"""Portable dashboards. Only Floki's fixed renderer can run in the export."""
from __future__ import annotations

import base64
import csv
from decimal import Decimal
import hashlib
import html
import io
import json
from pathlib import Path
import re
from statistics import median

from .components import validate_components

WEB = Path(__file__).parent / "web"
STYLE = """
*{box-sizing:border-box}
body{background:#eef3f6;color:#172839;font:16px/1.5 system-ui;margin:0 auto;padding:4vw;max-width:1280px}
header{color:#166759;font-weight:700;font-size:14px;letter-spacing:2px}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,450px),1fr));gap:18px}
section{background:white;padding:22px;border:1px solid #d6e1e7;border-radius:16px;overflow:auto}
section:only-child,section:last-child:nth-child(odd){grid-column:1/-1}
h1,h3,label,span{overflow-wrap:anywhere}h3{margin:0 0 16px}
input,select,button{max-width:100%;border:1px solid #c9d4dc;padding:10px;border-radius:8px;font:inherit}
button{cursor:pointer;background:#115d54;color:white}input{accent-color:#115d54}
.component-fields,.component-controls{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}
.component-fields label{display:grid;gap:6px;min-width:0}.component-result{display:block;font-size:24px;margin:14px 0}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:9px;border-bottom:1px solid #dde6eb}
.component-range,.bar-row{display:flex;align-items:center;gap:10px;justify-content:space-between}
meter{flex:1}.muted{color:#56677a;font-size:14px}
"""
BOOT = """
const data = JSON.parse(document.getElementById("spec").textContent);
window.renderFlokiComponents(document.querySelector("main"),data.components);
"""


def _hash(text):
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def dashboard_bytes(title, components):
    if not isinstance(title, str) or not title.strip() or len(title)>120 or not title.isprintable():
        raise ValueError("Use a short single-line title")
    if not validate_components(components):
        raise ValueError("At least one component required")
    raw = json.dumps({"title": title, "components": components}, ensure_ascii=True, allow_nan=False)
    spec = raw.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    if len(spec) > 300_000:
        raise ValueError("Reduce dashboard size")
    script = (WEB/"components.js").read_text(encoding="utf-8") + BOOT
    title = html.escape(title)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-{_hash(script)}'; style-src 'sha256-{_hash(STYLE)}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{STYLE}</style></head>
<body><header>FLOKI</header><h1>{title}</h1><main></main>
<script type="application/json" id="spec">{spec}</script>
<script>{script}</script></body></html>""".encode()


def dashboard_schema(data):
    # Read only bounded inert JSON. Do not serve stored HTML to the workspace.
    start = b'<script type="application/json" id="spec">'
    raw = data.partition(start)[2].partition(b"</script>")[0]
    if not raw or len(raw)>300_000:
        raise ValueError("Missing dashboard data")
    try:
        spec = json.loads(raw)
    except RecursionError as exc:
        raise ValueError("Invalid dashboard") from exc
    if not isinstance(spec, dict) or set(spec)!={"title","components"}:
        raise ValueError("Invalid dashboard")
    if not validate_components(spec["components"]) or not isinstance(spec["title"],str) or len(spec["title"])>120:
        raise ValueError("Invalid dashboard fields")
    return spec


def dashboard_preview(data, *, receipts=()):
    """Render known dashboard bytes even when the tool receipt is still pending."""
    try:
        spec=dashboard_schema(data)
        sha=hashlib.sha256(data).hexdigest()
        verified=any(e.get("kind")=="receipt" and e.get("ok") and e.get("result",{}).get("dashboard")
                     and e["result"].get("artifact",{}).get("sha256")==sha for e in receipts)
        if verified or data==dashboard_bytes(spec["title"],spec["components"]):
            return spec
    except (TypeError,ValueError,RecursionError):
        pass
    return {"kind":"source"}


def create_dashboard(ws, args):
    if not args["name"].lower().endswith(".html"):
        raise ValueError("Use an HTML file name")
    data = dashboard_bytes(args["title"], args["components"])
    if dashboard_schema(data) != {"title":args["title"], "components":args["components"]}:
        raise ValueError("Dashboard readback failed")
    return {"artifact":ws.create(args["name"], data), "dashboard":True}


def _summarize(data, group, value):
    if len(data)>500_000 or not group or not value or group == value:
        raise ValueError("Provide a CSV up to 500 KB and two distinct columns")
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    header = next(rows, [])
    if (not 2 <= len(header) <= 80 or len(set(header)) != len(header)
            or value not in header or group not in header or max(map(len,header))>80):
        raise ValueError("Select existing columns with unique short headers")
    labels, numbers = header.index(group), header.index(value)
    buckets = {}
    count = 0
    for count,row in enumerate(rows,1):
        if count>10000 or len(row)!=len(header):
            raise ValueError("Require rectangular CSV with at most 10000 rows")
        label = row[labels].strip()
        raw = row[numbers].strip()
        if not 1<=len(label)<=100 or not re.fullmatch(r"[+-]?[0-9]{1,12}(?:\.[0-9]{1,8})?", raw):
            raise ValueError(f"Missing group or invalid decimal at row {count+1}")
        buckets.setdefault(label,[]).append(Decimal(raw))
        if len(buckets)>30:
            raise ValueError("Select a grouping with at most 30 categories")
    if not count:
        raise ValueError("No data rows")
    summary = []
    for label,values in buckets.items():
        total = sum(values)
        if abs(total)>10**12:
            raise ValueError("Grouped total exceeds chart range")
        summary.append([label,len(values),str(total),format(round(total/len(values),8).normalize(),"f"),
                        str(median(values)),str(min(values)),str(max(values))])
    return count, summary


def analyze_csv(ws, args):
    name = args["csv"]
    if not name.lower().endswith(".csv"):
        raise ValueError("Select a CSV by name")
    if args["origin"]=="attachment" and name in ws.csv_inputs:
        data = ws.csv_inputs[name]
    elif args["origin"]=="artifact":
        data = ws.read(name)
    else:
        raise ValueError("Select an attachment or artifact available in this job")
    try:
        count, groups = _summarize(data, args["group"], args["value"])
    except csv.Error as exc:
        raise ValueError("Malformed CSV") from exc
    columns = [args["group"],"Count","Total","Mean","Median","Minimum","Maximum"]
    components = [{"type":"table","title":"Group statistics","columns":columns,"rows":groups}]
    if all(Decimal(row[2])>=0 for row in groups):
        components.append({"type":"bars","title":"Totals","items":[
            {"label":row[0],"value":float(row[2])} for row in groups]})
    result = create_dashboard(ws, {"name":args["name"],"title":args["value"]+" by "+args["group"],
                                  "components":components})
    return {**result, "rows":count, "columns":columns, "groups":groups,
            "dataset":{"origin":args["origin"],"name":name,"sha256":hashlib.sha256(data).hexdigest()}}


def chart_png(ws, args):
    """Render a labelled horizontal bar chart, with a common zero baseline."""
    from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

    title, items = args["title"], args["items"]
    if not args["name"].lower().endswith(".png") or not 1 <= len(items) <= 20:
        raise ValueError("Use a PNG filename and 1–20 values")
    validate_components([{"type":"bars", "title":title, "items":items}])
    if any(not text.strip() or not text.isascii() or not text.isprintable()
           for text in [title, *[item["label"] for item in items]]):
        raise ValueError("Use printable ASCII chart labels or use an HTML dashboard for Unicode")
    heading = ImageFont.load_default(size=34)
    font = ImageFont.load_default(size=22)
    values = [format(item["value"], ".12g") for item in items]
    start = 80 + round(max(font.getlength(item["label"]) for item in items))
    end = 1140 - round(max(font.getlength(v) for v in values))
    if end-start<360 or heading.getlength(title)>1100:
        raise ValueError("Shorten chart labels or title")
    image = Image.new("RGB",(1200,160+len(items)*60),"#f5f8fa")
    draw = ImageDraw.Draw(image)
    draw.text((44,40),title,font=heading,fill="#123445")
    draw.line((44,103,1156,103),fill="#becfd6",width=2)
    peak = max(item["value"] for item in items) or 1
    for i,item in enumerate(items):
        center = 148 + 60*i
        draw.text((44,center),item["label"],font=font,fill="#30475b",anchor="lm")
        draw.rounded_rectangle((start,center-12,end,center+12),radius=6,fill="#e1eaef")
        width = round((end-start)*item["value"]/peak)
        if width:
            draw.rounded_rectangle((start,center-12,start+width,center+12),radius=min(6,width//2),fill="#137c70")
        draw.text((1156,center),values[i],font=font,fill="#123445",anchor="rm")
    buf = io.BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Title", title)
    image.save(buf,format="PNG",pnginfo=metadata)
    with Image.open(io.BytesIO(buf.getvalue())) as reopened:
        if reopened.info.get("Title")!=title or reopened.tobytes()!=image.tobytes():
            raise ValueError("Chart verification failed")
    return {"artifact":ws.create(args["name"],buf.getvalue()), "bars":len(items)}
