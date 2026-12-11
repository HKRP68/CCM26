"""Standalone archive summary renderer; no Telegram or gameplay writes."""
from io import BytesIO
import logging
import textwrap

logger = logging.getLogger(__name__)


def _value(value):
    return "Unavailable" if value is None or value == "" else str(value)


def _innings(data):
    card = data.get("card")
    if isinstance(card, dict) and card.get("innings"):
        return [i for i in card["innings"] if isinstance(i, dict)]
    state = data["state"]
    # Prefer the regular Approach scorecard for verified snapshots. Its
    # defaults must not turn missing totals into zero in the fallback.
    if state.get("mode") == "cipl_approach" and state.get("innings") in (1, 2):
        try:
            from services.match_webapp_service import approach_scorecard
            rows = approach_scorecard(state)["innings"]
            for row in rows:
                first = row.get("number") == 1 and state["innings"] == 2
                for field, key in (("runs", "runs"), ("wickets", "wickets")):
                    source = "inn1_" + key if first else "total_" + key
                    row[field] = state.get(source)
            return rows
        except Exception:
            logger.warning("Recorder structured summary unavailable", exc_info=True)
    rows = []
    if state.get("inn1_runs") is not None or state.get("innings") == 2:
        rows.append(dict(bat_team=state.get("inn1_bat_team") or state.get("inn1_team"),
                         runs=state.get("inn1_runs"), wickets=state.get("inn1_wickets"),
                         overs=state.get("inn1_overs")))
    if state.get("total_runs") is not None or state.get("bat_team_name"):
        rows.append(dict(bat_team=state.get("bat_team_name"),
                         runs=state.get("total_runs"), wickets=state.get("total_wickets")))
    return rows


def _fallback(data):
    from PIL import Image, ImageDraw, ImageFont
    state = data["state"]
    lines = []
    def add(text, color="#e5edf7", size=26):
        for line in textwrap.wrap(str(text), width=58 if size <= 26 else 38) or [""]:
            lines.append((line, color, size))

    add("CMU MASTER RECORDER", "#70d5b9", 32)
    add("MATCH SUMMARY", "#ffffff", 40)
    add(data.get("identity") or f"Match #{state.get('match_id', '?')}", "#a9bad0")
    add(data.get("result_text") or "Result text unavailable", "#ffda85", 32)
    rows = _innings(data)
    if not rows:
        add("Innings evidence unavailable")
    for row in rows:
        add("")
        label = "SUPER OVER • " if row.get("super_over") else ""
        add(label + _value(row.get("bat_team")), "#70d5b9", 30)
        add(f"{_value(row.get('runs'))}/{_value(row.get('wickets'))}", "#ffffff", 40)
        if row.get("overs") is not None:
            add(f"Overs/balls: {_value(row['overs'])}")
        batting = [r for r in row.get("batting", []) if isinstance(r, dict)]
        bowling = [r for r in row.get("bowling", []) if isinstance(r, dict)]
        def number(r, key):
            try:
                return float(r.get(key) or 0)
            except (TypeError, ValueError):
                return 0
        for r in sorted(batting, key=lambda x: -number(x, "runs"))[:3]:
            add(f"{_value(r.get('name'))}   {_value(r.get('runs'))} ({_value(r.get('balls'))})")
        for r in sorted(bowling, key=lambda x: (-number(x, "wickets"), number(x, "runs")))[:3]:
            add(f"{_value(r.get('name'))}   {_value(r.get('wickets'))}/{_value(r.get('runs'))}")
    potm = data.get("potm")
    if isinstance(potm, (list, tuple)) and potm and potm[0]:
        add("")
        add("PLAYER OF THE MATCH", "#70d5b9", 30)
        add(_value(potm[0]), "#ffffff", 32)
    elif isinstance(potm, dict) and potm.get("name"):
        add("PLAYER OF THE MATCH: " + str(potm["name"]), "#70d5b9", 30)
    add("")
    add("Archive summary • Missing fields are not zero.", "#a9bad0", 22)
    # Keep Telegram photo dimensions bounded for repeated Super Overs.
    if len(lines) > 85:
        lines = lines[:84] + [("Additional innings in final TXT record.", "#a9bad0", 22)]
    h = 104 + sum(size + 12 for _, _, size in lines)
    im = Image.new("RGB", (1080, h), "#101c2c")
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((24, 24, 1056, h-24), radius=26, fill="#19283c", outline="#345169", width=2)
    y = 52
    for line, color, size in lines:
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", size)
        except OSError:
            try:
                font = ImageFont.load_default(size=size)
            except TypeError:
                font = ImageFont.load_default()
        # Fit actual glyph widths, including long names and wide scripts.
        while draw.textlength(line, font=font) > 960 and len(line) > 1:
            line = line[:-2] + "…" if not line.endswith("…") else line[:-2] + "…"
        draw.text((60, y), line, font=font, fill=color)
        y += size + 12
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def render_summary(data):
    """Prefer the branded renderer when its complete inputs exist."""
    try:
        from services import scorecard_delivery
        from services.tg_storage_service import local_assets_only
        state = data["state"]
        payload = state.get("_summary_payload")
        if not payload and data.get("result") and state.get("mode") == "cipl_approach":
            from handlers.cipl_play import cipl_summary_payload
            payload = cipl_summary_payload(dict(state), data["result"])
        if isinstance(payload, dict) and payload.get("inn1_team") and payload.get("inn2_team"):
            with local_assets_only():
                png = scorecard_delivery.render_card(scorecard_delivery.CARD_SUMMARY, payload)
            if png:
                return png
    except Exception:
        logger.warning("Recorder branded summary failed; drawing archive fallback", exc_info=True)
    return _fallback(data)
