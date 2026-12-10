"""Portable public match archive. Never includes raw checkpoint or tactics."""
import hashlib
import html
import json
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from services.match_recorder import render_text
from services.recorder_summary_image import _innings, render_summary


def public_record(data):
    state = data["state"]
    innings = []
    for row in _innings(data):
        item = {k: row[k] for k in ("number","bat_team","bowl_team","runs","wickets",
                                    "overs","extras","super_over","round") if k in row}
        for side, fields in (
            ("batting", ("name","runs","balls","fours","sixes","out","how_out","sr")),
            ("bowling", ("name","overs","runs","wickets","maidens","econ"))):
            item[side] = [{k: p[k] for k in fields if k in p}
                          for p in row.get(side, []) if isinstance(p, dict)]
        innings.append(item)
    events = [{k: r[k] for k in ("seq","innings","phase","batter","bowler","legal",
                "team_runs","bat_runs","extra_type","wicket","how","fielder",
                "dropped_catch","drop_fielder") if k in r}
              for r in state.get("record_deliveries", []) if isinstance(r, dict)]
    potm = data.get("potm")
    name = potm.get("name") if isinstance(potm, dict) else (
        potm[0] if isinstance(potm, (tuple,list)) and potm else None)
    return dict(schema=1, match_id=state.get("match_id"), identity=data.get("identity"),
                tournament_id=state.get("tournament_id"), result=data.get("result_text"),
                player_of_match=name, innings=innings, recorded_deliveries=events,
                note="Recorded evidence only; absent fields are not zero.")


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
