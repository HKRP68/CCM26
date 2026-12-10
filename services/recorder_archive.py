"""Portable public match archive. Never includes raw checkpoint or tactics."""
import hashlib
import html
import json
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from services.match_recorder import render_text
from services.recorder_summary_image import _innings, render_summary


def _fields(row, keys):
    # Allowlist values as well as keys. Do not copy nested state objects.
    return {k: row[k] for k in keys if k in row
            and isinstance(row[k], (str,int,float,bool,type(None)))}


def public_record(data):
    state = data["state"]
    innings = []
    for row in _innings(data):
        item = _fields(row, ("number","bat_team","bowl_team","runs","wickets",
                             "overs","extras","super_over","round"))
        for side, fields in (
            ("batting", ("name","runs","balls","fours","sixes","out","how_out","sr")),
            ("bowling", ("name","overs","runs","wickets","maidens","econ"))):
            item[side] = [_fields(p, fields)
                          for p in row.get(side, []) if isinstance(p, dict)]
        innings.append(item)
    events = [_fields(r, ("seq","innings","phase","batter","bowler","legal",
                "team_runs","bat_runs","extra_type","wicket","how","fielder",
                "dropped_catch","drop_fielder"))
              for r in state.get("record_deliveries", []) if isinstance(r, dict)]
    potm = data.get("potm")
    name = potm.get("name") if isinstance(potm, dict) else (
        potm[0] if isinstance(potm, (tuple,list)) and potm else None)
    return dict(schema=1, match_id=state.get("match_id"), identity=data.get("identity"),
                tournament_id=state.get("tournament_id"), result=data.get("result_text"),
                player_of_match=name, innings=innings, recorded_deliveries=events,
                note="Recorded evidence only; absent fields are not zero.")


def _scorecard_png(mid, row, side, index):
    from PIL import Image, ImageDraw, ImageFont
    import textwrap
    def val(value):
        return "—" if value is None or value == "" else str(value)
    try:
        regular = ImageFont.truetype("DejaVuSans.ttf", 25)
        heading = ImageFont.truetype("DejaVuSans.ttf", 38)
    except OSError:
        regular = ImageFont.load_default(size=25)
        heading = ImageFont.load_default(size=38)
    rows = row.get(side) or []
    lines = []
    for p in rows:
        lines.extend(textwrap.wrap(val(p.get("name")), width=52) or ["—"])
        if side == "batting":
            lines.append("R " + val(p.get("runs")) + "  |  B " + val(p.get("balls")) +
                         "  |  4s " + val(p.get("fours")) + "  |  6s " + val(p.get("sixes")))
            if p.get("how_out"):
                lines.extend(textwrap.wrap(str(p["how_out"]), width=60))
        else:
            lines.append("O " + val(p.get("overs")) + "  |  M " + val(p.get("maidens")) +
                         "  |  R " + val(p.get("runs")) + "  |  W " + val(p.get("wickets")))
        lines.append("")
    if not lines:
        lines = ["Player-level evidence unavailable."]
    # Bound page height; the complete available rows remain in JSON/TXT.
    if len(lines) > 85:
        lines = lines[:84] + ["See archive JSON for further recorded rows."]
    im = Image.new("RGB", (1080, 210 + len(lines)*32), "#132336")
    draw = ImageDraw.Draw(im)
    draw.text((42, 30), f"CMU  /  {side.upper()} SCORECARD", font=heading, fill="#7ee2c0")
    draw.text((42, 84), f"Match #{mid}  ·  Innings {index}", font=regular, fill="#dbe5f0")
    team = row.get("bat_team") if side == "batting" else row.get("bowl_team")
    draw.text((42, 121), val(team)[:55], font=regular, fill="#ffffff")
    y = 175
    for line in lines:
        while draw.textlength(line, font=regular)>990 and len(line)>1:
            line = line[:-1]
        draw.text((42,y),line,font=regular,fill="#e6edf5")
        y += 32
    out = BytesIO()
    im.save(out,format="PNG")
    return out.getvalue()


def build_package(mid, data):
    text = render_text(mid, "final", data)
    public = public_record(data)
    files = {
        "match_record.txt": text.encode("utf-8"),
        "match_report.html": ("<!doctype html><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width, initial-scale=1'>"
            "<title>CMU Match Archive</title><style>body{font-family:system-ui;"
            "max-width:1000px;margin:2rem auto;padding:1rem;color:#203040}"
            "pre{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55}</style>"
            "<h1>CMU Match Archive</h1><pre>" + html.escape(text) + "</pre>").encode("utf-8"),
        "match_events.json": json.dumps(public, ensure_ascii=False, indent=2).encode("utf-8"),
        "match_summary.png": render_summary(data),
    }
    for index, row in enumerate(public["innings"], 1):
        for side in ("batting","bowling"):
            name = f"innings_{index}_{side}_scorecard.png"
            files[name] = _scorecard_png(mid, row, side, index)
    # A portable report remains useful even where remote assets are unavailable.
    manifest = dict(schema=1, match_id=mid, files={
        name: dict(bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest())
        for name, blob in files.items()})
    files["manifest.json"] = json.dumps(manifest, indent=2).encode()
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as z:
        for name, blob in files.items():
            z.writestr(name, blob)
    return output.getvalue()
